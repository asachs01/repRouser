from typing import Protocol
from dataclasses import dataclass


@dataclass
class RosterEntry:
    level: str
    state: str
    district_code: str | None
    full_name: str
    party: str | None
    email: str | None
    webform_url: str | None
    phone: str | None
    dataset_source: str


class Roster(Protocol):
    async def fetch_all(self) -> list[RosterEntry]: ...


class FakeRoster:
    async def fetch_all(self) -> list[RosterEntry]:
        return [
            RosterEntry(
                level="us_senate",
                state="NJ",
                district_code=None,
                full_name="Sen. Jane Smith",
                party="D",
                email="jane.smith@senate.gov",
                webform_url=None,
                phone="202-555-0101",
                dataset_source="fake",
            ),
            RosterEntry(
                level="us_house",
                state="NJ",
                district_code="NJ-07",
                full_name="Rep. John Doe",
                party="R",
                email="john.doe@house.gov",
                webform_url=None,
                phone="202-555-0102",
                dataset_source="fake",
            ),
        ]


class CongressLegislatorsRoster:
    """Real implementation — filled in by Task 7."""

    async def fetch_all(self) -> list[RosterEntry]:
        raise NotImplementedError


class OpenStatesRoster:
    """Real implementation — filled in by Task 7."""

    async def fetch_all(self) -> list[RosterEntry]:
        raise NotImplementedError


class CombinedRoster:
    """Real implementation — filled in by Task 7."""

    async def fetch_all(self) -> list[RosterEntry]:
        raise NotImplementedError
