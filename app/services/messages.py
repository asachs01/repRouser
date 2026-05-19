"""
Messages orchestration service.

Handles daily-cap enforcement, message + draft persistence, and job enqueueing.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import DeliveryAttempt, Message, MessageDraft


class SendCapExceeded(Exception):
    """Raised when a user has exceeded their daily send allowance."""


@dataclass
class DraftSpec:
    official_id: uuid.UUID
    channel: str               # "email" or "voicemail"
    generated_body: str
    final_body: str
    audio_key: str | None = None


async def create_message(
    session: AsyncSession,
    pool,
    user_id: uuid.UUID,
    subject: str,
    body_input: str,
    drafts: list[DraftSpec],
) -> Message:
    """Create a message with drafts, enforce daily cap, and enqueue delivery jobs."""
    # 1. Daily cap check — count before inserting
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    result = await session.execute(
        select(func.count()).select_from(Message).where(
            Message.user_id == user_id,
            Message.created_at >= since,
        )
    )
    recent_count = result.scalar_one()
    if recent_count >= get_settings().daily_send_cap:
        raise SendCapExceeded(
            f"Daily send cap of {get_settings().daily_send_cap} reached."
        )

    # 2. Create and flush the message to obtain its id
    message = Message(user_id=user_id, subject=subject, body_user_input=body_input)
    session.add(message)
    await session.flush()

    # 3. Create and flush each draft to obtain their ids
    created_drafts: list[MessageDraft] = []
    for spec in drafts:
        draft = MessageDraft(
            message_id=message.id,
            official_id=spec.official_id,
            channel=spec.channel,
            generated_body=spec.generated_body,
            final_body=spec.final_body,
            audio_file_path=spec.audio_key,
        )
        session.add(draft)
        await session.flush()
        created_drafts.append(draft)

    # 4. Commit everything
    await session.commit()

    # 5. Enqueue one delivery job per draft (after commit so drafts are persisted).
    # Delivery is at-least-once: if an enqueue call fails mid-loop, the message and
    # drafts are already durable but later drafts get no job. Such drafts surface as
    # "queued" forever in delivery_status until re-enqueued.
    for draft in created_drafts:
        if draft.channel == "voicemail":
            await pool.enqueue_job("deliver_voicemail_job", draft.id)
        else:
            await pool.enqueue_job("deliver_email_job", draft.id)

    return message


async def delivery_status(session: AsyncSession, message_id) -> dict:
    """Return a mapping of draft_id → latest delivery status for a message.

    Drafts with no DeliveryAttempt are mapped to "queued".
    """
    # Load all drafts for this message
    result = await session.execute(
        select(MessageDraft).where(MessageDraft.message_id == message_id)
    )
    drafts = result.scalars().all()

    status_map: dict[str, str] = {}
    for draft in drafts:
        # Find the most recent attempt by attempted_at
        attempt_result = await session.execute(
            select(DeliveryAttempt)
            .where(DeliveryAttempt.draft_id == draft.id)
            .order_by(DeliveryAttempt.attempted_at.desc())
            .limit(1)
        )
        latest = attempt_result.scalar_one_or_none()
        status_map[str(draft.id)] = latest.status if latest is not None else "queued"

    return status_map
