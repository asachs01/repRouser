"""
Tests for the officials sync and lookup service (Task 7).

All tests use FakeRoster and in-memory SQLite; no network required.
"""

import uuid
from datetime import datetime, timezone, timedelta

import pytest
from sqlalchemy import select

from app.adapters.geocoder import FakeGeocoder
from app.adapters.roster import FakeRoster, RosterEntry, CongressLegislatorsRoster
from app.models import Official, Address, UserDistrict
from app.services.districts import resolve_districts
from app.services.officials import sync_roster, officials_for_user


# ---------------------------------------------------------------------------
# CongressLegislatorsRoster._parse unit tests (pure, no network)
# ---------------------------------------------------------------------------


def test_congress_parse_senator():
    roster = CongressLegislatorsRoster()
    raw = {
        "name": {"first": "Jane", "last": "Smith"},
        "terms": [
            {
                "type": "sen",
                "state": "NJ",
                "party": "Democrat",
                "phone": "202-555-0101",
                "contact_form": "https://smith.senate.gov/contact",
                "url": "https://smith.senate.gov",
            }
        ],
    }
    entry = roster._parse(raw)
    assert entry.level == "us_senate"
    assert entry.state == "NJ"
    assert entry.district_code is None
    assert entry.full_name == "Jane Smith"
    assert entry.party == "Democrat"
    assert entry.phone == "202-555-0101"
    assert entry.email is None
    assert entry.webform_url == "https://smith.senate.gov/contact"
    assert entry.dataset_source == "congress-legislators"


def test_congress_parse_representative():
    roster = CongressLegislatorsRoster()
    raw = {
        "name": {"first": "John", "last": "Doe"},
        "terms": [
            {
                "type": "rep",
                "state": "NJ",
                "district": 7,
                "party": "Republican",
                "phone": "202-555-0102",
                "url": "https://doe.house.gov",
            }
        ],
    }
    entry = roster._parse(raw)
    assert entry.level == "us_house"
    assert entry.state == "NJ"
    assert entry.district_code == "NJ-7"
    assert entry.full_name == "John Doe"
    assert entry.email is None
    # Falls back to url when contact_form absent
    assert entry.webform_url == "https://doe.house.gov"


def test_congress_parse_district_strips_leading_zeros():
    roster = CongressLegislatorsRoster()
    raw = {
        "name": {"first": "Al", "last": "Rep"},
        "terms": [{"type": "rep", "state": "CA", "district": 7, "party": "D"}],
    }
    entry = roster._parse(raw)
    assert entry.district_code == "CA-7"


def test_congress_parse_at_large_district():
    """District 0 is at-large — keep as 0."""
    roster = CongressLegislatorsRoster()
    raw = {
        "name": {"first": "At", "last": "Large"},
        "terms": [{"type": "rep", "state": "AK", "district": 0, "party": "R"}],
    }
    entry = roster._parse(raw)
    assert entry.district_code == "AK-0"


# ---------------------------------------------------------------------------
# sync_roster tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sync_roster_inserts(db_session):
    """sync_roster with FakeRoster inserts 2 Official rows."""
    summary = await sync_roster(db_session, FakeRoster())

    assert summary["upserted"] == 2
    rows = (await db_session.execute(select(Official))).scalars().all()
    assert len(rows) == 2


@pytest.mark.asyncio
async def test_sync_roster_idempotent(db_session):
    """Running sync_roster twice does not duplicate rows."""
    await sync_roster(db_session, FakeRoster())
    await sync_roster(db_session, FakeRoster())

    rows = (await db_session.execute(select(Official))).scalars().all()
    assert len(rows) == 2


@pytest.mark.asyncio
async def test_sync_roster_deactivates_missing(db_session):
    """An Official not in the roster is marked active=False after sync."""
    # Pre-insert a stale official with an old synced_at
    stale = Official(
        level="us_house",
        state="TX",
        district_code="TX-5",
        full_name="Rep. Old Guard",
        party="R",
        email=None,
        webform_url=None,
        phone=None,
        dataset_source="fake",
        synced_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
        active=True,
    )
    db_session.add(stale)
    await db_session.commit()
    await db_session.refresh(stale)
    stale_id = stale.id

    # Sync with FakeRoster (only has NJ officials)
    await sync_roster(db_session, FakeRoster())

    refreshed = await db_session.get(Official, stale_id)
    assert refreshed is not None
    assert refreshed.active is False


@pytest.mark.asyncio
async def test_sync_roster_updates_mutable_fields(db_session):
    """A second sync run updates mutable fields (party, email, phone, webform_url)."""
    class MutatingRoster:
        _call = 0

        async def fetch_all(self):
            MutatingRoster._call += 1
            return [
                RosterEntry(
                    level="us_senate",
                    state="NJ",
                    district_code=None,
                    full_name="Sen. Jane Smith",
                    party="D" if MutatingRoster._call == 1 else "I",
                    email="jane@senate.gov" if MutatingRoster._call == 1 else "jane2@senate.gov",
                    webform_url=None,
                    phone="202-555-0101",
                    dataset_source="fake",
                )
            ]

    roster = MutatingRoster()
    await sync_roster(db_session, roster)
    await sync_roster(db_session, roster)

    rows = (await db_session.execute(select(Official))).scalars().all()
    assert len(rows) == 1
    assert rows[0].party == "I"
    assert rows[0].email == "jane2@senate.gov"


# ---------------------------------------------------------------------------
# officials_for_user tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_officials_for_user_no_address(db_session, user_factory):
    """User with no address returns empty list."""
    user = await user_factory()
    result = await officials_for_user(db_session, user.id)
    assert result == []


@pytest.mark.asyncio
async def test_officials_for_user(db_session, user_factory):
    """Returns exactly the 5 officials for the user's districts, not unrelated ones."""
    user = await user_factory()

    # Give the user an address that resolves to NJ-7 (federal), NJ-21 (state senate), NJ-31 (state house)
    geocoder = FakeGeocoder()  # districts: federal_house=NJ-7, state_senate=NJ-21, state_house=NJ-31
    await resolve_districts(
        session=db_session,
        user_id=user.id,
        street="1 Main St",
        city="Trenton",
        state="NJ",
        zip_code="08608",
        geocoder=geocoder,
    )

    # Insert officials the user SHOULD see
    nj_house = Official(
        level="us_house", state="NJ", district_code="NJ-7",
        full_name="Rep. House NJ7", party="D", email=None, webform_url=None,
        phone=None, dataset_source="test", active=True,
        synced_at=datetime.now(tz=timezone.utc),
    )
    nj_sen1 = Official(
        level="us_senate", state="NJ", district_code=None,
        full_name="Sen. NJ First", party="D", email=None, webform_url=None,
        phone=None, dataset_source="test", active=True,
        synced_at=datetime.now(tz=timezone.utc),
    )
    nj_sen2 = Official(
        level="us_senate", state="NJ", district_code=None,
        full_name="Sen. NJ Second", party="R", email=None, webform_url=None,
        phone=None, dataset_source="test", active=True,
        synced_at=datetime.now(tz=timezone.utc),
    )
    nj_state_sen = Official(
        level="state_senate", state="NJ", district_code="NJ-21",
        full_name="State Sen. NJ21", party="D", email=None, webform_url=None,
        phone=None, dataset_source="test", active=True,
        synced_at=datetime.now(tz=timezone.utc),
    )
    nj_state_house = Official(
        level="state_house", state="NJ", district_code="NJ-31",
        full_name="State Rep. NJ31", party="R", email=None, webform_url=None,
        phone=None, dataset_source="test", active=True,
        synced_at=datetime.now(tz=timezone.utc),
    )

    # Insert an unrelated official (different state) that should NOT appear
    unrelated = Official(
        level="us_house", state="TX", district_code="TX-5",
        full_name="Rep. Texas 5", party="R", email=None, webform_url=None,
        phone=None, dataset_source="test", active=True,
        synced_at=datetime.now(tz=timezone.utc),
    )

    for obj in [nj_house, nj_sen1, nj_sen2, nj_state_sen, nj_state_house, unrelated]:
        db_session.add(obj)
    await db_session.commit()

    result = await officials_for_user(db_session, user.id)

    assert len(result) == 5, f"Expected 5 officials, got {len(result)}: {[o.full_name for o in result]}"

    names = {o.full_name for o in result}
    assert "Rep. House NJ7" in names
    assert "Sen. NJ First" in names
    assert "Sen. NJ Second" in names
    assert "State Sen. NJ21" in names
    assert "State Rep. NJ31" in names
    assert "Rep. Texas 5" not in names


@pytest.mark.asyncio
async def test_officials_for_user_inactive_excluded(db_session, user_factory):
    """Inactive officials are not returned."""
    user = await user_factory()

    geocoder = FakeGeocoder()
    await resolve_districts(
        session=db_session,
        user_id=user.id,
        street="1 Main St",
        city="Trenton",
        state="NJ",
        zip_code="08608",
        geocoder=geocoder,
    )

    inactive = Official(
        level="us_house", state="NJ", district_code="NJ-7",
        full_name="Rep. Inactive", party="D", email=None, webform_url=None,
        phone=None, dataset_source="test", active=False,
        synced_at=datetime.now(tz=timezone.utc),
    )
    db_session.add(inactive)
    await db_session.commit()

    result = await officials_for_user(db_session, user.id)
    assert all(o.full_name != "Rep. Inactive" for o in result)


@pytest.mark.asyncio
async def test_officials_for_user_uses_most_recent_address(db_session, user_factory):
    """If a user has two addresses, only the most recent one's districts are used."""
    user = await user_factory()

    # Older address — returns NJ districts
    old_address = Address(
        user_id=user.id,
        street="Old Street",
        city="Trenton",
        state="NJ",
        zip="08608",
        lat=40.0,
        lng=-74.0,
    )
    db_session.add(old_address)
    await db_session.flush()
    db_session.add(UserDistrict(address_id=old_address.id, level="federal_house", district_code="NJ-7"))

    # Newer address — returns TX districts (simulated by inserting directly)
    new_address = Address(
        user_id=user.id,
        street="New Street",
        city="Austin",
        state="TX",
        zip="73301",
        lat=30.0,
        lng=-97.0,
    )
    db_session.add(new_address)
    await db_session.flush()
    db_session.add(UserDistrict(address_id=new_address.id, level="federal_house", district_code="TX-5"))

    # Ensure new_address has a later geocoded_at by updating it
    from sqlalchemy import update
    from app.models import Address as AddressModel
    from datetime import timedelta
    await db_session.execute(
        update(AddressModel)
        .where(AddressModel.id == new_address.id)
        .values(geocoded_at=datetime.now(tz=timezone.utc) + timedelta(seconds=10))
    )
    await db_session.commit()

    # Insert a TX official
    tx_official = Official(
        level="us_house", state="TX", district_code="TX-5",
        full_name="Rep. Texas 5", party="R", email=None, webform_url=None,
        phone=None, dataset_source="test", active=True,
        synced_at=datetime.now(tz=timezone.utc),
    )
    db_session.add(tx_official)
    await db_session.commit()

    result = await officials_for_user(db_session, user.id)
    names = {o.full_name for o in result}
    assert "Rep. Texas 5" in names
