"""Tests for the accounts router (signup, confirm, login, logout)."""

import re

import pytest
import pytest_asyncio
from starlette.testclient import TestClient

from app.adapters.email import FakeEmailSender
from app.deps import get_email_sender
from app.main import app
from app.models import User
from app.security import hash_password


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_email_sender() -> FakeEmailSender:
    """A single shared FakeEmailSender instance the tests can inspect."""
    return FakeEmailSender()


@pytest.fixture
def client(db_session, fake_email_sender: FakeEmailSender) -> TestClient:
    """TestClient with DB and email sender overridden."""
    from app.db import get_session

    async def _override_get_session():
        yield db_session

    app.dependency_overrides[get_session] = _override_get_session
    app.dependency_overrides[get_email_sender] = lambda: fake_email_sender

    with TestClient(app, follow_redirects=False) as c:
        yield c

    app.dependency_overrides.pop(get_session, None)
    app.dependency_overrides.pop(get_email_sender, None)


def _signup_payload(
    email: str = "alice@example.com",
    password: str = "hunter2hunter2",
    full_name: str = "Alice Example",
) -> dict:
    return {
        "full_name": full_name,
        "email": email,
        "password": password,
        "cf-turnstile-response": "dummy-token",
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_signup_creates_unconfirmed_user(client, db_session, fake_email_sender):
    """POST /signup creates an unconfirmed user and sends a confirmation email."""
    resp = client.post("/signup", data=_signup_payload())

    assert resp.status_code == 303
    assert resp.headers["location"] == "/login?confirm=sent"

    # One email sent whose body contains /confirm/
    assert len(fake_email_sender.sent) == 1
    assert "/confirm/" in fake_email_sender.sent[0]["body"]


@pytest.mark.asyncio
async def test_signup_creates_unconfirmed_user_db(client, db_session, fake_email_sender):
    """The created user row has email_confirmed_at = None."""
    from sqlalchemy import select

    client.post("/signup", data=_signup_payload(email="bob@example.com"))

    result = await db_session.execute(select(User).where(User.email == "bob@example.com"))
    user = result.scalar_one_or_none()
    assert user is not None
    assert user.email_confirmed_at is None


def test_signup_duplicate_email(client, fake_email_sender):
    """Signing up twice with the same email shows an error on the second attempt."""
    payload = _signup_payload(email="dup@example.com")
    client.post("/signup", data=payload)

    resp2 = client.post("/signup", data=payload)
    assert resp2.status_code == 200
    assert "An account with that email already exists." in resp2.text


@pytest.mark.asyncio
async def test_confirm_sets_confirmed(client, db_session, fake_email_sender):
    """GET /confirm/{token} marks the user's email as confirmed."""
    from sqlalchemy import select

    client.post("/signup", data=_signup_payload(email="confirm@example.com"))

    # Extract token from confirmation URL in the email body
    body = fake_email_sender.sent[0]["body"]
    match = re.search(r"/confirm/([^\s]+)", body)
    assert match, f"No /confirm/ token found in email body: {body!r}"
    token = match.group(1)

    resp = client.get(f"/confirm/{token}")
    assert resp.status_code == 303
    assert "confirmed=1" in resp.headers["location"]

    # Reload user and check confirmed_at is set
    result = await db_session.execute(select(User).where(User.email == "confirm@example.com"))
    user = result.scalar_one()
    assert user.email_confirmed_at is not None


@pytest.mark.asyncio
async def test_login_success(client, db_session, fake_email_sender):
    """A confirmed user can log in and the session is set."""
    from sqlalchemy import select

    # Create user via signup then confirm
    client.post("/signup", data=_signup_payload(email="login_ok@example.com", password="correctpassword"))
    body = fake_email_sender.sent[0]["body"]
    token = re.search(r"/confirm/([^\s]+)", body).group(1)
    client.get(f"/confirm/{token}")

    resp = client.post(
        "/login",
        data={
            "email": "login_ok@example.com",
            "password": "correctpassword",
            "cf-turnstile-response": "dummy",
        },
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"


def test_login_wrong_password(client, fake_email_sender):
    """Wrong password re-renders the login form with an error."""
    client.post("/signup", data=_signup_payload(email="wrongpw@example.com", password="rightpassword"))

    resp = client.post(
        "/login",
        data={
            "email": "wrongpw@example.com",
            "password": "badpassword",
            "cf-turnstile-response": "dummy",
        },
    )
    assert resp.status_code == 200
    assert "Invalid email or password." in resp.text


def test_logout_clears_session(client, fake_email_sender):
    """After login, POST /logout redirects to /login."""
    # Sign up and confirm
    client.post("/signup", data=_signup_payload(email="logout@example.com", password="mypassword1"))
    body = fake_email_sender.sent[0]["body"]
    token = re.search(r"/confirm/([^\s]+)", body).group(1)
    client.get(f"/confirm/{token}")

    # Log in
    client.post(
        "/login",
        data={
            "email": "logout@example.com",
            "password": "mypassword1",
            "cf-turnstile-response": "dummy",
        },
    )

    # Logout
    resp = client.post("/logout")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"
