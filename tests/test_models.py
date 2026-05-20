"""ORM model persistence tests using in-memory SQLite."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Address, DeliveryAttempt, Message, MessageDraft, Official, User


@pytest.mark.asyncio
async def test_user_persists(db_session: AsyncSession):
    user = User(email="a@b.com", password_hash="h", full_name="A B")
    db_session.add(user)
    await db_session.commit()
    assert user.id is not None


@pytest.mark.asyncio
async def test_address_linked_to_user(db_session: AsyncSession):
    user = User(email="addr@example.com", password_hash="h", full_name="Addr User")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    address = Address(
        user_id=user.id,
        street="123 Main St",
        city="Springfield",
        state="IL",
        zip="62701",
        lat=39.7817,
        lng=-89.6501,
    )
    db_session.add(address)
    await db_session.commit()
    await db_session.refresh(address)

    assert address.id is not None
    assert address.user_id == user.id


@pytest.mark.asyncio
async def test_message_draft_delivery_chain(db_session: AsyncSession):
    """Persist a Message → MessageDraft → DeliveryAttempt chain."""
    # Create user
    user = User(email="chain@example.com", password_hash="h", full_name="Chain User")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    # Create message
    message = Message(
        user_id=user.id,
        subject="Please support HB 100",
        body_user_input="I urge you to vote yes on HB 100.",
    )
    db_session.add(message)
    await db_session.commit()
    await db_session.refresh(message)

    # Create official
    official = Official(
        level="federal",
        state="IL",
        full_name="Sen. Jane Doe",
        dataset_source="unitedstates",
    )
    db_session.add(official)
    await db_session.commit()
    await db_session.refresh(official)

    # Create draft
    draft = MessageDraft(
        message_id=message.id,
        official_id=official.id,
        channel="email",
        generated_body="Dear Sen. Doe, I urge you to vote yes on HB 100.",
        final_body="Dear Sen. Doe, I urge you to vote yes on HB 100. Sincerely, Chain User",
    )
    db_session.add(draft)
    await db_session.commit()
    await db_session.refresh(draft)

    # Create delivery attempt
    attempt = DeliveryAttempt(
        draft_id=draft.id,
        status="pending",
        provider="postmark",
    )
    db_session.add(attempt)
    await db_session.commit()
    await db_session.refresh(attempt)

    assert attempt.id is not None
    assert attempt.draft_id == draft.id
    assert attempt.status == "pending"


@pytest.mark.asyncio
async def test_user_factory_produces_unique_users(db_session: AsyncSession, user_factory):
    user1 = await user_factory()
    user2 = await user_factory()
    assert user1.id != user2.id
    assert user1.email != user2.email
