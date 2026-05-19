"""
Postmark delivery/bounce webhook handler.

This endpoint is intentionally unauthenticated — it is a provider callback.
Webhooks must return HTTP 200 for all inputs so the provider does not retry.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import DeliveryAttempt

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/postmark")
async def postmark_webhook(
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    try:
        payload = await request.json()
    except Exception:
        return {"ok": True}

    record_type = payload.get("RecordType", "")
    message_id = payload.get("MessageID", "")

    # Ignore record types we don't handle
    if record_type not in ("Delivery", "Bounce"):
        return {"ok": True}

    # Look up the attempt by provider + provider_message_id
    result = await session.execute(
        select(DeliveryAttempt).where(
            DeliveryAttempt.provider == "postmark",
            DeliveryAttempt.provider_message_id == message_id,
        )
    )
    attempt = result.scalar_one_or_none()

    # Unknown MessageID — return 200 without error so Postmark won't retry
    if attempt is None:
        return {"ok": True}

    now = datetime.now(timezone.utc)

    if record_type == "Delivery":
        attempt.status = "delivered"
        attempt.completed_at = now
    elif record_type == "Bounce":
        description = payload.get("Description") or "bounced"
        attempt.status = "failed"
        attempt.error = description
        attempt.completed_at = now

    await session.commit()
    return {"ok": True}
