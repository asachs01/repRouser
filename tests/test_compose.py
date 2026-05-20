"""Tests for the compose router (app/routers/compose.py)."""

import io
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select
from starlette.testclient import TestClient

from app.adapters.claude import FakeDrafter
from app.db import get_session
from app.deps import confirmed_user, get_audio_uploader, get_drafter, get_pool
from app.main import app
from app.models import Address, Message, MessageDraft, Official, User, UserDistrict
from app.security import hash_password


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakePool:
    """Records enqueue_job calls for assertions."""

    def __init__(self):
        self.calls: list[tuple[str, tuple]] = []

    async def enqueue_job(self, name: str, *args, **kwargs) -> None:
        self.calls.append((name, args))


class FakeAudioUploader:
    """Returns a deterministic fake URL and records calls."""

    def __init__(self):
        self.calls: list[tuple[str, str, bytes]] = []

    def __call__(self, user_id: str, official_id: str, data: bytes) -> str:
        self.calls.append((user_id, official_id, data))
        return f"https://fake-storage/{user_id}/{official_id}.webm"


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


async def _make_confirmed_user(
    db_session,
    email: str = "compose_test@example.com",
    password: str = "password123",
    full_name: str = "Compose User",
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


async def _make_unconfirmed_user(
    db_session,
    email: str = "unconfirmed@example.com",
    password: str = "password123",
) -> User:
    user = User(
        email=email,
        password_hash=hash_password(password),
        full_name="Unconfirmed User",
        email_confirmed_at=None,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


async def _make_address_with_district(db_session, user_id, state: str = "NJ") -> Address:
    address = Address(
        user_id=user_id,
        street="123 Main St",
        city="Springfield",
        state=state,
        zip="07001",
    )
    db_session.add(address)
    await db_session.flush()

    district = UserDistrict(
        address_id=address.id,
        level="federal_house",
        district_code="NJ-7",
    )
    db_session.add(district)
    await db_session.commit()
    await db_session.refresh(address)
    return address


async def _make_official(db_session, level: str = "us_senate", state: str = "NJ",
                         district_code: str | None = None,
                         full_name: str | None = None,
                         email: str = "official@gov.example.com",
                         phone: str | None = None) -> Official:
    name = full_name or f"Official {uuid.uuid4().hex[:6]}"
    official = Official(
        level=level,
        state=state,
        district_code=district_code,
        full_name=name,
        party="D",
        email=email,
        phone=phone,
        dataset_source="test",
        active=True,
    )
    db_session.add(official)
    await db_session.commit()
    await db_session.refresh(official)
    return official


def _login(client: TestClient, email: str, password: str) -> None:
    client.post(
        "/login",
        data={"email": email, "password": password, "cf-turnstile-response": "dummy"},
    )


# ---------------------------------------------------------------------------
# Fixture: compose_client with all deps overridden
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_pool() -> FakePool:
    return FakePool()


@pytest.fixture
def fake_uploader() -> FakeAudioUploader:
    return FakeAudioUploader()


@pytest.fixture
def compose_client(db_session, fake_pool: FakePool, fake_uploader: FakeAudioUploader) -> TestClient:
    async def _override_session():
        yield db_session

    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[get_drafter] = lambda: FakeDrafter()
    app.dependency_overrides[get_pool] = lambda: fake_pool
    app.dependency_overrides[get_audio_uploader] = lambda: fake_uploader

    with TestClient(app, follow_redirects=False) as c:
        yield c

    app.dependency_overrides.pop(get_session, None)
    app.dependency_overrides.pop(get_drafter, None)
    app.dependency_overrides.pop(get_pool, None)
    app.dependency_overrides.pop(get_audio_uploader, None)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_compose_requires_confirmed_user(compose_client, db_session):
    """A logged-in but unconfirmed user is redirected away from /compose."""
    await _make_unconfirmed_user(db_session, "unconf2@example.com")
    _login(compose_client, "unconf2@example.com", "password123")

    resp = compose_client.get("/compose")
    assert resp.status_code == 303
    assert resp.headers["location"] != "/compose"
    # Should NOT be the compose page
    assert "compose" not in resp.headers["location"]


@pytest.mark.asyncio
async def test_get_compose_lists_officials(compose_client, db_session):
    """Confirmed user with officials sees them on the compose page."""
    user = await _make_confirmed_user(db_session, "composelister@example.com")
    await _make_address_with_district(db_session, user.id)

    # Insert a senator (state-wide, no district_code needed)
    senator = await _make_official(
        db_session,
        level="us_senate",
        state="NJ",
        district_code=None,
        full_name="Sen. Jane Smith",
    )

    _login(compose_client, "composelister@example.com", "password123")
    resp = compose_client.get("/compose")
    assert resp.status_code == 200
    assert "Sen. Jane Smith" in resp.text


@pytest.mark.asyncio
async def test_post_compose_generates_drafts(compose_client, db_session):
    """POST /compose returns drafts page containing FakeDrafter output."""
    user = await _make_confirmed_user(db_session, "composedrafter@example.com")
    await _make_address_with_district(db_session, user.id)
    senator = await _make_official(
        db_session,
        level="us_senate",
        state="NJ",
        district_code=None,
        full_name="Sen. Draft Target",
    )

    _login(compose_client, "composedrafter@example.com", "password123")
    resp = compose_client.post(
        "/compose",
        data={
            "subject": "My Subject",
            "issue": "I care about roads",
            "official_ids": [str(senator.id)],
        },
    )
    assert resp.status_code == 200
    # FakeDrafter output includes the official name
    assert "Sen. Draft Target" in resp.text
    # The generated draft text should appear in a textarea
    assert "I care about roads" in resp.text or "Sen. Draft Target" in resp.text


@pytest.mark.asyncio
async def test_post_audio_stores_and_returns_url(
    compose_client, db_session, fake_uploader: FakeAudioUploader
):
    """POST /audio/{official_id} stores audio via fake uploader and returns the URL."""
    user = await _make_confirmed_user(db_session, "audiouser@example.com")
    await _make_address_with_district(db_session, user.id)
    senator = await _make_official(
        db_session,
        level="us_senate",
        state="NJ",
        district_code=None,
        full_name="Sen. Audio Test",
        phone="+12025550199",
    )

    _login(compose_client, "audiouser@example.com", "password123")

    fake_audio = io.BytesIO(b"FAKE_WEBM_DATA")
    resp = compose_client.post(
        f"/audio/{senator.id}",
        files={"audio": ("recording.webm", fake_audio, "audio/webm")},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "url" in data
    expected_url = f"https://fake-storage/{user.id}/{senator.id}.webm"
    assert data["url"] == expected_url

    # Fake uploader recorded the call
    assert len(fake_uploader.calls) == 1
    assert fake_uploader.calls[0][0] == str(user.id)
    assert fake_uploader.calls[0][1] == str(senator.id)
    assert fake_uploader.calls[0][2] == b"FAKE_WEBM_DATA"


@pytest.mark.asyncio
async def test_post_send_creates_message(
    compose_client, db_session, fake_pool: FakePool
):
    """POST /send with two officials creates Message + 2 MessageDrafts and enqueues 2 jobs."""
    user = await _make_confirmed_user(db_session, "senduser@example.com")
    await _make_address_with_district(db_session, user.id)

    senator1 = await _make_official(
        db_session, level="us_senate", state="NJ", full_name="Sen. One", district_code=None
    )
    senator2 = await _make_official(
        db_session, level="us_senate", state="NJ", full_name="Sen. Two", district_code=None
    )

    _login(compose_client, "senduser@example.com", "password123")

    resp = compose_client.post(
        "/send",
        data={
            "subject": "Roads need fixing",
            "issue": "The roads in my area are terrible",
            "official_ids": [str(senator1.id), str(senator2.id)],
            f"body_{senator1.id}": "Dear Sen. One, please fix roads.",
            f"generated_{senator1.id}": "Generated for Sen. One",
            f"body_{senator2.id}": "Dear Sen. Two, please fix roads.",
            f"generated_{senator2.id}": "Generated for Sen. Two",
        },
    )
    assert resp.status_code == 303
    location = resp.headers["location"]
    assert location.startswith("/messages/")

    # Extract message id from redirect and verify DB rows
    msg_id = location.split("/messages/")[1]
    msg_uuid = uuid.UUID(msg_id)

    messages = (
        await db_session.execute(select(Message).where(Message.id == msg_uuid))
    ).scalars().all()
    assert len(messages) == 1

    drafts = (
        await db_session.execute(
            select(MessageDraft).where(MessageDraft.message_id == msg_uuid)
        )
    ).scalars().all()
    assert len(drafts) == 2

    # Two enqueue calls (both email since no audio_url provided)
    assert len(fake_pool.calls) == 2
    job_names = {call[0] for call in fake_pool.calls}
    assert job_names == {"deliver_email_job"}


@pytest.mark.asyncio
async def test_post_send_over_cap(compose_client, db_session):
    """POST /send when cap is exceeded re-renders drafts.html with cap error."""
    from app.config import get_settings

    user = await _make_confirmed_user(db_session, "capuser@example.com")
    await _make_address_with_district(db_session, user.id)
    senator = await _make_official(
        db_session, level="us_senate", state="NJ", full_name="Sen. Cap Test", district_code=None
    )

    # Pre-insert enough messages to hit the daily cap
    cap = get_settings().daily_send_cap
    for _ in range(cap):
        msg = Message(
            user_id=user.id,
            subject="Old message",
            body_user_input="filler",
            created_at=datetime.now(timezone.utc),
        )
        db_session.add(msg)
    await db_session.commit()

    _login(compose_client, "capuser@example.com", "password123")

    resp = compose_client.post(
        "/send",
        data={
            "subject": "Test",
            "issue": "Test issue",
            "official_ids": [str(senator.id)],
            f"body_{senator.id}": "Dear Senator, test.",
            f"generated_{senator.id}": "Generated test.",
        },
    )
    # Should re-render drafts page with error (not redirect)
    assert resp.status_code == 200
    assert "daily" in resp.text.lower() or "limit" in resp.text.lower() or "cap" in resp.text.lower()


@pytest.mark.asyncio
async def test_post_compose_rejects_foreign_official(compose_client, db_session):
    """POST /compose with a foreign official id produces no draft for that official.

    _select_officials filters to only officials returned by officials_for_user (the
    user's own officials). A foreign official id is silently dropped, leaving an
    empty selection, which causes the route to re-render with a 422 error rather than
    generating any draft.
    """
    # Set up a real user with an address/district and at least one own official
    user = await _make_confirmed_user(db_session, "authtest@example.com")
    await _make_address_with_district(db_session, user.id)
    await _make_official(
        db_session,
        level="us_senate",
        state="NJ",
        district_code=None,
        full_name="Sen. Own Official",
    )

    # Insert a foreign official that does NOT belong to the user's districts
    foreign = await _make_official(
        db_session,
        level="us_senate",
        state="CA",  # different state — will never appear in this user's NJ districts
        district_code=None,
        full_name="Sen. Foreign Cal",
        email="foreign@ca.gov.example.com",
    )

    _login(compose_client, "authtest@example.com", "password123")

    resp = compose_client.post(
        "/compose",
        data={
            "subject": "Security Test",
            "issue": "Trying to message someone else's official",
            "official_ids": [str(foreign.id)],
        },
    )

    # The foreign official is stripped by _select_officials → empty selection → 422
    assert resp.status_code == 422
    # The foreign official's name must NOT appear in any generated draft
    assert "Sen. Foreign Cal" not in resp.text


@pytest.mark.asyncio
async def test_send_turnstile_failure_rerenders(compose_client, db_session, monkeypatch):
    """POST /send with a failing Turnstile check re-renders drafts.html with an error
    and creates no Message row."""
    import app.routers.compose as compose_module

    async def _always_fail(token: str, secret: str) -> bool:
        return False

    monkeypatch.setattr(compose_module, "verify_turnstile", _always_fail)

    user = await _make_confirmed_user(db_session, "turnstilefail@example.com")
    await _make_address_with_district(db_session, user.id)
    senator = await _make_official(
        db_session, level="us_senate", state="NJ", full_name="Sen. Turnstile", district_code=None
    )

    _login(compose_client, "turnstilefail@example.com", "password123")

    resp = compose_client.post(
        "/send",
        data={
            "subject": "Test Subject",
            "issue": "Test issue",
            "official_ids": [str(senator.id)],
            f"body_{senator.id}": "Dear Senator, test.",
            f"generated_{senator.id}": "Generated test.",
            "cf-turnstile-response": "bad-token",
        },
    )

    # Should re-render drafts page with error, not redirect
    assert resp.status_code == 200
    assert "bot" in resp.text.lower() or "verification" in resp.text.lower() or "failed" in resp.text.lower()

    # No Message row should have been created
    messages = (
        await db_session.execute(select(Message).where(Message.user_id == user.id))
    ).scalars().all()
    assert len(messages) == 0


@pytest.mark.asyncio
async def test_post_send_rejects_foreign_official(compose_client, db_session):
    """POST /send with only a foreign official id creates no MessageDraft for them.

    _select_officials strips unowned ids → empty draft_specs → redirect to /compose
    with no Message or MessageDraft rows created.
    """
    user = await _make_confirmed_user(db_session, "sendauthtest@example.com")
    await _make_address_with_district(db_session, user.id)

    foreign = await _make_official(
        db_session,
        level="us_senate",
        state="TX",
        district_code=None,
        full_name="Sen. Foreign Tex",
        email="foreign@tx.gov.example.com",
    )

    _login(compose_client, "sendauthtest@example.com", "password123")

    resp = compose_client.post(
        "/send",
        data={
            "subject": "Security Test",
            "issue": "Trying to send to a foreign official",
            "official_ids": [str(foreign.id)],
            f"body_{foreign.id}": "Dear Senator, please help.",
            f"generated_{foreign.id}": "Generated body.",
        },
    )

    # Empty draft_specs → redirect to /compose, no records created
    assert resp.status_code == 303
    assert resp.headers["location"] == "/compose"

    # Verify no MessageDraft was created for the foreign official
    drafts = (
        await db_session.execute(
            select(MessageDraft).where(MessageDraft.official_id == foreign.id)
        )
    ).scalars().all()
    assert len(drafts) == 0
