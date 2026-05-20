"""Onboarding routes: address entry and officials display."""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.geocoder import Geocoder
from app.db import get_session
from app.deps import current_user, get_geocoder
from app.models import Address, User
from app.services.districts import AmbiguousAddressError, replace_user_address
from app.services.officials import officials_for_user
from app.templates import templates

router = APIRouter()

# Ordered list of (level, friendly label) for display grouping
_LEVEL_GROUPS = [
    ("us_senate", "U.S. Senate"),
    ("us_house", "U.S. House"),
    ("governor", "Governor"),
    ("state_senate", "State Senate"),
    ("state_house", "State House"),
]


def _redirect(location: str) -> RedirectResponse:
    return RedirectResponse(url=location, status_code=303)


@router.get("/address")
async def address_page(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Render the address entry form, pre-filled with the user's existing address if any."""
    result = await session.execute(
        select(Address).where(Address.user_id == user.id).order_by(Address.geocoded_at.desc()).limit(1)
    )
    address = result.scalar_one_or_none()
    return templates.TemplateResponse(
        request,
        "address.html",
        {"address": address},
    )


@router.post("/address")
async def address_submit(
    request: Request,
    street: str = Form(...),
    city: str = Form(...),
    state: str = Form(...),
    zip: str = Form(...),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
    geocoder: Geocoder = Depends(get_geocoder),
):
    """Handle address form submission: resolve districts and redirect to /officials."""
    try:
        await replace_user_address(
            session=session,
            user_id=user.id,
            street=street,
            city=city,
            state=state,
            zip_code=zip,
            geocoder=geocoder,
        )
    except AmbiguousAddressError as exc:
        return templates.TemplateResponse(
            request,
            "address.html",
            {
                "address": None,
                "error": "We couldn't resolve that address. Please try one of the suggestions below.",
                "candidates": exc.candidates,
            },
            status_code=200,
        )

    return _redirect("/officials")


@router.get("/officials")
async def officials_page(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Display the user's elected officials, grouped by level."""
    # Check if the user has an address; redirect to /address if not
    addr_result = await session.execute(
        select(Address).where(Address.user_id == user.id).limit(1)
    )
    if addr_result.scalar_one_or_none() is None:
        return _redirect("/address")

    officials = await officials_for_user(session, user.id)

    # Group officials by level
    by_level: dict[str, list] = {level: [] for level, _ in _LEVEL_GROUPS}
    for official in officials:
        if official.level in by_level:
            by_level[official.level].append(official)

    groups = [
        {"level": level, "label": label, "officials": by_level[level]}
        for level, label in _LEVEL_GROUPS
    ]

    return templates.TemplateResponse(
        request,
        "officials.html",
        {"groups": groups},
    )
