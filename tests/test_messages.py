"""
Tests for the messages orchestration service (app/services/messages.py).
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import DeliveryAttempt, Message, MessageDraft, Official
from app.services.messages import DraftSpec, SendCapExceeded, create_message, delivery_status


# ---------------------------------------------------------------------------
# FakePool — records enqueue_job calls for assertions
# ---------------------------------------------------------------------------


class FakePool:
    def __init__(self):
        self.calls: list[tuple[str, tuple]] = []

    async def enqueue_job(self, name: str, *args, **kwargs) -> None:
        self.calls.append((name, args))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _make_official(session: AsyncSession) -> Official:
    official = Official(
        level="us_senate",
        state="NJ",
        full_name=f"Sen. Test {uuid.uuid4().hex[:6]}",
        email="senator@senate.gov",
        phone="+12025550101",
        dataset_source="fake",
    )
    session.add(official)
    await session.commit()
    await session.refresh(official)
    return official


def _draft_spec(official_id, channel: str = "email") -> DraftSpec:
    return DraftSpec(
        official_id=official_id,
        channel=channel,
        generated_body="Dear Senator, please act.",
        final_body="Dear Senator, please act now.",
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_message_persists_and_enqueues(db_session, user_factory):
    """create_message persists 1 Message + 2 MessageDraft rows and enqueues 2 jobs."""
    user = await user_factory()
    official = await _make_official(db_session)
    pool = FakePool()

    specs = [
        _draft_spec(official.id, channel="email"),
        _draft_spec(official.id, channel="voicemail"),
    ]

    message = await create_message(
        session=db_session,
        pool=pool,
        user_id=user.id,
        subject="Test subject",
        body_input="My concern.",
        drafts=specs,
    )

    # 1 Message row persisted
    result = await db_session.execute(select(Message).where(Message.id == message.id))
    assert result.scalar_one() is not None

    # 2 MessageDraft rows persisted
    result = await db_session.execute(
        select(MessageDraft).where(MessageDraft.message_id == message.id)
    )
    drafts = result.scalars().all()
    assert len(drafts) == 2

    # 2 enqueue_job calls recorded
    assert len(pool.calls) == 2
    job_names = {call[0] for call in pool.calls}
    assert "deliver_email_job" in job_names
    assert "deliver_voicemail_job" in job_names

    # Each call has the corresponding draft id
    draft_ids = {draft.id for draft in drafts}
    enqueued_ids = {call[1][0] for call in pool.calls}
    assert enqueued_ids == draft_ids


@pytest.mark.asyncio
async def test_create_message_respects_daily_cap(db_session, user_factory):
    """create_message raises SendCapExceeded when the daily cap is already hit."""
    user = await user_factory()
    official = await _make_official(db_session)
    pool = FakePool()
    cap = get_settings().daily_send_cap

    # Pre-insert exactly cap messages with recent created_at
    for _ in range(cap):
        msg = Message(
            user_id=user.id,
            subject="Old message",
            body_user_input="filler",
            created_at=datetime.now(timezone.utc),
        )
        db_session.add(msg)
    await db_session.commit()

    with pytest.raises(SendCapExceeded):
        await create_message(
            session=db_session,
            pool=pool,
            user_id=user.id,
            subject="New message",
            body_input="Should be blocked.",
            drafts=[_draft_spec(official.id)],
        )

    # No jobs enqueued
    assert len(pool.calls) == 0


@pytest.mark.asyncio
async def test_create_message_cap_ignores_old_messages(db_session, user_factory):
    """Messages older than 24h do not count toward the daily cap."""
    user = await user_factory()
    official = await _make_official(db_session)
    pool = FakePool()
    cap = get_settings().daily_send_cap

    # Pre-insert cap messages that are 2 days old — must NOT count
    two_days_ago = datetime.now(timezone.utc) - timedelta(days=2)
    for _ in range(cap):
        msg = Message(
            user_id=user.id,
            subject="Old message",
            body_user_input="filler",
            created_at=two_days_ago,
        )
        db_session.add(msg)
    await db_session.commit()

    # Should succeed — old messages don't consume the cap
    message = await create_message(
        session=db_session,
        pool=pool,
        user_id=user.id,
        subject="New message",
        body_input="Should succeed.",
        drafts=[_draft_spec(official.id)],
    )

    assert message.id is not None
    assert len(pool.calls) == 1


@pytest.mark.asyncio
async def test_delivery_status_queued_when_no_attempts(db_session, user_factory):
    """delivery_status returns 'queued' for drafts with no DeliveryAttempt."""
    user = await user_factory()
    official = await _make_official(db_session)
    pool = FakePool()

    message = await create_message(
        session=db_session,
        pool=pool,
        user_id=user.id,
        subject="Subject",
        body_input="Body.",
        drafts=[_draft_spec(official.id)],
    )

    # Fetch the draft id
    result = await db_session.execute(
        select(MessageDraft).where(MessageDraft.message_id == message.id)
    )
    draft = result.scalar_one()

    status = await delivery_status(db_session, message.id)
    assert status == {str(draft.id): "queued"}


@pytest.mark.asyncio
async def test_delivery_status_reports_latest(db_session, user_factory):
    """delivery_status returns the status of the most recent DeliveryAttempt."""
    user = await user_factory()
    official = await _make_official(db_session)
    pool = FakePool()

    message = await create_message(
        session=db_session,
        pool=pool,
        user_id=user.id,
        subject="Subject",
        body_input="Body.",
        drafts=[_draft_spec(official.id)],
    )

    result = await db_session.execute(
        select(MessageDraft).where(MessageDraft.message_id == message.id)
    )
    draft = result.scalar_one()

    now = datetime.now(timezone.utc)

    # Older attempt: failed
    older = DeliveryAttempt(
        draft_id=draft.id,
        status="failed",
        attempted_at=now - timedelta(minutes=10),
    )
    # Newer attempt: delivered
    newer = DeliveryAttempt(
        draft_id=draft.id,
        status="delivered",
        attempted_at=now - timedelta(minutes=1),
    )
    db_session.add(older)
    db_session.add(newer)
    await db_session.commit()

    status = await delivery_status(db_session, message.id)
    assert status == {str(draft.id): "delivered"}
