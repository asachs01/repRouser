"""Tests for the drafting service (Task 10)."""

from __future__ import annotations

import uuid

import pytest

from app.adapters.claude import FakeDrafter, build_messages
from app.models import Message, Official
from app.services.drafting import generate_drafts, official_role


# ---------------------------------------------------------------------------
# build_messages
# ---------------------------------------------------------------------------


def test_build_messages_caches_system_prompt():
    system_blocks, messages = build_messages(
        issue="climate change legislation",
        official_name="Jane Smith",
        official_role="United States Senator",
        constituent_name="Alice Doe",
        constituent_address="123 Main St, Springfield, IL 62701",
    )

    # System block must carry ephemeral cache_control
    assert len(system_blocks) == 1
    block = system_blocks[0]
    assert block["cache_control"] == {"type": "ephemeral"}
    assert len(block["text"]) > 0  # non-empty system prompt

    # User message must reference the variable inputs
    assert len(messages) == 1
    user_msg = messages[0]
    assert user_msg["role"] == "user"
    content = user_msg["content"]
    assert "climate change legislation" in content
    assert "Jane Smith" in content
    assert "Alice Doe" in content


# ---------------------------------------------------------------------------
# official_role mapping
# ---------------------------------------------------------------------------


def test_official_role_mapping():
    cases = {
        "us_senate": "United States Senator",
        "us_house": "United States Representative",
        "governor": "Governor",
        "state_senate": "State Senator",
        "state_house": "State Representative",
    }
    for level, expected_role in cases.items():
        o = Official(
            id=uuid.uuid4(),
            level=level,
            state="IL",
            full_name="Test Official",
            dataset_source="test",
        )
        assert official_role(o) == expected_role


def test_official_role_unknown_level_returns_raw():
    o = Official(
        id=uuid.uuid4(),
        level="city_council",
        state="IL",
        full_name="Test Official",
        dataset_source="test",
    )
    assert official_role(o) == "city_council"


# ---------------------------------------------------------------------------
# generate_drafts — happy path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_generate_drafts_one_per_official():
    message = Message(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        subject="Test Subject",
        body_user_input="Please support the infrastructure bill.",
    )

    officials = [
        Official(
            id=uuid.uuid4(),
            level="us_senate",
            state="IL",
            full_name="Senator Alpha",
            dataset_source="test",
        ),
        Official(
            id=uuid.uuid4(),
            level="us_house",
            state="IL",
            full_name="Representative Beta",
            dataset_source="test",
        ),
        Official(
            id=uuid.uuid4(),
            level="governor",
            state="IL",
            full_name="Governor Gamma",
            dataset_source="test",
        ),
    ]

    drafter = FakeDrafter()
    result = await generate_drafts(
        message=message,
        officials=officials,
        constituent_name="Alice Doe",
        constituent_address="123 Main St, Springfield, IL 62701",
        drafter=drafter,
    )

    assert len(result) == 3
    for official in officials:
        key = str(official.id)
        assert key in result
        body = result[key]
        assert isinstance(body, str)
        # FakeDrafter includes the official's name in the body
        assert official.full_name in body


# ---------------------------------------------------------------------------
# generate_drafts — per-official failure isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_generate_drafts_handles_per_official_failure():
    """A drafter that raises for one official must not block the others."""

    failing_official_id = uuid.uuid4()

    class PartiallyFailingDrafter:
        async def draft(
            self,
            issue: str,
            official_name: str,
            official_role: str,
            constituent_name: str,
            constituent_address: str,
        ) -> str:
            if official_name == "Bad Official":
                raise RuntimeError("Simulated draft failure")
            return f"Dear {official_name}, regarding {issue}. — {constituent_name}"

    message = Message(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        subject="Test",
        body_user_input="Support renewable energy.",
    )

    good_official_1 = Official(
        id=uuid.uuid4(),
        level="us_senate",
        state="CA",
        full_name="Good Official One",
        dataset_source="test",
    )
    bad_official = Official(
        id=failing_official_id,
        level="us_house",
        state="CA",
        full_name="Bad Official",
        dataset_source="test",
    )
    good_official_2 = Official(
        id=uuid.uuid4(),
        level="governor",
        state="CA",
        full_name="Good Official Two",
        dataset_source="test",
    )

    drafter = PartiallyFailingDrafter()
    result = await generate_drafts(
        message=message,
        officials=[good_official_1, bad_official, good_official_2],
        constituent_name="Bob Smith",
        constituent_address="456 Oak Ave, Sacramento, CA 95814",
        drafter=drafter,
    )

    assert len(result) == 3

    # Failing official maps to None
    assert result[str(failing_official_id)] is None

    # Good officials map to strings
    assert isinstance(result[str(good_official_1.id)], str)
    assert isinstance(result[str(good_official_2.id)], str)
