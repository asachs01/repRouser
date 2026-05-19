from typing import Protocol
from dataclasses import dataclass, field


@dataclass
class GeocodeResult:
    matched: bool
    lat: float | None
    lng: float | None
    districts: dict[str, str]  # level -> district_code
    candidates: list[str]      # alternative address strings if ambiguous


class Geocoder(Protocol):
    async def lookup(self, street: str, city: str, state: str, zip_code: str) -> GeocodeResult: ...


class FakeGeocoder:
    def __init__(self, result: GeocodeResult | None = None):
        self._result = result or GeocodeResult(
            matched=True, lat=40.0, lng=-74.0,
            districts={"federal_house": "NJ-07", "state_senate": "NJ-21", "state_house": "NJ-21"},
            candidates=[],
        )

    async def lookup(self, street, city, state, zip_code) -> GeocodeResult:
        return self._result


class CensusGeocoder:
    """Real implementation — filled in by Task 6."""

    async def lookup(self, street: str, city: str, state: str, zip_code: str) -> GeocodeResult:
        raise NotImplementedError
