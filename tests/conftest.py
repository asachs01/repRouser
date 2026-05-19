"""
Pytest fixtures for the repRouser test suite.

The test database is an in-memory SQLite instance (sqlite+aiosqlite://).
The FastAPI `client` fixture is deferred to Task 5 when app.main exists.
"""

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models import Base, User

_TEST_DATABASE_URL = "sqlite+aiosqlite://"


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """In-memory SQLite async session, function-scoped."""
    engine = create_async_engine(_TEST_DATABASE_URL, connect_args={"check_same_thread": False})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture
async def user_factory(db_session: AsyncSession):
    """Factory fixture that creates and commits a User with unique email."""
    call_count = 0

    async def _make(
        email: str | None = None,
        password_hash: str = "hashed",
        full_name: str = "Test User",
    ) -> User:
        nonlocal call_count
        call_count += 1
        resolved_email = email or f"user-{uuid.uuid4().hex[:8]}@example.com"
        user = User(email=resolved_email, password_hash=password_hash, full_name=full_name)
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)
        return user

    return _make


# client fixture will be added in Task 5 once app.main exists.
