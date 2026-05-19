from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.geocoder import Geocoder, GeocodeResult
from app.models import Address, UserDistrict


class AmbiguousAddressError(Exception):
    def __init__(self, candidates: list[str]):
        self.candidates = candidates
        super().__init__("address could not be resolved")


async def resolve_districts(
    session: AsyncSession,
    user_id,
    street: str,
    city: str,
    state: str,
    zip_code: str,
    geocoder: Geocoder,
) -> Address:
    result: GeocodeResult = await geocoder.lookup(street, city, state, zip_code)
    if not result.matched:
        raise AmbiguousAddressError(result.candidates)

    address = Address(
        user_id=user_id,
        street=street,
        city=city,
        state=state,
        zip=zip_code,
        lat=result.lat,
        lng=result.lng,
    )
    session.add(address)
    await session.flush()

    for level, code in result.districts.items():
        session.add(UserDistrict(address_id=address.id, level=level, district_code=code))

    await session.commit()
    return address
