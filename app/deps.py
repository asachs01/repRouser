"""Shared FastAPI dependencies."""

import uuid
from collections.abc import AsyncIterator
from typing import Callable

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.claude import AnthropicDrafter, Drafter, FakeDrafter
from app.adapters.email import EmailSender, FakeEmailSender, PostmarkEmailSender
from app.adapters.geocoder import CensusGeocoder, FakeGeocoder, Geocoder
from app.config import get_settings
from app.db import get_session
from app.models import User
from app.services.storage import upload_pending_audio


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


async def confirmed_user(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> User:
    """Return the authenticated, email-confirmed user.

    Redirects to /login if not authenticated, or to /?notice=confirm-required
    if the user exists but has not confirmed their email.
    """
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=303, headers={"Location": "/login"})

    result = await session.execute(select(User).where(User.id == uuid.UUID(user_id)))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    if user.email_confirmed_at is None:
        raise HTTPException(
            status_code=303,
            headers={"Location": "/?notice=confirm-required"},
        )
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


def get_drafter() -> Drafter:
    """Return the appropriate Drafter based on settings."""
    settings = get_settings()
    if settings.use_fake_adapters:
        return FakeDrafter()
    return AnthropicDrafter()


async def get_pool() -> AsyncIterator:
    """Yield an ARQ job pool, closing it after the request."""
    import arq
    from arq.connections import RedisSettings

    settings = get_settings()
    pool = await arq.create_pool(RedisSettings.from_dsn(settings.redis_url))
    try:
        yield pool
    finally:
        pool.close()
        await pool.wait_closed()


def get_audio_uploader() -> Callable[[str, str, bytes], str]:
    """Return a callable (user_id, official_id, data) -> url for audio upload."""
    return upload_pending_audio
