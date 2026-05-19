"""
Tests for ARQ worker job functions.

Jobs are called directly (no ARQ/Redis) with a hand-built ctx dict.
A module-level async engine + sessionmaker is used for both seeding
data and running assertions so that the job and the test see the same
in-memory SQLite database.
"""

import os

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite://")
os.environ.setdefault("SESSION_SECRET", "test-secret-not-for-production")

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.email import EmailResult, FakeEmailSender
from app.adapters.voicemail import CallResult, FakeVoicemailDeliverer
from app.models import Base, DeliveryAttempt, Message, MessageDraft, Official, User
from app.worker import (
    MAX_DELIVERY_TRIES,
    deliver_email_job,
    deliver_voicemail_job,
    send_confirmation_email_job,
    sync_officials_job,
)


# ---------------------------------------------------------------------------
# Module-scoped engine + session factory shared by all tests in this file.
# Each test gets a fresh schema via the worker_session fixture below.
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def worker_engine():
    """Per-test in-memory SQLite engine with schema created/dropped."""
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture
async def worker_sf(worker_engine):
    """async_sessionmaker bound to the test engine."""
    return async_sessionmaker(worker_engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def seed_session(worker_sf) -> AsyncSession:
    """Open a session for seeding and assertion, yielded to each test."""
    async with worker_sf() as session:
        yield session


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class RejectingEmailSender:
    """Always returns a rejection (non-accepted) result."""

    async def send(self, to, reply_to, subject, body) -> EmailResult:
        return EmailResult(accepted=False, provider_message_id=None, error="bad address")


class RaisingEmailSender:
    """Always raises RuntimeError (simulates a transient network error)."""

    async def send(self, to, reply_to, subject, body) -> EmailResult:
        raise RuntimeError("connection refused")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _make_user(session: AsyncSession, **kwargs) -> User:
    user = User(
        email=kwargs.get("email", f"user-{uuid.uuid4().hex[:6]}@example.com"),
        password_hash="hashed",
        full_name=kwargs.get("full_name", "Test User"),
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def _make_official(session: AsyncSession, **kwargs) -> Official:
    official = Official(
        level=kwargs.get("level", "us_senate"),
        state=kwargs.get("state", "NJ"),
        district_code=kwargs.get("district_code", None),
        full_name=kwargs.get("full_name", "Sen. Jane Smith"),
        email=kwargs.get("email", "senator@senate.gov"),
        phone=kwargs.get("phone", "+12025550101"),
        dataset_source="fake",
    )
    session.add(official)
    await session.commit()
    await session.refresh(official)
    return official


async def _make_message(session: AsyncSession, user_id, **kwargs) -> Message:
    message = Message(
        user_id=user_id,
        subject=kwargs.get("subject", "Please vote yes"),
        body_user_input="I care about this issue.",
    )
    session.add(message)
    await session.commit()
    await session.refresh(message)
    return message


async def _make_draft(session: AsyncSession, message_id, official_id, **kwargs) -> MessageDraft:
    draft = MessageDraft(
        message_id=message_id,
        official_id=official_id,
        channel=kwargs.get("channel", "email"),
        generated_body="Dear Senator, please vote yes.",
        final_body=kwargs.get("final_body", None),
        audio_file_path=kwargs.get("audio_file_path", None),
    )
    session.add(draft)
    await session.commit()
    await session.refresh(draft)
    return draft


def _make_ctx(worker_sf, **overrides) -> dict:
    ctx = {
        "session_factory": worker_sf,
        "email_sender": FakeEmailSender(),
        "voicemail_deliverer": FakeVoicemailDeliverer(),
        "roster": None,
        "job_try": 1,
    }
    ctx.update(overrides)
    return ctx


# ---------------------------------------------------------------------------
# Email delivery tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_deliver_email_job_success(worker_sf, seed_session):
    user = await _make_user(seed_session)
    official = await _make_official(seed_session)
    message = await _make_message(seed_session, user.id)
    draft = await _make_draft(seed_session, message.id, official.id)

    fake_sender = FakeEmailSender()
    ctx = _make_ctx(worker_sf, email_sender=fake_sender)

    await deliver_email_job(ctx, draft.id)

    result = await seed_session.execute(
        select(DeliveryAttempt).where(DeliveryAttempt.draft_id == draft.id)
    )
    attempts = result.scalars().all()
    assert len(attempts) == 1
    attempt = attempts[0]
    assert attempt.status == "delivered"
    assert attempt.provider == "postmark"
    assert attempt.provider_message_id == "fake-msg-1"
    assert attempt.error is None


@pytest.mark.asyncio
async def test_deliver_email_job_rejected(worker_sf, seed_session):
    user = await _make_user(seed_session)
    official = await _make_official(seed_session)
    message = await _make_message(seed_session, user.id)
    draft = await _make_draft(seed_session, message.id, official.id)

    ctx = _make_ctx(worker_sf, email_sender=RejectingEmailSender())

    await deliver_email_job(ctx, draft.id)

    result = await seed_session.execute(
        select(DeliveryAttempt).where(DeliveryAttempt.draft_id == draft.id)
    )
    attempts = result.scalars().all()
    assert len(attempts) == 1
    attempt = attempts[0]
    assert attempt.status == "failed"
    assert attempt.error == "bad address"


@pytest.mark.asyncio
async def test_deliver_email_job_webform_only(worker_sf, seed_session):
    user = await _make_user(seed_session)
    official = await _make_official(seed_session, email=None)
    message = await _make_message(seed_session, user.id)
    draft = await _make_draft(seed_session, message.id, official.id)

    ctx = _make_ctx(worker_sf)

    await deliver_email_job(ctx, draft.id)

    result = await seed_session.execute(
        select(DeliveryAttempt).where(DeliveryAttempt.draft_id == draft.id)
    )
    attempts = result.scalars().all()
    assert len(attempts) == 1
    assert attempts[0].status == "assisted_pending"
    assert attempts[0].provider is None


@pytest.mark.asyncio
async def test_deliver_email_job_idempotent(worker_sf, seed_session):
    user = await _make_user(seed_session)
    official = await _make_official(seed_session)
    message = await _make_message(seed_session, user.id)
    draft = await _make_draft(seed_session, message.id, official.id)

    # Pre-insert a delivered attempt
    existing = DeliveryAttempt(
        draft_id=draft.id,
        status="delivered",
        provider="postmark",
        provider_message_id="existing-msg",
        completed_at=datetime.now(tz=timezone.utc),
    )
    seed_session.add(existing)
    await seed_session.commit()

    ctx = _make_ctx(worker_sf)

    await deliver_email_job(ctx, draft.id)

    result = await seed_session.execute(
        select(DeliveryAttempt).where(DeliveryAttempt.draft_id == draft.id)
    )
    attempts = result.scalars().all()
    # Still exactly 1 — job did nothing
    assert len(attempts) == 1
    assert attempts[0].status == "delivered"


@pytest.mark.asyncio
async def test_deliver_email_job_transient_retry(worker_sf, seed_session):
    user = await _make_user(seed_session)
    official = await _make_official(seed_session)
    message = await _make_message(seed_session, user.id)
    draft = await _make_draft(seed_session, message.id, official.id)

    raising_sender = RaisingEmailSender()

    # job_try=1 → should re-raise so ARQ will retry
    ctx_retry = _make_ctx(worker_sf, email_sender=raising_sender, job_try=1)
    with pytest.raises(RuntimeError):
        await deliver_email_job(ctx_retry, draft.id)

    # No attempt should have been recorded yet
    result = await seed_session.execute(
        select(DeliveryAttempt).where(DeliveryAttempt.draft_id == draft.id)
    )
    assert result.scalars().all() == []

    # job_try=MAX → should NOT raise, should record a failed attempt
    ctx_giveup = _make_ctx(worker_sf, email_sender=raising_sender, job_try=MAX_DELIVERY_TRIES)
    await deliver_email_job(ctx_giveup, draft.id)  # must not raise

    result = await seed_session.execute(
        select(DeliveryAttempt).where(DeliveryAttempt.draft_id == draft.id)
    )
    attempts = result.scalars().all()
    assert len(attempts) == 1
    assert attempts[0].status == "failed"
    assert "connection refused" in attempts[0].error


# ---------------------------------------------------------------------------
# Voicemail delivery tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_deliver_voicemail_job_success(worker_sf, seed_session):
    user = await _make_user(seed_session)
    official = await _make_official(seed_session)
    message = await _make_message(seed_session, user.id)
    draft = await _make_draft(
        seed_session,
        message.id,
        official.id,
        channel="voicemail",
        audio_file_path="https://cdn.example.com/audio/file.mp3",
    )

    fake_deliverer = FakeVoicemailDeliverer()
    ctx = _make_ctx(worker_sf, voicemail_deliverer=fake_deliverer)

    await deliver_voicemail_job(ctx, draft.id)

    result = await seed_session.execute(
        select(DeliveryAttempt).where(DeliveryAttempt.draft_id == draft.id)
    )
    attempts = result.scalars().all()
    assert len(attempts) == 1
    attempt = attempts[0]
    assert attempt.status == "delivered"
    assert attempt.provider == "twilio"
    assert attempt.provider_message_id == "fake-call-1"
    assert attempt.error is None


@pytest.mark.asyncio
async def test_deliver_voicemail_job_no_audio(worker_sf, seed_session):
    user = await _make_user(seed_session)
    official = await _make_official(seed_session)
    message = await _make_message(seed_session, user.id)
    draft = await _make_draft(
        seed_session,
        message.id,
        official.id,
        channel="voicemail",
        audio_file_path=None,
    )

    ctx = _make_ctx(worker_sf)

    await deliver_voicemail_job(ctx, draft.id)

    result = await seed_session.execute(
        select(DeliveryAttempt).where(DeliveryAttempt.draft_id == draft.id)
    )
    attempts = result.scalars().all()
    assert len(attempts) == 1
    attempt = attempts[0]
    assert attempt.status == "failed"
    assert "audio" in attempt.error.lower()
