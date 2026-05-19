import logging
from typing import Protocol
from dataclasses import dataclass

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)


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
                district_code="NJ-7",
                full_name="Rep. John Doe",
                party="R",
                email=None,
                webform_url="https://johndoe.house.gov/contact",
                phone="202-555-0102",
                dataset_source="fake",
            ),
        ]


def _build_district_code(state: str, district) -> str | None:
    """Build a canonical district code like 'NJ-7'.

    Senators/governors pass None and get None back.
    For numeric districts, int() strips leading zeros.
    Non-numeric district identifiers are kept as-is after the state prefix.
    """
    if district is None:
        return None
    district_str = str(district)
    try:
        return f"{state}-{int(district_str)}"
    except ValueError:
        # Non-numeric district (e.g. some state-level codes use letters)
        return f"{state}-{district_str}"


_CONGRESS_URL = (
    "https://unitedstates.github.io/congress-legislators/legislators-current.json"
)


class CongressLegislatorsRoster:
    """Fetches current US Congress members from the unitedstates/congress-legislators dataset."""

    async def fetch_all(self) -> list[RosterEntry]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(_CONGRESS_URL)
            response.raise_for_status()
            data = response.json()
        return [self._parse(legislator) for legislator in data]

    def _parse(self, legislator: dict) -> RosterEntry:
        """Map a raw legislator dict to a RosterEntry. Pure — testable without network."""
        term = legislator["terms"][-1]
        term_type = term["type"]
        state = term["state"]

        if term_type == "sen":
            level = "us_senate"
            district_code = None
        else:
            level = "us_house"
            district = term.get("district")
            district_code = _build_district_code(state, district)

        name_parts = legislator.get("name", {})
        full_name = f"{name_parts.get('first', '')} {name_parts.get('last', '')}".strip()

        party = term.get("party")
        phone = term.get("phone")
        # Congress members rarely expose a direct email; use contact form if available
        webform_url = term.get("contact_form") or term.get("url")
        email = None

        return RosterEntry(
            level=level,
            state=state,
            district_code=district_code,
            full_name=full_name,
            party=party,
            email=email,
            webform_url=webform_url,
            phone=phone,
            dataset_source="congress-legislators",
        )


_OPENSTATES_URL = "https://v3.openstates.org/people"

_ORG_CLASSIFICATION_TO_LEVEL = {
    "upper": "state_senate",
    "lower": "state_house",
    "legislature": "state_senate",  # unicameral (e.g. Nebraska)
}


class OpenStatesRoster:
    """Fetches current state legislators from the Open States API v3.

    If openstates_api_key is empty, returns [] without making any network
    request — Phase 1 dev/CI has no key configured.

    Governor coverage: the /people endpoint returns legislators only;
    governors are not included. This is a documented gap for Phase 1.
    """

    async def fetch_all(self) -> list[RosterEntry]:
        api_key = get_settings().openstates_api_key
        if not api_key:
            logger.info(
                "openstates_api_key not configured — skipping OpenStates roster fetch"
            )
            return []

        entries: list[RosterEntry] = []
        page = 1
        per_page = 100

        async with httpx.AsyncClient(
            headers={"X-API-KEY": api_key}, timeout=30.0
        ) as client:
            while True:
                response = await client.get(
                    _OPENSTATES_URL,
                    params={"page": page, "per_page": per_page},
                )
                response.raise_for_status()
                data = response.json()

                results = data.get("results", [])
                for person in results:
                    entry = self._parse(person)
                    if entry is not None:
                        entries.append(entry)

                pagination = data.get("pagination", {})
                total_pages = pagination.get("total_pages", 1)
                if page >= total_pages:
                    break
                page += 1

        return entries

    def _parse(self, person: dict) -> RosterEntry | None:
        """Map a raw Open States person dict to a RosterEntry, or None if unrecognised."""
        role = person.get("current_role") or {}
        org_classification = role.get("org_classification", "")
        level = _ORG_CLASSIFICATION_TO_LEVEL.get(org_classification)
        if level is None:
            # Skip executives, party officials, etc.
            return None

        state = (role.get("state") or "").upper()
        if not state:
            return None

        district_raw = role.get("district")
        district_code = _build_district_code(state, district_raw)

        full_name = person.get("name", "")
        party = person.get("party")

        # Contact info
        email = None
        webform_url = None
        phone = None
        for contact in person.get("contact_details", []):
            ctype = contact.get("type", "")
            value = contact.get("value", "")
            if ctype == "email" and not email:
                email = value
            elif ctype == "voice" and not phone:
                phone = value
            elif ctype == "url" and not webform_url:
                webform_url = value

        if not webform_url:
            webform_url = person.get("links", [{}])[0].get("url") if person.get("links") else None

        return RosterEntry(
            level=level,
            state=state,
            district_code=district_code,
            full_name=full_name,
            party=party,
            email=email,
            webform_url=webform_url,
            phone=phone,
            dataset_source="openstates",
        )


class CombinedRoster:
    """Aggregates CongressLegislatorsRoster and OpenStatesRoster.

    If one source fails with a network/HTTP error, logs the error and
    continues with whatever the other source returned. Unexpected errors
    propagate normally.
    """

    def __init__(
        self,
        congress_roster: Roster | None = None,
        openstates_roster: Roster | None = None,
    ):
        self._congress = congress_roster or CongressLegislatorsRoster()
        self._openstates = openstates_roster or OpenStatesRoster()

    async def fetch_all(self) -> list[RosterEntry]:
        entries: list[RosterEntry] = []

        for roster, name in [
            (self._congress, "CongressLegislatorsRoster"),
            (self._openstates, "OpenStatesRoster"),
        ]:
            try:
                entries.extend(await roster.fetch_all())
            except (httpx.HTTPError, httpx.TransportError) as exc:
                logger.warning("Network error fetching %s: %s", name, exc)

        return entries
