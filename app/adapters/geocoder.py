from typing import Protocol
from dataclasses import dataclass

import httpx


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
            districts={"federal_house": "NJ-7", "state_senate": "NJ-21", "state_house": "NJ-31"},
            candidates=[],
        )

    async def lookup(self, street, city, state, zip_code) -> GeocodeResult:
        return self._result


_CENSUS_URL = "https://geocoding.geo.census.gov/geocoder/geographies/address"


class CensusGeocoder:
    """Real US Census Geocoder implementation (no API key required)."""

    async def lookup(self, street: str, city: str, state: str, zip_code: str) -> GeocodeResult:
        params = {
            "street": street,
            "city": city,
            "state": state,
            "zip": zip_code,
            "benchmark": "Public_AR_Current",
            "vintage": "Current_Current",
            "layers": "all",
            "format": "json",
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(_CENSUS_URL, params=params)
            response.raise_for_status()
            return self._parse(response.json())

    def _parse(self, raw: dict) -> GeocodeResult:
        """Pure parser — testable without network."""
        matches = raw.get("result", {}).get("addressMatches", [])
        if not matches:
            return GeocodeResult(matched=False, lat=None, lng=None, districts={}, candidates=[])

        match = matches[0]
        coords = match.get("coordinates", {})
        lat = coords.get("y")
        lng = coords.get("x")

        geos = match.get("geographies", {})
        districts: dict[str, str] = {}

        for key, entries in geos.items():
            if not entries:
                continue
            entry = entries[0]

            if "Congressional Districts" in key:
                # e.g. "119th Congressional Districts"; district code in CD119, CD118, etc.
                # Fall back to BASENAME which is the plain district number.
                state_abbr = _fips_to_abbr(entry.get("STATE", ""))
                district_num = entry.get("BASENAME", "")
                # Try CDxxx fields first (more specific)
                for field, val in entry.items():
                    if field.startswith("CD") and field[2:].isdigit():
                        district_num = val.lstrip("0") or val
                        break
                if state_abbr and district_num:
                    districts["federal_house"] = f"{state_abbr}-{district_num.lstrip('0') or district_num}"

            elif "State Legislative Districts - Upper" in key:
                district_num = entry.get("SLDU", entry.get("BASENAME", ""))
                state_abbr = _fips_to_abbr(entry.get("STATE", ""))
                if state_abbr and district_num:
                    districts["state_senate"] = f"{state_abbr}-{district_num.lstrip('0') or district_num}"

            elif "State Legislative Districts - Lower" in key:
                district_num = entry.get("SLDL", entry.get("BASENAME", ""))
                state_abbr = _fips_to_abbr(entry.get("STATE", ""))
                if state_abbr and district_num:
                    districts["state_house"] = f"{state_abbr}-{district_num.lstrip('0') or district_num}"

        return GeocodeResult(
            matched=True,
            lat=float(lat) if lat is not None else None,
            lng=float(lng) if lng is not None else None,
            districts=districts,
            candidates=[],
        )


# FIPS state code → two-letter abbreviation (subset covering all 50 states + DC)
_FIPS_TO_ABBR: dict[str, str] = {
    "01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA",
    "08": "CO", "09": "CT", "10": "DE", "11": "DC", "12": "FL",
    "13": "GA", "15": "HI", "16": "ID", "17": "IL", "18": "IN",
    "19": "IA", "20": "KS", "21": "KY", "22": "LA", "23": "ME",
    "24": "MD", "25": "MA", "26": "MI", "27": "MN", "28": "MS",
    "29": "MO", "30": "MT", "31": "NE", "32": "NV", "33": "NH",
    "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND",
    "39": "OH", "40": "OK", "41": "OR", "42": "PA", "44": "RI",
    "45": "SC", "46": "SD", "47": "TN", "48": "TX", "49": "UT",
    "50": "VT", "51": "VA", "53": "WA", "54": "WV", "55": "WI",
    "56": "WY",
}


def _fips_to_abbr(fips: str) -> str:
    return _FIPS_TO_ABBR.get(fips.zfill(2), "")
