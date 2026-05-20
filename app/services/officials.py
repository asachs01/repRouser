"""
Officials roster sync and lookup service.
"""

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.roster import Roster
from app.models import Address, Official, UserDistrict

logger = logging.getLogger(__name__)

# Map UserDistrict.level → Official.level
_DISTRICT_LEVEL_TO_OFFICIAL_LEVEL: dict[str, str] = {
    "federal_house": "us_house",
    "state_senate": "state_senate",
    "state_house": "state_house",
}


async def sync_roster(session: AsyncSession, roster: Roster) -> dict:
    """Fetch all entries from the given roster and upsert them into the Officials table.

    Natural key: (level, state, district_code, full_name).
    After processing, any Official not seen this run is marked active=False.

    Returns a summary dict: {"upserted": N, "deactivated": M}.
    """
    run_start = datetime.now(tz=timezone.utc)

    entries = await roster.fetch_all()
    upserted = 0

    for entry in entries:
        result = await session.execute(
            select(Official).where(
                Official.level == entry.level,
                Official.state == entry.state,
                Official.district_code == entry.district_code,
                Official.full_name == entry.full_name,
            )
        )
        official = result.scalar_one_or_none()

        if official is None:
            official = Official(
                level=entry.level,
                state=entry.state,
                district_code=entry.district_code,
                full_name=entry.full_name,
                dataset_source=entry.dataset_source,
            )
            session.add(official)

        official.party = entry.party
        official.email = entry.email
        official.webform_url = entry.webform_url
        official.phone = entry.phone
        official.dataset_source = entry.dataset_source
        official.synced_at = run_start
        official.active = True
        upserted += 1

    await session.flush()

    # Deactivate officials not seen in this run
    stale_result = await session.execute(
        select(Official).where(
            (Official.synced_at == None) | (Official.synced_at < run_start)  # noqa: E711
        )
    )
    stale_officials = stale_result.scalars().all()
    for official in stale_officials:
        official.active = False
    deactivated = len(stale_officials)

    await session.commit()
    logger.info("sync_roster complete: upserted=%d deactivated=%d", upserted, deactivated)
    return {"upserted": upserted, "deactivated": deactivated}


async def officials_for_user(session: AsyncSession, user_id) -> list[Official]:
    """Return active officials relevant to the user's most recent address.

    Includes:
    - US House rep matching the user's federal_house district
    - Both US Senators for the user's state
    - State Senate rep for the user's state_senate district
    - State House rep for the user's state_house district
    - Governor if present (level='governor', state match)

    Returns [] if the user has no geocoded address.
    """
    # Find the user's most recent address (newest geocoded_at)
    addr_result = await session.execute(
        select(Address)
        .where(Address.user_id == user_id)
        .order_by(Address.geocoded_at.desc())
        .limit(1)
    )
    address = addr_result.scalar_one_or_none()
    if address is None:
        return []

    # Load the UserDistrict rows for this address
    districts_result = await session.execute(
        select(UserDistrict).where(UserDistrict.address_id == address.id)
    )
    user_districts = districts_result.scalars().all()
    if not user_districts:
        return []

    # Determine the user's state from the address
    state = address.state

    officials: dict[str, Official] = {}  # keyed by official.id to deduplicate

    # Match districted officials (federal_house, state_senate, state_house)
    for ud in user_districts:
        official_level = _DISTRICT_LEVEL_TO_OFFICIAL_LEVEL.get(ud.level)
        if official_level is None:
            continue
        result = await session.execute(
            select(Official).where(
                Official.active == True,  # noqa: E712
                Official.level == official_level,
                Official.state == state,
                Official.district_code == ud.district_code,
            )
        )
        for off in result.scalars().all():
            officials[str(off.id)] = off

    # Include both US Senators for the state
    senators_result = await session.execute(
        select(Official).where(
            Official.active == True,  # noqa: E712
            Official.level == "us_senate",
            Official.state == state,
            Official.district_code == None,  # noqa: E711
        )
    )
    for off in senators_result.scalars().all():
        officials[str(off.id)] = off

    # Include governor if present
    governor_result = await session.execute(
        select(Official).where(
            Official.active == True,  # noqa: E712
            Official.level == "governor",
            Official.state == state,
        )
    )
    for off in governor_result.scalars().all():
        officials[str(off.id)] = off

    return list(officials.values())
