"""
Tests for the Postmark delivery/bounce webhook (POST /webhooks/postmark).
"""

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DeliveryAttempt, Message, MessageDraft, Official, User


# ---------------------------------------------------------------------------
# Helpers — minimal FK chain: User → Message → MessageDraft → DeliveryAttempt
# ---------------------------------------------------------------------------


async def _seed_attempt(session: AsyncSession, message_id: str = "pm-123") -> DeliveryAttempt:
    """Create the minimal model chain and return a DeliveryAttempt in status 'sending'."""
    user = User(
        email=f"webhook-test-{message_id}@example.com",
        password_hash="hashed",
        full_name="Webhook Tester",
    )
    session.add(user)
    await session.flush()

    official = Official(
        level="us_senate",
        state="NJ",
        full_name="Sen. Webhook",
        dataset_source="fake",
    )
    session.add(official)
    await session.flush()

    message = Message(
        user_id=user.id,
        subject="Test subject",
        body_user_input="My concern.",
    )
    session.add(message)
    await session.flush()

    draft = MessageDraft(
        message_id=message.id,
        official_id=official.id,
        channel="email",
        generated_body="Dear Senator, please act.",
    )
    session.add(draft)
    await session.flush()

    attempt = DeliveryAttempt(
        draft_id=draft.id,
        status="sending",
        provider="postmark",
        provider_message_id=message_id,
    )
    session.add(attempt)
    await session.commit()
    await session.refresh(attempt)
    return attempt


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_postmark_delivery_marks_delivered(client, db_session):
    """A Delivery event marks the attempt as delivered with completed_at set."""
    attempt = await _seed_attempt(db_session, "pm-123")

    resp = client.post(
        "/webhooks/postmark",
        json={"RecordType": "Delivery", "MessageID": "pm-123"},
    )

    assert resp.status_code == 200
    assert resp.json() == {"ok": True}

    await db_session.refresh(attempt)
    assert attempt.status == "delivered"
    assert attempt.completed_at is not None


@pytest.mark.asyncio
async def test_postmark_bounce_marks_failed(client, db_session):
    """A Bounce event marks the attempt as failed with the description in error."""
    attempt = await _seed_attempt(db_session, "pm-123")

    resp = client.post(
        "/webhooks/postmark",
        json={
            "RecordType": "Bounce",
            "MessageID": "pm-123",
            "Description": "hard bounce",
        },
    )

    assert resp.status_code == 200
    assert resp.json() == {"ok": True}

    await db_session.refresh(attempt)
    assert attempt.status == "failed"
    assert "hard bounce" in (attempt.error or "")
    assert attempt.completed_at is not None


@pytest.mark.asyncio
async def test_postmark_malformed_body_is_noop(client, db_session):
    """A non-JSON body returns 200 and is a no-op (Postmark must not retry)."""
    resp = client.post(
        "/webhooks/postmark",
        content="garbage not json",
        headers={"content-type": "text/plain"},
    )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


@pytest.mark.asyncio
async def test_postmark_unknown_message_id_is_noop(client, db_session):
    """An unknown MessageID returns 200 and leaves the seeded attempt unchanged."""
    attempt = await _seed_attempt(db_session, "pm-123")

    resp = client.post(
        "/webhooks/postmark",
        json={"RecordType": "Delivery", "MessageID": "does-not-exist"},
    )

    assert resp.status_code == 200
    assert resp.json() == {"ok": True}

    await db_session.refresh(attempt)
    assert attempt.status == "sending"
    assert attempt.completed_at is None
