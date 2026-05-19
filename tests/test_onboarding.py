"""Tests for the onboarding router (address entry and officials display)."""

import pytest
import pytest_asyncio
from sqlalchemy import select
from starlette.testclient import TestClient

from app.adapters.geocoder import FakeGeocoder, GeocodeResult
from app.deps import get_geocoder
from app.main import app
from app.models import Address, Official, UserDistrict
from app.security import hash_password


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_geocoder() -> FakeGeocoder:
    """Default FakeGeocoder: returns NJ-7/NJ-21/NJ-31, matched=True."""
    return FakeGeocoder()


@pytest.fixture
def onboarding_client(db_session, fake_geocoder: FakeGeocoder) -> TestClient:
    """TestClient with DB and geocoder overridden; does NOT follow redirects."""
    from app.db import get_session

    async def _override_get_session():
        yield db_session

    app.dependency_overrides[get_session] = _override_get_session
    app.dependency_overrides[get_geocoder] = lambda: fake_geocoder

    with TestClient(app, follow_redirects=False) as c:
        yield c

    app.dependency_overrides.pop(get_session, None)
    app.dependency_overrides.pop(get_geocoder, None)


def _login(client: TestClient, email: str, password: str) -> None:
    """Log a user in by POSTing to /login (skips turnstile in test mode)."""
    client.post(
        "/login",
        data={
            "email": email,
            "password": password,
            "cf-turnstile-response": "dummy",
        },
    )


async def _create_confirmed_user(db_session, email: str, password: str, full_name: str = "Test User"):
    """Create a user with a confirmed email directly in the database."""
    from datetime import datetime, timezone

    user = __import__("app.models", fromlist=["User"]).User(
        email=email,
        password_hash=hash_password(password),
        full_name=full_name,
        email_confirmed_at=datetime.now(tz=timezone.utc),
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_address_requires_login(onboarding_client):
    """GET /address without a session redirects to /login."""
    resp = onboarding_client.get("/address")
    assert resp.status_code == 303
    assert "/login" in resp.headers["location"]


@pytest.mark.asyncio
async def test_post_address_resolves_and_redirects(onboarding_client, db_session):
    """POST /address with valid address redirects to /officials and creates DB rows."""
    user = await _create_confirmed_user(db_session, "addr_ok@example.com", "password123")
    _login(onboarding_client, "addr_ok@example.com", "password123")

    resp = onboarding_client.post(
        "/address",
        data={
            "street": "123 Main St",
            "city": "Springfield",
            "state": "NJ",
            "zip": "07001",
        },
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/officials"

    # Exactly one Address row
    addresses = (
        await db_session.execute(select(Address).where(Address.user_id == user.id))
    ).scalars().all()
    assert len(addresses) == 1

    # Exactly three UserDistrict rows
    districts = (
        await db_session.execute(
            select(UserDistrict).where(UserDistrict.address_id == addresses[0].id)
        )
    ).scalars().all()
    assert len(districts) == 3


@pytest.mark.asyncio
async def test_post_address_replaces_existing(onboarding_client, db_session):
    """Submitting a second address replaces the first — still exactly 1 Address and 3 UserDistrict rows."""
    user = await _create_confirmed_user(db_session, "replace@example.com", "password123")
    _login(onboarding_client, "replace@example.com", "password123")

    # First submission
    onboarding_client.post(
        "/address",
        data={"street": "1 First St", "city": "Oldtown", "state": "NJ", "zip": "07001"},
    )

    # Second submission
    onboarding_client.post(
        "/address",
        data={"street": "2 Second Ave", "city": "Newtown", "state": "NJ", "zip": "07002"},
    )

    addresses = (
        await db_session.execute(select(Address).where(Address.user_id == user.id))
    ).scalars().all()
    assert len(addresses) == 1

    districts = (
        await db_session.execute(
            select(UserDistrict).where(UserDistrict.address_id == addresses[0].id)
        )
    ).scalars().all()
    assert len(districts) == 3

    # No district rows orphaned from the replaced address.
    all_districts = (await db_session.execute(select(UserDistrict))).scalars().all()
    assert len(all_districts) == 3


@pytest.mark.asyncio
async def test_post_address_ambiguous(db_session, fake_geocoder):
    """POST /address with an unmatched geocode returns 200 with candidate list."""
    from app.db import get_session

    # Override geocoder with an ambiguous result
    ambiguous_result = GeocodeResult(
        matched=False,
        lat=None,
        lng=None,
        districts={},
        candidates=["1 Main St", "1 Main Ave"],
    )
    ambiguous_geocoder = FakeGeocoder(ambiguous_result)

    async def _override_get_session():
        yield db_session

    app.dependency_overrides[get_session] = _override_get_session
    app.dependency_overrides[get_geocoder] = lambda: ambiguous_geocoder

    try:
        user = await _create_confirmed_user(db_session, "ambig@example.com", "password123")

        with TestClient(app, follow_redirects=False) as c:
            _login(c, "ambig@example.com", "password123")
            resp = c.post(
                "/address",
                data={"street": "1 Main St", "city": "Anytown", "state": "NJ", "zip": "00000"},
            )

        assert resp.status_code == 200
        assert "1 Main St" in resp.text
        assert "1 Main Ave" in resp.text
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(get_geocoder, None)


@pytest.mark.asyncio
async def test_officials_redirects_without_address(onboarding_client, db_session):
    """GET /officials with no address redirects to /address."""
    await _create_confirmed_user(db_session, "noaddr@example.com", "password123")
    _login(onboarding_client, "noaddr@example.com", "password123")

    resp = onboarding_client.get("/officials")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/address"


@pytest.mark.asyncio
async def test_officials_lists_user_officials(onboarding_client, db_session):
    """GET /officials after address submission lists matching officials by name."""
    user = await _create_confirmed_user(db_session, "officials@example.com", "password123")
    _login(onboarding_client, "officials@example.com", "password123")

    # Submit address (FakeGeocoder gives NJ-7 / NJ-21 / NJ-31)
    onboarding_client.post(
        "/address",
        data={"street": "123 Main St", "city": "Springfield", "state": "NJ", "zip": "07001"},
    )

    # Insert matching officials
    officials_to_insert = [
        Official(
            level="us_house",
            state="NJ",
            district_code="NJ-7",
            full_name="Rep. House Rep",
            party="D",
            dataset_source="test",
            active=True,
        ),
        Official(
            level="us_senate",
            state="NJ",
            district_code=None,
            full_name="Sen. Senator One",
            party="D",
            dataset_source="test",
            active=True,
        ),
        Official(
            level="state_senate",
            state="NJ",
            district_code="NJ-21",
            full_name="State Sen. Twenty One",
            party="R",
            dataset_source="test",
            active=True,
        ),
        Official(
            level="state_house",
            state="NJ",
            district_code="NJ-31",
            full_name="State Rep. Thirty One",
            party="R",
            dataset_source="test",
            active=True,
        ),
    ]
    for off in officials_to_insert:
        db_session.add(off)
    await db_session.commit()

    resp = onboarding_client.get("/officials")
    assert resp.status_code == 200
    assert "Rep. House Rep" in resp.text
    assert "Sen. Senator One" in resp.text
    assert "State Sen. Twenty One" in resp.text
    assert "State Rep. Thirty One" in resp.text
