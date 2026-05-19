"""
Tests for CensusGeocoder._parse and the resolve_districts service.
"""

import json
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.adapters.geocoder import CensusGeocoder, FakeGeocoder, GeocodeResult
from app.models import UserDistrict
from app.services.districts import AmbiguousAddressError, resolve_districts

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "census_response.json"


# ---------------------------------------------------------------------------
# CensusGeocoder._parse tests (pure, no network)
# ---------------------------------------------------------------------------


def test_parse_census_response():
    raw = json.loads(FIXTURE_PATH.read_text())
    result = CensusGeocoder()._parse(raw)

    assert result.matched is True
    assert isinstance(result.lat, float)
    assert isinstance(result.lng, float)

    # NJ address should have all three district levels
    assert result.districts.get("federal_house"), "federal_house district should be present"
    assert result.districts.get("state_senate"), "state_senate district should be present"
    assert result.districts.get("state_house"), "state_house district should be present"

    # Spot-check the NJ-6 congressional district
    assert result.districts["federal_house"] == "NJ-6"
    # State senate and house for district 17
    assert result.districts["state_senate"] == "NJ-17"
    assert result.districts["state_house"] == "NJ-17"


def test_parse_no_match():
    raw = {"result": {"addressMatches": []}}
    result = CensusGeocoder()._parse(raw)

    assert result.matched is False
    assert result.lat is None
    assert result.lng is None
    assert result.districts == {}


# ---------------------------------------------------------------------------
# resolve_districts service tests (async, in-memory SQLite)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_districts_writes_rows(db_session, user_factory):
    user = await user_factory()
    geocoder = FakeGeocoder()  # returns NJ-07, NJ-21, NJ-21 for all three levels

    address = await resolve_districts(
        session=db_session,
        user_id=user.id,
        street="149 Church St",
        city="New Brunswick",
        state="NJ",
        zip_code="08901",
        geocoder=geocoder,
    )

    assert address.lat == 40.0

    rows = (
        await db_session.execute(
            select(UserDistrict).where(UserDistrict.address_id == address.id)
        )
    ).scalars().all()

    assert len(rows) == 3
    levels = {r.level for r in rows}
    assert levels == {"federal_house", "state_senate", "state_house"}


@pytest.mark.asyncio
async def test_resolve_districts_ambiguous_raises(db_session, user_factory):
    user = await user_factory()
    unmatched = GeocodeResult(
        matched=False,
        lat=None,
        lng=None,
        districts={},
        candidates=["1 Main St", "1 Main Ave"],
    )
    geocoder = FakeGeocoder(result=unmatched)

    with pytest.raises(AmbiguousAddressError) as exc_info:
        await resolve_districts(
            session=db_session,
            user_id=user.id,
            street="1 Main St",
            city="Anytown",
            state="NJ",
            zip_code="00000",
            geocoder=geocoder,
        )

    assert exc_info.value.candidates == ["1 Main St", "1 Main Ave"]
