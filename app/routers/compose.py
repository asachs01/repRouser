"""Compose router: issue entry, draft review, voice recording, and send."""

import uuid
from typing import Callable

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.claude import Drafter
from app.config import get_settings
from app.db import get_session
from app.deps import confirmed_user, get_audio_uploader, get_drafter, get_pool
from app.models import Address, Message, User
from app.services.drafting import generate_drafts
from app.services.messages import DraftSpec, SendCapExceeded, create_message
from app.services.officials import officials_for_user
from app.services.turnstile import verify_turnstile
from app.templates import templates

router = APIRouter()

MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB — generous for a ~90s webm voice recording


def _redirect(location: str) -> RedirectResponse:
    return RedirectResponse(url=location, status_code=303)


def _address_string(address: Address) -> str:
    return f"{address.street}, {address.city}, {address.state} {address.zip}"


def _select_officials(all_officials, official_ids: list[str]):
    """Return officials from all_officials whose ids appear in official_ids."""
    wanted = set(official_ids)
    return [o for o in all_officials if str(o.id) in wanted]


@router.get("/compose")
async def compose_page(
    request: Request,
    official_id: str | None = None,
    user: User = Depends(confirmed_user),
    session: AsyncSession = Depends(get_session),
):
    """Render the compose form with a list of the user's officials."""
    officials = await officials_for_user(session, user.id)
    return templates.TemplateResponse(
        request,
        "compose.html",
        {
            "officials": officials,
            "preselected_id": official_id,
        },
    )


@router.post("/compose")
async def compose_submit(
    request: Request,
    subject: str = Form(...),
    issue: str = Form(...),
    official_ids: list[str] = Form(default=[]),
    user: User = Depends(confirmed_user),
    session: AsyncSession = Depends(get_session),
    drafter: Drafter = Depends(get_drafter),
):
    """Handle compose form: validate officials, generate drafts, render draft review."""
    all_officials = await officials_for_user(session, user.id)
    selected = _select_officials(all_officials, official_ids)

    if not selected:
        return templates.TemplateResponse(
            request,
            "compose.html",
            {
                "officials": all_officials,
                "preselected_id": None,
                "error": "Please select at least one official.",
                "subject": subject,
                "issue": issue,
            },
            status_code=422,
        )

    addr_result = await session.execute(
        select(Address)
        .where(Address.user_id == user.id)
        .order_by(Address.geocoded_at.desc())
        .limit(1)
    )
    address = addr_result.scalar_one_or_none()
    if address is None:
        return _redirect("/address")

    transient_message = Message(
        user_id=user.id,
        subject=subject,
        body_user_input=issue,
    )

    drafts = await generate_drafts(
        message=transient_message,
        officials=selected,
        constituent_name=user.full_name,
        constituent_address=_address_string(address),
        drafter=drafter,
    )

    return templates.TemplateResponse(
        request,
        "drafts.html",
        {
            "officials": selected,
            "drafts": drafts,
            "subject": subject,
            "issue": issue,
            "turnstile_site_key": get_settings().turnstile_site_key,
        },
    )


@router.post("/audio/{official_id}")
async def upload_audio(
    official_id: str,
    audio: UploadFile = File(...),
    user: User = Depends(confirmed_user),
    session: AsyncSession = Depends(get_session),
    audio_uploader: Callable = Depends(get_audio_uploader),
):
    """Accept a multipart audio upload for an official and return the storage URL."""
    officials = await officials_for_user(session, user.id)
    if official_id not in {str(o.id) for o in officials}:
        return JSONResponse({"error": "Official not found"}, status_code=404)

    data = await audio.read()
    if len(data) > MAX_AUDIO_BYTES:
        return JSONResponse({"error": "recording too large"}, status_code=413)
    url = audio_uploader(str(user.id), official_id, data)
    return JSONResponse({"url": url})


@router.post("/send")
async def send_message(
    request: Request,
    subject: str = Form(...),
    issue: str = Form(...),
    official_ids: list[str] = Form(default=[]),
    cf_turnstile_response: str = Form("", alias="cf-turnstile-response"),
    user: User = Depends(confirmed_user),
    session: AsyncSession = Depends(get_session),
    pool=Depends(get_pool),
):
    """Build DraftSpecs from form data, create the message, redirect to detail page."""
    settings = get_settings()
    all_officials = await officials_for_user(session, user.id)
    selected = _select_officials(all_officials, official_ids)

    form = await request.form()

    draft_specs: list[DraftSpec] = []
    for official in selected:
        oid = str(official.id)
        final_body = form.get(f"body_{oid}", "") or ""
        generated_body = form.get(f"generated_{oid}", "") or final_body
        audio_url = form.get(f"audio_url_{oid}", "") or None

        draft_specs.append(
            DraftSpec(
                official_id=uuid.UUID(oid),
                channel="voicemail" if audio_url else "email",
                generated_body=str(generated_body),
                final_body=str(final_body),
                audio_key=audio_url,
            )
        )

    if not draft_specs:
        return _redirect("/compose")

    # Verify Turnstile before creating the message
    if not await verify_turnstile(cf_turnstile_response, settings.turnstile_secret):
        drafts = {str(spec.official_id): spec.final_body for spec in draft_specs}
        return templates.TemplateResponse(
            request,
            "drafts.html",
            {
                "officials": selected,
                "drafts": drafts,
                "subject": subject,
                "issue": issue,
                "error": "Bot verification failed. Please try again.",
                "turnstile_site_key": settings.turnstile_site_key,
            },
        )

    try:
        message = await create_message(
            session=session,
            pool=pool,
            user_id=user.id,
            subject=subject,
            body_input=issue,
            drafts=draft_specs,
        )
    except SendCapExceeded:
        drafts = {str(spec.official_id): spec.final_body for spec in draft_specs}
        return templates.TemplateResponse(
            request,
            "drafts.html",
            {
                "officials": selected,
                "drafts": drafts,
                "subject": subject,
                "issue": issue,
                "error": "You have reached your daily send limit. Please try again tomorrow.",
                "turnstile_site_key": settings.turnstile_site_key,
            },
        )

    return _redirect(f"/messages/{message.id}")
