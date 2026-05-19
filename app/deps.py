"""Shared FastAPI dependencies."""

import uuid

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.email import EmailSender, FakeEmailSender, PostmarkEmailSender
from app.adapters.geocoder import CensusGeocoder, FakeGeocoder, Geocoder
from app.config import get_settings
from app.db import get_session
from app.models import User


async def current_user(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> User:
    """Return the authenticated user or redirect to /login."""
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=303, headers={"Location": "/login"})

    result = await session.execute(select(User).where(User.id == uuid.UUID(user_id)))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    return user


async def optional_user(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> User | None:
    """Return the authenticated user or None (no redirect)."""
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    try:
        result = await session.execute(select(User).where(User.id == uuid.UUID(user_id)))
        return result.scalar_one_or_none()
    except ValueError:
        return None


def get_email_sender() -> EmailSender:
    """Return the appropriate EmailSender based on settings."""
    settings = get_settings()
    if settings.use_fake_adapters:
        return FakeEmailSender()
    return PostmarkEmailSender()


def get_geocoder() -> Geocoder:
    """Return the appropriate Geocoder based on settings."""
    settings = get_settings()
    if settings.use_fake_adapters:
        return FakeGeocoder()
    return CensusGeocoder()
