"""Tests for the dashboard router (message history and delivery status)."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DeliveryAttempt, Message, MessageDraft, Official, User
from app.security import hash_password


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_official(
    db_session: AsyncSession,
    full_name: str = "Sen. Test Official",
    level: str = "us_senate",
    webform_url: str | None = None,
) -> Official:
    official = Official(
        level=level,
        state="NJ",
        district_code=None,
        full_name=full_name,
        dataset_source="test",
        active=True,
        webform_url=webform_url,
    )
    db_session.add(official)
    return official


def _make_message(
    db_session: AsyncSession,
    user: User,
    subject: str = "Test Subject",
    body: str = "Test body text",
    created_at: datetime | None = None,
) -> Message:
    msg = Message(
        user_id=user.id,
        subject=subject,
        body_user_input=body,
    )
    if created_at is not None:
        msg.created_at = created_at
    db_session.add(msg)
    return msg


def _make_draft(
    db_session: AsyncSession,
    message: Message,
    official: Official,
    channel: str = "email",
    final_body: str = "Final draft body.",
) -> MessageDraft:
    draft = MessageDraft(
        message_id=message.id,
        official_id=official.id,
        channel=channel,
        generated_body="Generated body.",
        final_body=final_body,
    )
    db_session.add(draft)
    return draft


def _make_attempt(
    db_session: AsyncSession,
    draft: MessageDraft,
    status: str,
    error: str | None = None,
) -> DeliveryAttempt:
    attempt = DeliveryAttempt(
        draft_id=draft.id,
        status=status,
        error=error,
    )
    db_session.add(attempt)
    return attempt


async def _create_confirmed_user(
    db_session: AsyncSession,
    email: str = "user@example.com",
    password: str = "password123",
    full_name: str = "Test User",
) -> User:
    user = User(
        email=email,
        password_hash=hash_password(password),
        full_name=full_name,
        email_confirmed_at=datetime.now(tz=timezone.utc),
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


def _login(client, email: str, password: str) -> None:
    client.post(
        "/login",
        data={"email": email, "password": password, "cf-turnstile-response": "dummy"},
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_dashboard_requires_login(client):
    """GET / without a session redirects to /login."""
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 303
    assert "/login" in resp.headers["location"]


@pytest.mark.asyncio
async def test_dashboard_lists_messages_newest_first(client, db_session):
    """Dashboard lists user messages newest-first."""
    user = await _create_confirmed_user(db_session, "hist@example.com")
    _login(client, "hist@example.com", "password123")

    now = datetime.now(tz=timezone.utc)
    older = _make_message(db_session, user, subject="Older Message", created_at=now - timedelta(days=2))
    db_session.add(older)
    await db_session.flush()

    newer = _make_message(db_session, user, subject="Newer Message", created_at=now)
    db_session.add(newer)
    await db_session.commit()

    resp = client.get("/")
    assert resp.status_code == 200
    text = resp.text
    assert "Older Message" in text
    assert "Newer Message" in text
    # Newer should appear before Older in the HTML
    assert text.index("Newer Message") < text.index("Older Message")


@pytest.mark.asyncio
async def test_dashboard_empty_state(client, db_session):
    """Dashboard shows empty state with /compose link when user has no messages."""
    await _create_confirmed_user(db_session, "empty@example.com")
    _login(client, "empty@example.com", "password123")

    resp = client.get("/")
    assert resp.status_code == 200
    assert "/compose" in resp.text


@pytest.mark.asyncio
async def test_message_detail_shows_drafts_and_status(client, db_session):
    """Message detail page shows officials and correct statuses for each draft."""
    user = await _create_confirmed_user(db_session, "detail@example.com")
    _login(client, "detail@example.com", "password123")

    official1 = _make_official(db_session, full_name="Sen. Alice")
    official2 = _make_official(db_session, full_name="Rep. Bob", level="us_house")
    await db_session.flush()

    msg = _make_message(db_session, user, subject="Detail Test")
    await db_session.flush()

    draft1 = _make_draft(db_session, msg, official1)
    draft2 = _make_draft(db_session, msg, official2)
    await db_session.flush()

    # draft1 gets a delivered attempt; draft2 has no attempt → queued
    _make_attempt(db_session, draft1, status="delivered")
    await db_session.commit()

    resp = client.get(f"/messages/{msg.id}")
    assert resp.status_code == 200
    text = resp.text
    assert "Sen. Alice" in text
    assert "Rep. Bob" in text
    # delivered status indicator
    assert "Delivered" in text
    # queued/delivering indicator
    assert "Delivering" in text or "queued" in text or "delivering" in text.lower()


@pytest.mark.asyncio
async def test_message_detail_assisted_pending(client, db_session):
    """Detail page shows webform link and draft body for assisted_pending status."""
    user = await _create_confirmed_user(db_session, "assisted@example.com")
    _login(client, "assisted@example.com", "password123")

    official = _make_official(
        db_session,
        full_name="Rep. Webform",
        webform_url="https://example.gov/contact",
    )
    await db_session.flush()

    msg = _make_message(db_session, user, subject="Assisted Test")
    await db_session.flush()

    draft = _make_draft(db_session, msg, official, final_body="Please help with my issue.")
    await db_session.flush()

    _make_attempt(db_session, draft, status="assisted_pending")
    await db_session.commit()

    resp = client.get(f"/messages/{msg.id}")
    assert resp.status_code == 200
    text = resp.text
    assert "https://example.gov/contact" in text
    assert "Please help with my issue." in text
    assert "Open webform" in text


@pytest.mark.asyncio
async def test_message_detail_failed_shows_error(client, db_session):
    """Detail page shows error string for a failed delivery attempt."""
    user = await _create_confirmed_user(db_session, "failed@example.com")
    _login(client, "failed@example.com", "password123")

    official = _make_official(db_session, full_name="Sen. Fail")
    await db_session.flush()

    msg = _make_message(db_session, user, subject="Failed Test")
    await db_session.flush()

    draft = _make_draft(db_session, msg, official)
    await db_session.flush()

    _make_attempt(db_session, draft, status="failed", error="SMTP timeout after 30s")
    await db_session.commit()

    resp = client.get(f"/messages/{msg.id}")
    assert resp.status_code == 200
    text = resp.text
    assert "SMTP timeout after 30s" in text
    assert "not be retried" in text


@pytest.mark.asyncio
async def test_message_detail_404_for_other_user(client, db_session):
    """User B cannot view User A's message — returns 404."""
    user_a = await _create_confirmed_user(db_session, "usera@example.com")
    user_b = await _create_confirmed_user(
        db_session, "userb@example.com", full_name="User B"
    )

    msg = _make_message(db_session, user_a, subject="User A's private message")
    await db_session.commit()

    # Log in as user B
    _login(client, "userb@example.com", "password123")

    resp = client.get(f"/messages/{msg.id}")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_message_status_fragment(client, db_session):
    """GET /messages/{id}/status returns the per-draft status fragment only."""
    user = await _create_confirmed_user(db_session, "frag@example.com")
    _login(client, "frag@example.com", "password123")

    official = _make_official(db_session, full_name="Sen. Fragment")
    await db_session.flush()

    msg = _make_message(db_session, user, subject="Fragment Test")
    await db_session.flush()

    draft = _make_draft(db_session, msg, official)
    await db_session.flush()

    _make_attempt(db_session, draft, status="delivered")
    await db_session.commit()

    resp = client.get(f"/messages/{msg.id}/status")
    assert resp.status_code == 200
    text = resp.text
    # Must contain draft status info
    assert "Sen. Fragment" in text
    assert "Delivered" in text
    # Must NOT contain full page chrome (nav, doctype, etc.)
    assert "<nav" not in text
    assert "<!DOCTYPE" not in text


@pytest.mark.asyncio
async def test_message_status_fragment_404_for_other_user(client, db_session):
    """User B cannot view User A's status fragment — returns 404."""
    user_a = await _create_confirmed_user(db_session, "usera_status@example.com")
    await _create_confirmed_user(
        db_session, "userb_status@example.com", full_name="User B Status"
    )

    msg = _make_message(db_session, user_a, subject="User A's private message for status")
    await db_session.commit()

    # Log in as user B
    _login(client, "userb_status@example.com", "password123")

    resp = client.get(f"/messages/{msg.id}/status")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_status_fragment_no_hx_trigger_when_all_terminal(client, db_session):
    """When all drafts are terminal, the status fragment must NOT contain hx-trigger (polling stops)."""
    user = await _create_confirmed_user(db_session, "terminal@example.com")
    _login(client, "terminal@example.com", "password123")

    official = _make_official(db_session, full_name="Sen. Terminal")
    await db_session.flush()

    msg = _make_message(db_session, user, subject="Terminal Test")
    await db_session.flush()

    draft = _make_draft(db_session, msg, official)
    await db_session.flush()

    _make_attempt(db_session, draft, status="delivered")
    await db_session.commit()

    resp = client.get(f"/messages/{msg.id}/status")
    assert resp.status_code == 200
    # No hx-trigger means polling is disabled
    assert "hx-trigger" not in resp.text


@pytest.mark.asyncio
async def test_status_fragment_has_hx_trigger_when_in_progress(client, db_session):
    """When a draft is in progress (queued/sending), the status fragment MUST contain hx-trigger (keeps polling)."""
    user = await _create_confirmed_user(db_session, "inprogress@example.com")
    _login(client, "inprogress@example.com", "password123")

    official = _make_official(db_session, full_name="Sen. InProgress")
    await db_session.flush()

    msg = _make_message(db_session, user, subject="InProgress Test")
    await db_session.flush()

    draft = _make_draft(db_session, msg, official)
    await db_session.flush()

    # No delivery attempt => status is "queued" (in-progress)
    await db_session.commit()

    resp = client.get(f"/messages/{msg.id}/status")
    assert resp.status_code == 200
    assert "hx-trigger" in resp.text
    assert "every 10s" in resp.text
