"""Drafting service — generates letter text for each official via a Drafter."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.adapters.claude import Drafter
    from app.models import Message, Official

logger = logging.getLogger(__name__)

_LEVEL_TO_ROLE: dict[str, str] = {
    "us_senate": "United States Senator",
    "us_house": "United States Representative",
    "governor": "Governor",
    "state_senate": "State Senator",
    "state_house": "State Representative",
}


def official_role(official: "Official") -> str:
    """Return a human-readable role string for an official's level."""
    return _LEVEL_TO_ROLE.get(official.level, official.level)


async def generate_drafts(
    message: "Message",
    officials: list["Official"],
    constituent_name: str,
    constituent_address: str,
    drafter: "Drafter",
) -> dict[str, str | None]:
    """Generate draft text for each official.

    Failures are caught per-official so one bad draft does not block the rest.

    Returns:
        Mapping of str(official.id) → generated body (or None on failure).
    """
    results: dict[str, str | None] = {}

    for official in officials:
        try:
            body = await drafter.draft(
                issue=message.body_user_input,
                official_name=official.full_name,
                official_role=official_role(official),
                constituent_name=constituent_name,
                constituent_address=constituent_address,
            )
            results[str(official.id)] = body
        except Exception:
            logger.exception(
                "Failed to draft message for official %s (%s)",
                official.id,
                official.full_name,
            )
            results[str(official.id)] = None

    return results
