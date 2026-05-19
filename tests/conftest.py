"""
Pytest fixtures for the repRouser test suite.

The test database is an in-memory SQLite instance (sqlite+aiosqlite://).
Env vars are set at the very top of this file — before any app.* import —
so that get_settings() (lru_cache'd) picks up test values on first call.
"""

import os

# Must be set before any app.* import because app.db calls get_settings() at
# module load time and get_settings() is lru_cache'd.
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite://")
os.environ.setdefault("SESSION_SECRET", "test-secret-not-for-production")

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.testclient import TestClient

from app.db import get_session
from app.main import app
from app.models import Base, User

_TEST_DATABASE_URL = "sqlite+aiosqlite://"


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """In-memory SQLite async session, function-scoped."""
    engine = create_async_engine(_TEST_DATABASE_URL)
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

    async def _make(
        email: str | None = None,
        password_hash: str = "hashed",
        full_name: str = "Test User",
    ) -> User:
        resolved_email = email or f"user-{uuid.uuid4().hex[:8]}@example.com"
        user = User(email=resolved_email, password_hash=password_hash, full_name=full_name)
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)
        return user

    return _make


@pytest.fixture
def client(db_session: AsyncSession) -> TestClient:
    """TestClient with the real Postgres session overridden by the test SQLite session."""

    async def _override_get_session():
        yield db_session

    app.dependency_overrides[get_session] = _override_get_session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.pop(get_session, None)
