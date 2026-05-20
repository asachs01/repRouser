"""Dashboard router: message history and delivery status."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps import current_user
from app.models import DeliveryAttempt, Message, MessageDraft, Official, User
from app.services.drafting import official_role
from app.services.messages import delivery_status
from app.templates import templates

router = APIRouter()


async def _get_message_or_404(
    session: AsyncSession,
    message_id: str,
    user: User,
) -> Message:
    """Load a message by id, enforcing ownership (returns 404 for not-found or wrong user)."""
    try:
        mid = uuid.UUID(message_id)
    except ValueError:
        raise HTTPException(status_code=404)

    result = await session.execute(select(Message).where(Message.id == mid))
    message = result.scalar_one_or_none()
    if message is None or message.user_id != user.id:
        raise HTTPException(status_code=404)
    return message


async def _load_draft_details(session: AsyncSession, message: Message) -> list[dict]:
    """Return per-draft detail dicts for the message detail / status views."""
    status_map = await delivery_status(session, message.id)

    drafts_result = await session.execute(
        select(MessageDraft).where(MessageDraft.message_id == message.id)
    )
    drafts = drafts_result.scalars().all()

    # Gather ids of failed drafts so we can fetch their latest error text
    failed_draft_ids = [
        d.id for d in drafts if status_map.get(str(d.id)) == "failed"
    ]

    # One query for the latest failed attempt per draft (if any)
    latest_errors: dict[str, str | None] = {}
    for draft_id in failed_draft_ids:
        err_result = await session.execute(
            select(DeliveryAttempt)
            .where(DeliveryAttempt.draft_id == draft_id)
            .order_by(DeliveryAttempt.attempted_at.desc())
            .limit(1)
        )
        attempt = err_result.scalar_one_or_none()
        latest_errors[str(draft_id)] = attempt.error if attempt else None

    details = []
    for draft in drafts:
        official_result = await session.execute(
            select(Official).where(Official.id == draft.official_id)
        )
        official = official_result.scalar_one_or_none()
        did = str(draft.id)
        status = status_map.get(did, "queued")
        details.append(
            {
                "draft": draft,
                "official": official,
                "role": official_role(official) if official else "",
                "status": status,
                "error": latest_errors.get(did),
            }
        )

    return details


@router.get("/")
async def dashboard(
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """List the user's messages, newest first, with a per-message status summary."""
    result = await session.execute(
        select(Message)
        .where(Message.user_id == user.id)
        .order_by(Message.created_at.desc())
    )
    messages = result.scalars().all()

    # Build per-message status summaries
    message_summaries = []
    for msg in messages:
        status_map = await delivery_status(session, msg.id)
        counts: dict[str, int] = {}
        for status in status_map.values():
            counts[status] = counts.get(status, 0) + 1
        message_summaries.append({"message": msg, "counts": counts})

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {"message_summaries": message_summaries, "user": user},
    )


@router.get("/messages/{message_id}")
async def message_detail(
    message_id: str,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Show a message with per-draft delivery status."""
    message = await _get_message_or_404(session, message_id, user)
    draft_details = await _load_draft_details(session, message)

    in_progress = any(d["status"] in ("queued", "sending") for d in draft_details)

    return templates.TemplateResponse(
        request,
        "message_detail.html",
        {
            "message": message,
            "message_id": str(message.id),
            "draft_details": draft_details,
            "in_progress": in_progress,
        },
    )


@router.get("/messages/{message_id}/status")
async def message_status_fragment(
    message_id: str,
    request: Request,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Return just the per-draft status fragment (used by HTMX polling)."""
    message = await _get_message_or_404(session, message_id, user)
    draft_details = await _load_draft_details(session, message)

    in_progress = any(d["status"] in ("queued", "sending") for d in draft_details)

    return templates.TemplateResponse(
        request,
        "message_status.html",
        {
            "message": message,
            "message_id": str(message.id),
            "draft_details": draft_details,
            "in_progress": in_progress,
        },
    )
