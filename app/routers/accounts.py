"""Account routes: signup, email confirmation, login, logout."""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.email import EmailSender
from app.config import get_settings
from app.db import get_session
from app.deps import get_email_sender
from app.models import User
from app.security import hash_password, make_token, read_token, verify_password
from app.services.turnstile import verify_turnstile
from app.templates import templates

router = APIRouter()


def _redirect(location: str) -> RedirectResponse:
    return RedirectResponse(url=location, status_code=303)


def _invalid_confirm_response(request: Request, turnstile_site_key: str):
    return templates.TemplateResponse(
        request,
        "login.html",
        {"turnstile_site_key": turnstile_site_key, "error": "Confirmation link is invalid or expired."},
        status_code=200,
    )


# ---------------------------------------------------------------------------
# Signup
# ---------------------------------------------------------------------------


@router.get("/signup")
async def signup_page(request: Request):
    settings = get_settings()
    return templates.TemplateResponse(
        request,
        "signup.html",
        {"turnstile_site_key": settings.turnstile_site_key, "error": None},
    )


@router.post("/signup")
async def signup(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    cf_turnstile_response: str = Form("", alias="cf-turnstile-response"),
    session: AsyncSession = Depends(get_session),
    email_sender: EmailSender = Depends(get_email_sender),
):
    settings = get_settings()

    def _render_error(error: str):
        return templates.TemplateResponse(
            request,
            "signup.html",
            {"turnstile_site_key": settings.turnstile_site_key, "error": error},
            status_code=200,
        )

    # Verify Turnstile
    if not await verify_turnstile(cf_turnstile_response, settings.turnstile_secret):
        return _render_error("Bot verification failed. Please try again.")

    # Check for duplicate email
    result = await session.execute(select(User).where(User.email == email))
    if result.scalar_one_or_none() is not None:
        return _render_error("An account with that email already exists.")

    # Create user
    user = User(email=email, password_hash=hash_password(password), full_name=full_name)
    session.add(user)
    await session.commit()
    await session.refresh(user)

    # Send confirmation email
    token = make_token({"user_id": str(user.id)}, settings.session_secret)
    confirm_url = f"{settings.base_url}/confirm/{token}"
    await email_sender.send(
        to=user.email,
        reply_to=settings.postmark_from_email,
        subject="Confirm your repRouser account",
        body=f"Please confirm your account by visiting:\n\n{confirm_url}\n",
    )

    return _redirect("/login?confirm=sent")


# ---------------------------------------------------------------------------
# Email confirmation
# ---------------------------------------------------------------------------


@router.get("/confirm/{token}")
async def confirm_email(
    token: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    settings = get_settings()
    payload = read_token(token, settings.session_secret)
    if payload is None:
        return _invalid_confirm_response(request, settings.turnstile_site_key)

    user_id = payload.get("user_id")
    try:
        user_uuid = uuid.UUID(user_id)
    except (ValueError, TypeError):
        return _invalid_confirm_response(request, settings.turnstile_site_key)

    result = await session.execute(select(User).where(User.id == user_uuid))
    user = result.scalar_one_or_none()
    if user is None:
        return _invalid_confirm_response(request, settings.turnstile_site_key)

    user.email_confirmed_at = datetime.now(tz=timezone.utc)
    await session.commit()
    return _redirect("/login?confirmed=1")


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------


@router.get("/login")
async def login_page(request: Request):
    settings = get_settings()
    return templates.TemplateResponse(
        request,
        "login.html",
        {"turnstile_site_key": settings.turnstile_site_key, "error": None},
    )


@router.post("/login")
async def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    cf_turnstile_response: str = Form("", alias="cf-turnstile-response"),
    session: AsyncSession = Depends(get_session),
):
    settings = get_settings()

    def _render_error(error: str):
        return templates.TemplateResponse(
            request,
            "login.html",
            {"turnstile_site_key": settings.turnstile_site_key, "error": error},
            status_code=200,
        )

    # Verify Turnstile
    if not await verify_turnstile(cf_turnstile_response, settings.turnstile_secret):
        return _render_error("Bot verification failed. Please try again.")

    # Look up user
    result = await session.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()

    if user is None or not verify_password(password, user.password_hash):
        return _render_error("Invalid email or password.")

    request.session["user_id"] = str(user.id)
    return _redirect("/")


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return _redirect("/login")
