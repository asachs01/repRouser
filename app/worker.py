"""
ARQ worker: delivery jobs, confirmation email job, and roster sync.

Job functions receive a `ctx` dict as their first argument.  All
dependencies are pulled from ctx so that jobs can be tested without a
running Redis/ARQ process.

ctx keys used by jobs:
  session_factory   — async_sessionmaker
  email_sender      — EmailSender
  voicemail_deliverer — VoicemailDeliverer
  roster            — Roster
  job_try           — int (ARQ populates automatically; pass explicitly in tests)
"""

import logging
from datetime import datetime, timezone

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import select

from app.adapters.email import FakeEmailSender, PostmarkEmailSender
from app.adapters.roster import CombinedRoster, FakeRoster
from app.adapters.voicemail import FakeVoicemailDeliverer, TwilioVoicemailDeliverer
from app.config import get_settings
from app.db import SessionLocal
from app.models import DeliveryAttempt, Message, MessageDraft, Official, User
from app.security import make_token
from app.services.officials import sync_roster

logger = logging.getLogger(__name__)

MAX_DELIVERY_TRIES = 3


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _build_context() -> dict:
    """Build the production (or fake) dependency dict for WorkerSettings.on_startup."""
    settings = get_settings()
    if settings.use_fake_adapters:
        email_sender = FakeEmailSender()
        voicemail_deliverer = FakeVoicemailDeliverer()
        roster = FakeRoster()
    else:
        email_sender = PostmarkEmailSender()
        voicemail_deliverer = TwilioVoicemailDeliverer()
        roster = CombinedRoster()

    return {
        "session_factory": SessionLocal,
        "email_sender": email_sender,
        "voicemail_deliverer": voicemail_deliverer,
        "roster": roster,
    }


# ---------------------------------------------------------------------------
# Job functions
# ---------------------------------------------------------------------------


async def deliver_email_job(ctx: dict, draft_id) -> None:
    """Deliver a message draft via email."""
    session_factory = ctx["session_factory"]
    email_sender = ctx["email_sender"]
    job_try = ctx.get("job_try", 1)

    async with session_factory() as session:
        # Load draft with related objects
        draft = await session.get(MessageDraft, draft_id)
        if draft is None:
            logger.error("deliver_email_job: draft %s not found", draft_id)
            return

        official = await session.get(Official, draft.official_id)
        message = await session.get(Message, draft.message_id)

        # Idempotency: skip if already delivered
        existing = await session.execute(
            select(DeliveryAttempt).where(
                DeliveryAttempt.draft_id == draft_id,
                DeliveryAttempt.status == "delivered",
            )
        )
        if existing.scalar_one_or_none() is not None:
            logger.info("deliver_email_job: draft %s already delivered, skipping", draft_id)
            return

        # Webform-only official: no email address
        if not official.email:
            attempt = DeliveryAttempt(
                draft_id=draft_id,
                status="assisted_pending",
                provider=None,
            )
            session.add(attempt)
            await session.commit()
            return

        user = await session.get(User, message.user_id)
        body = draft.final_body or draft.generated_body

        try:
            result = await email_sender.send(
                to=official.email,
                reply_to=user.email,
                subject=message.subject,
                body=body,
            )
        except Exception as exc:
            # Transient / network error: retry or give up
            if job_try < MAX_DELIVERY_TRIES:
                raise  # ARQ will retry
            # Give up: record failure
            attempt = DeliveryAttempt(
                draft_id=draft_id,
                status="failed",
                error=str(exc),
                completed_at=_now(),
            )
            session.add(attempt)
            await session.commit()
            return

        if result.accepted:
            attempt = DeliveryAttempt(
                draft_id=draft_id,
                status="delivered",
                provider="postmark",
                provider_message_id=result.provider_message_id,
                completed_at=_now(),
            )
        else:
            attempt = DeliveryAttempt(
                draft_id=draft_id,
                status="failed",
                provider="postmark",
                error=result.error,
                completed_at=_now(),
            )

        session.add(attempt)
        await session.commit()


async def deliver_voicemail_job(ctx: dict, draft_id) -> None:
    """Deliver a message draft via voicemail drop."""
    session_factory = ctx["session_factory"]
    voicemail_deliverer = ctx["voicemail_deliverer"]
    job_try = ctx.get("job_try", 1)

    async with session_factory() as session:
        draft = await session.get(MessageDraft, draft_id)
        if draft is None:
            logger.error("deliver_voicemail_job: draft %s not found", draft_id)
            return

        official = await session.get(Official, draft.official_id)
        message = await session.get(Message, draft.message_id)
        user = await session.get(User, message.user_id)

        # Idempotency: skip if already delivered
        existing = await session.execute(
            select(DeliveryAttempt).where(
                DeliveryAttempt.draft_id == draft_id,
                DeliveryAttempt.status == "delivered",
            )
        )
        if existing.scalar_one_or_none() is not None:
            logger.info("deliver_voicemail_job: draft %s already delivered, skipping", draft_id)
            return

        # Must have audio
        if not draft.audio_file_path:
            attempt = DeliveryAttempt(
                draft_id=draft_id,
                status="failed",
                error="no audio recorded",
                completed_at=_now(),
            )
            session.add(attempt)
            await session.commit()
            return

        intro = f"A voicemail message from your constituent {user.full_name}."

        try:
            result = await voicemail_deliverer.deliver(
                to_number=official.phone,
                audio_url=draft.audio_file_path,
                intro_text=intro,
            )
        except Exception as exc:
            if job_try < MAX_DELIVERY_TRIES:
                raise
            attempt = DeliveryAttempt(
                draft_id=draft_id,
                status="failed",
                error=str(exc),
                completed_at=_now(),
            )
            session.add(attempt)
            await session.commit()
            return

        if result.connected:
            attempt = DeliveryAttempt(
                draft_id=draft_id,
                status="delivered",
                provider="twilio",
                provider_message_id=result.provider_call_id,
                completed_at=_now(),
            )
        else:
            attempt = DeliveryAttempt(
                draft_id=draft_id,
                status="failed",
                provider="twilio",
                error=result.error or result.outcome,
                completed_at=_now(),
            )

        session.add(attempt)
        await session.commit()


async def send_confirmation_email_job(ctx: dict, user_id) -> None:
    """Send an account-confirmation email to the given user."""
    session_factory = ctx["session_factory"]
    email_sender = ctx["email_sender"]
    job_try = ctx.get("job_try", 1)
    settings = get_settings()

    async with session_factory() as session:
        user = await session.get(User, user_id)
        if user is None:
            logger.error("send_confirmation_email_job: user %s not found", user_id)
            return

        token = make_token(
            payload={"user_id": str(user_id)},
            secret=settings.session_secret,
        )
        link = f"{settings.base_url}/confirm/{token}"
        body = f"Please confirm your repRouser account:\n\n{link}"

        try:
            await email_sender.send(
                to=user.email,
                reply_to=settings.postmark_from_email,
                subject="Confirm your repRouser account",
                body=body,
            )
        except Exception:
            if job_try < MAX_DELIVERY_TRIES:
                raise
            logger.error(
                "send_confirmation_email_job: gave up sending to user %s after %d tries",
                user_id,
                job_try,
            )


async def sync_officials_job(ctx: dict) -> dict:
    """Sync the officials roster from the configured source."""
    session_factory = ctx["session_factory"]
    roster = ctx["roster"]

    async with session_factory() as session:
        summary = await sync_roster(session, roster)

    logger.info("sync_officials_job complete: %s", summary)
    return summary


# ---------------------------------------------------------------------------
# WorkerSettings
# ---------------------------------------------------------------------------


async def _on_startup(ctx: dict) -> None:
    ctx.update(_build_context())


class WorkerSettings:
    functions = [
        deliver_email_job,
        deliver_voicemail_job,
        send_confirmation_email_job,
        sync_officials_job,
    ]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    on_startup = _on_startup
    cron_jobs = [
        cron(sync_officials_job, hour=3, minute=0),
    ]
    max_tries = MAX_DELIVERY_TRIES
