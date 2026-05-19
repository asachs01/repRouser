# repRouser Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the core outreach engine — a public web app where a user looks up their state/federal officials by address, drafts an AI-assisted message about an issue, and sends it by email or by a self-recorded voicemail, with honest delivery tracking.

**Architecture:** A FastAPI + HTMX monolith backed by Postgres and Redis. The web process handles requests and enqueues work; an ARQ worker performs slow/flaky delivery and the nightly officials-roster sync. Every external service sits behind a thin adapter with a real and a fake implementation pinned by a shared contract test.

**Tech Stack:** Python 3.12, FastAPI, Jinja2 + HTMX, SQLAlchemy 2.0 (async) + Alembic, PostgreSQL, Redis, ARQ, Anthropic SDK, Postmark, Twilio, Cloudflare Turnstile, DigitalOcean Spaces (boto3), pytest.

---

## File Structure

```
repRouser/
  app/
    __init__.py
    config.py            # Settings from env vars
    db.py                # Async engine, session factory
    models.py            # SQLAlchemy ORM models
    main.py              # FastAPI app, router registration
    security.py          # Password hashing, session helpers
    templates/           # Jinja2 templates
    static/
      js/recorder.js     # MediaRecorder audio capture
    routers/
      accounts.py        # signup/confirm/login/logout
      onboarding.py      # address entry + district display
      compose.py         # issue entry, draft review, send
      dashboard.py       # message + delivery status views
    services/
      districts.py       # address -> districts
      officials.py       # districts -> officials, roster sync
      drafting.py        # Claude draft generation
      messages.py        # orchestration: persist + enqueue
      turnstile.py       # CAPTCHA verification
      storage.py         # object-storage upload for audio
    adapters/
      geocoder.py        # Census Geocoder real + fake
      roster.py          # congress-legislators + Open States real + fake
      claude.py          # Anthropic real + fake
      email.py           # Postmark real + fake
      voicemail.py       # Twilio real + fake
    worker.py            # ARQ worker settings + job functions
  alembic/               # migrations
  tests/
    conftest.py
    fakes/               # shared fake adapters
    ...
  pyproject.toml
  alembic.ini
  .env.example
  docker-compose.yml     # local Postgres + Redis
  CHANGELOG.md
```

---

## Task 1: Project scaffold and configuration

**Files:**
- Create: `pyproject.toml`, `.env.example`, `docker-compose.yml`, `app/__init__.py`, `app/config.py`, `CHANGELOG.md`
- Test: `tests/test_config.py`

- [ ] **Step 1: Write `pyproject.toml`**

```toml
[project]
name = "reprouser"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
  "fastapi>=0.115",
  "uvicorn[standard]>=0.32",
  "jinja2>=3.1",
  "python-multipart>=0.0.12",
  "sqlalchemy[asyncio]>=2.0",
  "asyncpg>=0.30",
  "alembic>=1.14",
  "arq>=0.26",
  "redis>=5.2",
  "pydantic-settings>=2.6",
  "anthropic>=0.40",
  "httpx>=0.27",
  "boto3>=1.35",
  "argon2-cffi>=23.1",
  "itsdangerous>=2.2",
  "pyyaml>=6.0",
]

[project.optional-dependencies]
dev = ["pytest>=8.3", "pytest-asyncio>=0.24", "aiosqlite>=0.20"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
```

- [ ] **Step 2: Write `app/config.py`**

```python
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    redis_url: str = "redis://localhost:6379/0"
    session_secret: str
    base_url: str = "http://localhost:8000"

    anthropic_api_key: str = ""
    postmark_token: str = ""
    postmark_from_email: str = "no-reply@reprouser.org"
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    turnstile_secret: str = ""
    turnstile_site_key: str = ""
    openstates_api_key: str = ""

    spaces_key: str = ""
    spaces_secret: str = ""
    spaces_bucket: str = "reprouser-audio"
    spaces_region: str = "nyc3"
    spaces_endpoint: str = "https://nyc3.digitaloceanspaces.com"

    daily_send_cap: int = 20
    use_fake_adapters: bool = False


def get_settings() -> Settings:
    return Settings()
```

- [ ] **Step 3: Write `.env.example`** with every key from `Settings` and placeholder values; write `docker-compose.yml` with `postgres:16` (db `reprouser`, user/pass `reprouser`) and `redis:7` services; write `CHANGELOG.md` with a `## [Unreleased]` section per keepachangelog 1.1.0.

- [ ] **Step 4: Write the failing test** `tests/test_config.py`

```python
import os
from app.config import Settings


def test_settings_load_from_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://x/y")
    monkeypatch.setenv("SESSION_SECRET", "secret")
    s = Settings(_env_file=None)
    assert s.database_url == "postgresql+asyncpg://x/y"
    assert s.daily_send_cap == 20
```

- [ ] **Step 5: Run test** — `pytest tests/test_config.py -v` — Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml .env.example docker-compose.yml app/ tests/ CHANGELOG.md
git commit -m "chore: project scaffold and configuration"
```

---

## Task 2: Database engine and ORM models

**Files:**
- Create: `app/db.py`, `app/models.py`, `alembic.ini`, `alembic/env.py`, `alembic/versions/0001_initial.py`
- Test: `tests/test_models.py`, `tests/conftest.py`

- [ ] **Step 1: Write `app/db.py`**

```python
from collections.abc import AsyncIterator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from app.config import get_settings

_engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
SessionLocal = async_sessionmaker(_engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session
```

- [ ] **Step 2: Write `app/models.py`** — SQLAlchemy 2.0 declarative models for every table in the spec's Data Model section: `User`, `Address`, `UserDistrict`, `Official`, `Message`, `MessageDraft`, `DeliveryAttempt`. Use `Mapped`/`mapped_column`, UUID primary keys (`uuid.uuid4` default), timezone-aware `DateTime`, and these enums as `str` columns with `CHECK`-style validation in the service layer (not DB enums, to keep migrations simple): district `level`, official `level`, draft `channel`, attempt `status`. Foreign keys: `Address.user_id`, `UserDistrict.address_id`, `Message.user_id`, `MessageDraft.message_id`, `MessageDraft.official_id`, `DeliveryAttempt.draft_id`. Include the `Base = DeclarativeBase` class.

```python
import uuid
from datetime import datetime
from sqlalchemy import ForeignKey, String, Float, Integer, DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(200))
    email_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
```

Define the remaining models following the same pattern; every datetime column is `DateTime(timezone=True)`. `Official` columns: `level`, `state`, `district_code` (nullable), `full_name`, `party`, `email` (nullable), `webform_url` (nullable), `phone` (nullable), `dataset_source`, `synced_at`, `active` (bool, default True). `DeliveryAttempt` columns: `draft_id`, `status`, `provider` (nullable), `provider_message_id` (nullable), `error` (nullable, `String(1000)`), `attempted_at`, `completed_at` (nullable).

- [ ] **Step 3: Initialize Alembic** — Run `alembic init alembic`, point `alembic/env.py` `target_metadata` at `app.models.Base.metadata` and read the URL from `get_settings().database_url`, then `alembic revision --autogenerate -m "initial"` to produce `0001_initial.py`. Verify the migration creates all 7 tables.

- [ ] **Step 4: Write `tests/conftest.py`** — an async pytest fixture `db_session` that creates an in-memory SQLite engine (`sqlite+aiosqlite://`), runs `Base.metadata.create_all`, and yields a session; a fixture `client` that builds the FastAPI app with `get_session` overridden to the test session.

- [ ] **Step 5: Write the failing test** `tests/test_models.py`

```python
import pytest
from app.models import User


@pytest.mark.asyncio
async def test_user_persists(db_session):
    user = User(email="a@b.com", password_hash="h", full_name="A B")
    db_session.add(user)
    await db_session.commit()
    assert user.id is not None
```

- [ ] **Step 6: Run test** — `pytest tests/test_models.py -v` — Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add app/db.py app/models.py alembic.ini alembic/ tests/
git commit -m "feat: database engine and ORM models"
```

---

## Task 3: Security helpers (password hashing, signed tokens, sessions)

**Files:**
- Create: `app/security.py`
- Test: `tests/test_security.py`

- [ ] **Step 1: Write the failing test** `tests/test_security.py`

```python
from app.security import hash_password, verify_password, make_token, read_token


def test_password_roundtrip():
    h = hash_password("hunter2")
    assert h != "hunter2"
    assert verify_password("hunter2", h) is True
    assert verify_password("wrong", h) is False


def test_token_roundtrip():
    token = make_token({"user_id": "abc"}, "secret")
    assert read_token(token, "secret") == {"user_id": "abc"}


def test_tampered_token_rejected():
    assert read_token("garbage", "secret") is None
```

- [ ] **Step 2: Run test** — `pytest tests/test_security.py -v` — Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Write `app/security.py`**

```python
import json
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from itsdangerous import URLSafeTimedSerializer, BadSignature

_ph = PasswordHasher()


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, password)
    except VerifyMismatchError:
        return False


def make_token(payload: dict, secret: str) -> str:
    return URLSafeTimedSerializer(secret).dumps(json.dumps(payload))


def read_token(token: str, secret: str, max_age: int = 86400) -> dict | None:
    try:
        raw = URLSafeTimedSerializer(secret).loads(token, max_age=max_age)
        return json.loads(raw)
    except (BadSignature, ValueError):
        return None
```

- [ ] **Step 4: Run test** — `pytest tests/test_security.py -v` — Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/security.py tests/test_security.py
git commit -m "feat: security helpers for hashing and signed tokens"
```

---

## Task 4: Adapter interfaces and fakes (geocoder, roster, claude, email, voicemail)

**Files:**
- Create: `app/adapters/geocoder.py`, `app/adapters/roster.py`, `app/adapters/claude.py`, `app/adapters/email.py`, `app/adapters/voicemail.py`, `tests/fakes/__init__.py`
- Test: `tests/test_adapter_contracts.py`

Each adapter module defines a `Protocol` interface, a real implementation, and a fake. Fakes live in the adapter module so the contract test can import both. The real implementations may be stubs that raise `NotImplementedError` for now — Tasks 6–11 fill them in — but the interface and fake must be complete here.

- [ ] **Step 1: Write `app/adapters/geocoder.py`**

```python
from typing import Protocol
from dataclasses import dataclass


@dataclass
class GeocodeResult:
    matched: bool
    lat: float | None
    lng: float | None
    districts: dict[str, str]  # level -> district_code
    candidates: list[str]      # alternative address strings if ambiguous


class Geocoder(Protocol):
    async def lookup(self, street: str, city: str, state: str, zip_code: str) -> GeocodeResult: ...


class FakeGeocoder:
    def __init__(self, result: GeocodeResult | None = None):
        self._result = result or GeocodeResult(
            matched=True, lat=40.0, lng=-74.0,
            districts={"federal_house": "NJ-07", "state_senate": "NJ-21", "state_house": "NJ-21"},
            candidates=[],
        )

    async def lookup(self, street, city, state, zip_code) -> GeocodeResult:
        return self._result
```

The real `CensusGeocoder` class is added in Task 6.

- [ ] **Step 2: Write the four other adapter modules** with the same shape. Interfaces and fakes:
  - `roster.py` — `RosterEntry` dataclass (level, state, district_code, full_name, party, email, webform_url, phone, dataset_source); `Roster` protocol with `async def fetch_all() -> list[RosterEntry]`; `FakeRoster` returning a fixed two-entry list.
  - `claude.py` — `Drafter` protocol with `async def draft(issue: str, official_name: str, official_role: str, constituent_name: str, constituent_address: str) -> str`; `FakeDrafter` returning `f"Dear {official_name}, ... — {constituent_name}"`.
  - `email.py` — `EmailResult` dataclass (accepted: bool, provider_message_id: str | None, error: str | None); `EmailSender` protocol with `async def send(to: str, reply_to: str, subject: str, body: str) -> EmailResult`; `FakeEmailSender` recording calls in `self.sent` and returning `EmailResult(True, "fake-msg-1", None)`.
  - `voicemail.py` — `CallResult` dataclass (connected: bool, provider_call_id: str | None, outcome: str, error: str | None); `VoicemailDeliverer` protocol with `async def deliver(to_number: str, audio_url: str, intro_text: str) -> CallResult`; `FakeVoicemailDeliverer` recording calls and returning `CallResult(True, "fake-call-1", "machine", None)`.

- [ ] **Step 3: Write the contract test** `tests/test_adapter_contracts.py`

```python
import pytest
from app.adapters.geocoder import FakeGeocoder
from app.adapters.email import FakeEmailSender
from app.adapters.voicemail import FakeVoicemailDeliverer
from app.adapters.claude import FakeDrafter
from app.adapters.roster import FakeRoster


@pytest.mark.asyncio
async def test_fake_geocoder_returns_result():
    r = await FakeGeocoder().lookup("1 Main", "Town", "NJ", "07001")
    assert r.matched is True and "federal_house" in r.districts


@pytest.mark.asyncio
async def test_fake_email_records_send():
    s = FakeEmailSender()
    res = await s.send("rep@gov", "me@x.com", "Subj", "Body")
    assert res.accepted is True
    assert len(s.sent) == 1


@pytest.mark.asyncio
async def test_fake_voicemail_records_call():
    d = FakeVoicemailDeliverer()
    res = await d.deliver("+15551234567", "https://x/audio.mp3", "intro")
    assert res.connected is True


@pytest.mark.asyncio
async def test_fake_drafter_includes_names():
    body = await FakeDrafter().draft("issue", "Sen. X", "US Senate", "Jane Doe", "NJ")
    assert "Sen. X" in body and "Jane Doe" in body


@pytest.mark.asyncio
async def test_fake_roster_returns_entries():
    assert len(await FakeRoster().fetch_all()) == 2
```

- [ ] **Step 4: Run test** — `pytest tests/test_adapter_contracts.py -v` — Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/adapters/ tests/
git commit -m "feat: adapter interfaces and fakes for all external services"
```

---

## Task 5: FastAPI app skeleton with health endpoint

**Files:**
- Create: `app/main.py`
- Test: `tests/test_health.py`

- [ ] **Step 1: Write the failing test** `tests/test_health.py`

```python
def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
```

- [ ] **Step 2: Run test** — Expected: FAIL.

- [ ] **Step 3: Write `app/main.py`**

```python
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from app.config import get_settings
from app.routers import accounts, onboarding, compose, dashboard

settings = get_settings()
app = FastAPI(title="repRouser")
app.add_middleware(SessionMiddleware, secret_key=settings.session_secret)
app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/health")
async def health():
    return {"status": "ok"}


app.include_router(accounts.router)
app.include_router(onboarding.router)
app.include_router(compose.router)
app.include_router(dashboard.router)
```

Note: routers are created in later tasks. To keep this task green, create empty `app/routers/__init__.py` and stub router files each containing `from fastapi import APIRouter` and `router = APIRouter()`. Later tasks fill them in.

- [ ] **Step 4: Run test** — Expected: PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat: FastAPI app skeleton with health endpoint"`

---

## Task 6: Census geocoder real implementation + districts service

**Files:**
- Modify: `app/adapters/geocoder.py`
- Create: `app/services/districts.py`
- Test: `tests/test_districts.py`

- [ ] **Step 1: Write the failing test** `tests/test_districts.py` — covers `CensusGeocoder._parse` against a saved fixture JSON of a real Census Geocoder "geographies" response, asserting it extracts lat/lng and the three district codes; and covers `resolve_districts()` writing `Address` + `UserDistrict` rows given a `FakeGeocoder`.

```python
import json, pytest
from app.adapters.geocoder import CensusGeocoder, FakeGeocoder
from app.services.districts import resolve_districts


def test_parse_census_response():
    raw = json.load(open("tests/fixtures/census_response.json"))
    result = CensusGeocoder()._parse(raw)
    assert result.matched is True
    assert result.districts["federal_house"]


@pytest.mark.asyncio
async def test_resolve_districts_writes_rows(db_session, user_factory):
    user = await user_factory()
    addr = await resolve_districts(db_session, user.id, "1 Main", "Town", "NJ", "07001", FakeGeocoder())
    assert addr.lat == 40.0
    rows = await addr.awaitable_attrs.districts if hasattr(addr, "districts") else None
```

- [ ] **Step 2: Run test** — Expected: FAIL.

- [ ] **Step 3: Implement `CensusGeocoder`** in `geocoder.py` — `lookup()` calls `https://geocoding.geo.census.gov/geocoder/geographies/address` with `benchmark=Public_AR_Current`, `vintage=Current_Current`, `layers=all`, `format=json` via `httpx.AsyncClient`. `_parse()` reads `result.addressMatches[0]`, pulls `coordinates`, and extracts district codes from the `geographies` block (`"119th Congressional Districts"`, `"State Legislative Districts - Upper"`, `"State Legislative Districts - Lower"`). On zero matches return `GeocodeResult(matched=False, ...)` with `candidates` from any tie list. Save a real response to `tests/fixtures/census_response.json`.

- [ ] **Step 4: Write `app/services/districts.py`**

```python
from sqlalchemy.ext.asyncio import AsyncSession
from app.adapters.geocoder import Geocoder, GeocodeResult
from app.models import Address, UserDistrict


async def resolve_districts(session: AsyncSession, user_id, street, city, state, zip_code,
                            geocoder: Geocoder) -> Address:
    result: GeocodeResult = await geocoder.lookup(street, city, state, zip_code)
    if not result.matched:
        raise AmbiguousAddressError(result.candidates)
    address = Address(user_id=user_id, street=street, city=city, state=state,
                       zip=zip_code, lat=result.lat, lng=result.lng)
    session.add(address)
    await session.flush()
    for level, code in result.districts.items():
        session.add(UserDistrict(address_id=address.id, level=level, district_code=code))
    await session.commit()
    return address


class AmbiguousAddressError(Exception):
    def __init__(self, candidates: list[str]):
        self.candidates = candidates
```

- [ ] **Step 5: Run test** — Expected: PASS. Add a `user_factory` fixture to `conftest.py`.

- [ ] **Step 6: Commit** — `git commit -m "feat: Census geocoder and district resolution service"`

---

## Task 7: Officials roster sync + lookup service

**Files:**
- Modify: `app/adapters/roster.py`
- Create: `app/services/officials.py`
- Test: `tests/test_officials.py`

- [ ] **Step 1: Write the failing test** `tests/test_officials.py` — `sync_roster()` with a `FakeRoster` upserts `Official` rows; running it twice does not duplicate; an official no longer in the feed is marked `active=False`. `officials_for_user()` joins `UserDistrict` rows to `Official` rows and returns senators (state match, null district), house rep (state + district match), governor, state legislators.

- [ ] **Step 2: Run test** — Expected: FAIL.

- [ ] **Step 3: Implement the real `Roster`** — `CongressLegislatorsRoster` downloads `legislators-current.yaml` from the `unitedstates/congress-legislators` GitHub raw URL and maps each to `RosterEntry` (level `us_senate`/`us_house`, state, district). `OpenStatesRoster` calls Open States API v3 `/people` with the API key for state legislators and governors. A `CombinedRoster` `fetch_all()` concatenates both. Keep network calls in `httpx.AsyncClient`.

- [ ] **Step 4: Write `app/services/officials.py`** — `sync_roster(session, roster)` fetches all entries, upserts by natural key `(level, state, district_code, full_name)`, sets `synced_at=now`, and marks any `Official` not seen this run `active=False`. `officials_for_user(session, user_id)` loads the user's active address, its `UserDistrict` rows, and returns matching active `Official` rows.

- [ ] **Step 5: Run test** — Expected: PASS.

- [ ] **Step 6: Commit** — `git commit -m "feat: officials roster sync and lookup service"`

---

## Task 8: Accounts router (signup, email confirm, login, logout)

**Files:**
- Modify: `app/routers/accounts.py`
- Create: `app/templates/signup.html`, `login.html`, `base.html`; `app/services/turnstile.py`
- Test: `tests/test_accounts.py`

- [ ] **Step 1: Write `app/services/turnstile.py`** — `async def verify_turnstile(token: str, secret: str) -> bool` posting to `https://challenges.cloudflare.com/turnstile/v0/siteverify`; when `secret == ""` (test/dev) return `True`.

- [ ] **Step 2: Write the failing test** `tests/test_accounts.py` — `POST /signup` with valid form creates an unconfirmed `User` and 302-redirects; duplicate email re-renders with an error; the confirmation link (token from `make_token`) sets `email_confirmed_at`; `POST /login` with correct creds sets a session and redirects; wrong creds re-render with an error; `POST /logout` clears the session.

- [ ] **Step 3: Run test** — Expected: FAIL.

- [ ] **Step 4: Implement `app/routers/accounts.py`** — routes `GET/POST /signup`, `GET /confirm/{token}`, `GET/POST /login`, `POST /logout`. Signup: verify Turnstile, hash password, create user, enqueue a `send_confirmation_email` job (Task 12 defines the job; for now call the email adapter directly via a module-level `get_email_sender()` indirection so tests inject the fake). Confirm: `read_token`, set `email_confirmed_at`. Login: verify password, store `user_id` in `request.session`. Use a `current_user` dependency that reads the session and 302s to `/login` when absent. Write `base.html` (HTMX script tag, nav) and the two form templates; forms include the Turnstile widget div keyed by `settings.turnstile_site_key`.

- [ ] **Step 5: Run test** — Expected: PASS.

- [ ] **Step 6: Commit** — `git commit -m "feat: accounts router with signup, confirm, and login"`

---

## Task 9: Onboarding router (address entry, district + officials display)

**Files:**
- Modify: `app/routers/onboarding.py`
- Create: `app/templates/address.html`, `officials.html`
- Test: `tests/test_onboarding.py`

- [ ] **Step 1: Write the failing test** `tests/test_onboarding.py` — `GET /address` requires login; `POST /address` with a fake geocoder writes the address and redirects to `/officials`; an ambiguous result re-renders `address.html` with `candidates` listed; `GET /officials` renders the user's officials grouped by level.

- [ ] **Step 2: Run test** — Expected: FAIL.

- [ ] **Step 3: Implement `app/routers/onboarding.py`** — `GET/POST /address` and `GET /officials`. `POST /address` calls `resolve_districts` with `get_geocoder()`; on `AmbiguousAddressError` re-render with candidates. `GET /officials` calls `officials_for_user`; if the user has no address redirect to `/address`. Officials with no matching row render as a disabled "unavailable" card. Templates group by `level` with a friendly label map.

- [ ] **Step 4: Run test** — Expected: PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat: onboarding router for address and officials display"`

---

## Task 10: Drafting service (Claude integration with prompt caching)

**Files:**
- Modify: `app/adapters/claude.py`
- Create: `app/services/drafting.py`
- Test: `tests/test_drafting.py`

- [ ] **Step 1: Write the failing test** `tests/test_drafting.py` — `build_prompt()` returns a system block list whose first block has `cache_control={"type": "ephemeral"}` and a user message containing the issue text, official name, and constituent name; `generate_drafts()` calls the `Drafter` once per official and returns a dict keyed by official id.

- [ ] **Step 2: Run test** — Expected: FAIL.

- [ ] **Step 3: Implement the real `AnthropicDrafter`** in `claude.py` — uses the `anthropic.AsyncAnthropic` client, model `claude-opus-4-7`. The system prompt (static drafting instructions: tone, structure, "you are helping a constituent write a respectful but firm message", length limits) is one content block with `cache_control={"type": "ephemeral"}`. The per-call user message carries the variable context. `draft()` returns the response text.

- [ ] **Step 4: Write `app/services/drafting.py`** — `build_prompt(...)` (pure, unit-testable, returns the system blocks + user message) and `async def generate_drafts(session, message, officials, drafter)` which calls `drafter.draft()` per official, catches per-official exceptions, and records failures so one bad draft does not block others. Returns `{official_id: text_or_None}`.

- [ ] **Step 5: Run test** — Expected: PASS.

- [ ] **Step 6: Commit** — `git commit -m "feat: Claude drafting service with prompt caching"`

---

## Task 11: Email + voicemail real adapters; object storage

**Files:**
- Modify: `app/adapters/email.py`, `app/adapters/voicemail.py`
- Create: `app/services/storage.py`
- Test: `tests/test_email_adapter.py`, `tests/test_voicemail_adapter.py`, `tests/test_storage.py`

- [ ] **Step 1: Write failing tests** — `test_email_adapter.py`: `PostmarkEmailSender._build_payload()` produces the correct JSON (`From`, `To`, `ReplyTo`, `Subject`, `TextBody`) and `_parse_response()` maps a 200 to `accepted=True` and a 422 to `accepted=False` with the error message. `test_voicemail_adapter.py`: `TwilioVoicemailDeliverer._build_twiml()` returns TwiML containing `<Play>` of the audio URL and `<Say>` of the intro, and `_parse_status("completed")` → outcome string. `test_storage.py`: `audio_key(draft_id)` returns a stable `audio/{draft_id}.webm` key.

- [ ] **Step 2: Run tests** — Expected: FAIL.

- [ ] **Step 3: Implement** — `PostmarkEmailSender.send()` POSTs to `https://api.postmarkapp.com/email` with the `X-Postmark-Server-Token` header; parse `ErrorCode`/`Message`. `TwilioVoicemailDeliverer.deliver()` creates a call via the Twilio REST API with `MachineDetection=DetectMessageEnd` and a TwiML `<Response>` that, on a human, plays `<Say>` then `<Play>`, and on a machine plays `<Play>` after the beep; `_parse_status` maps Twilio call status + `AnsweredBy` to a `CallResult.outcome` (`machine`, `human`, `no-answer`, `busy`, `failed`). `storage.py`: `upload_audio(draft_id, data: bytes) -> str` uses `boto3` configured for the Spaces endpoint, returns the public URL; `audio_key()` is the pure key helper.

- [ ] **Step 4: Run tests** — Expected: PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat: Postmark, Twilio, and object-storage adapters"`

---

## Task 12: ARQ worker and delivery jobs

**Files:**
- Create: `app/worker.py`
- Test: `tests/test_worker_jobs.py`

- [ ] **Step 1: Write the failing test** `tests/test_worker_jobs.py` — calling `deliver_email_job(ctx, draft_id)` with a `FakeEmailSender` writes a `DeliveryAttempt` with `status="delivered"`; a sender returning `accepted=False` records `status="failed"` with the error; a webform-only official (`email is None`) records `status="assisted_pending"`; `deliver_voicemail_job` records a `DeliveryAttempt` from the `CallResult`; running `deliver_email_job` twice for the same draft does not create a second `delivered` attempt (idempotency: skip if a `delivered` attempt already exists).

- [ ] **Step 2: Run test** — Expected: FAIL.

- [ ] **Step 3: Write `app/worker.py`** — ARQ `WorkerSettings` with `redis_settings` from `settings.redis_url`. Job functions: `deliver_email_job(ctx, draft_id)`, `deliver_voicemail_job(ctx, draft_id)`, `send_confirmation_email_job(ctx, user_id)`, `sync_officials_job(ctx)`. Each opens its own DB session. `deliver_email_job`: load draft + official; if a `delivered` attempt exists, return; if `official.email` is None, write `assisted_pending`; else call the email sender, write `delivered` or `failed`. Use ARQ's built-in retry: raise on transient failure so ARQ retries (configure `max_tries=3` on the email/voicemail jobs); record `failed` only after retries are exhausted (catch in a final-attempt guard via `ctx["job_try"]`). Register `sync_officials_job` on a `cron` schedule (nightly, `hour=3`).

- [ ] **Step 4: Run test** — Expected: PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat: ARQ worker with delivery and sync jobs"`

---

## Task 13: Messages orchestration service

**Files:**
- Create: `app/services/messages.py`
- Test: `tests/test_messages.py`

- [ ] **Step 1: Write the failing test** `tests/test_messages.py` — `create_message()` persists a `Message`, one `MessageDraft` per chosen official+channel, and enqueues one delivery job per draft (assert against a fake ARQ pool that records `enqueue_job` calls); a user over `daily_send_cap` raises `SendCapExceeded`; `delivery_status(message_id)` returns per-draft latest-attempt status.

- [ ] **Step 2: Run test** — Expected: FAIL.

- [ ] **Step 3: Write `app/services/messages.py`** — `async def create_message(session, pool, user_id, subject, body_input, drafts: list[DraftSpec])` where `DraftSpec` is a dataclass `(official_id, channel, final_body, audio_key | None)`. It checks the daily cap (count `Message` rows for the user in the last 24h), persists `Message` + `MessageDraft` rows, and enqueues `deliver_email_job`/`deliver_voicemail_job` per draft. `delivery_status(session, message_id)` returns `{draft_id: latest DeliveryAttempt.status}` via a per-draft most-recent-attempt query. Define `SendCapExceeded(Exception)`.

- [ ] **Step 4: Run test** — Expected: PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat: messages orchestration service"`

---

## Task 14: Compose router (issue entry, draft review, voice recording, send)

**Files:**
- Modify: `app/routers/compose.py`
- Create: `app/templates/compose.html`, `drafts.html`; `app/static/js/recorder.js`
- Test: `tests/test_compose.py`

- [ ] **Step 1: Write the failing test** `tests/test_compose.py` — `GET /compose` requires login and a confirmed account (unconfirmed → redirect with notice); `POST /compose` with selected official ids + issue text calls `generate_drafts` (fake drafter) and renders `drafts.html` with editable bodies; `POST /audio/{draft_official_id}` accepts an uploaded audio file and stores it (fake storage), returning the key; `POST /send` builds `DraftSpec`s from the edited form, calls `create_message`, and redirects to the dashboard; sending while over the cap re-renders with the cap error.

- [ ] **Step 2: Run test** — Expected: FAIL.

- [ ] **Step 3: Write `app/static/js/recorder.js`** — vanilla `MediaRecorder`: a record/stop button per voicemail-capable official, captures a `webm` blob, shows a playback `<audio>` element, and on confirm POSTs the blob to `/audio/{official_id}` (HTMX or `fetch`), storing the returned key in a hidden form input.

- [ ] **Step 4: Implement `app/routers/compose.py`** — `GET/POST /compose`, `POST /audio/{official_id}`, `POST /send`. `POST /compose` generates drafts and renders `drafts.html` (one editable `<textarea>` per official; voicemail-capable officials also show the recorder widget and the AI talking points as a read-aloud script). `POST /send` reads edited bodies + audio keys, constructs `DraftSpec`s, calls `create_message`, catches `SendCapExceeded`. Channel per draft: `voicemail` if an audio key is present for that official, else `email`.

- [ ] **Step 5: Run test** — Expected: PASS.

- [ ] **Step 6: Commit** — `git commit -m "feat: compose router with drafting, recording, and send"`

---

## Task 15: Dashboard router (message history and honest delivery status)

**Files:**
- Modify: `app/routers/dashboard.py`
- Create: `app/templates/dashboard.html`, `message_detail.html`
- Test: `tests/test_dashboard.py`

- [ ] **Step 1: Write the failing test** `tests/test_dashboard.py` — `GET /` (dashboard) lists the user's messages newest-first; `GET /messages/{id}` shows each draft with its latest delivery status, renders an "assisted submit" card with the draft body and `webform_url` for `assisted_pending` drafts, and shows failed attempts with their error text; the detail view is 404 for another user's message.

- [ ] **Step 2: Run test** — Expected: FAIL.

- [ ] **Step 3: Implement `app/routers/dashboard.py`** — `GET /` and `GET /messages/{id}`. Use `delivery_status` from the messages service. `message_detail.html` renders per official: status badge, and for `assisted_pending` a copy-ready draft + "Open webform" link; for `failed` the error and a note that it will not retry further; for `queued`/`sending` a "delivering" indicator (HTMX poll every 10s on this fragment). Ownership check: 404 if `message.user_id != current_user.id`.

- [ ] **Step 4: Run test** — Expected: PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat: dashboard with message history and delivery status"`

---

## Task 16: Postmark delivery webhook, deployment config, and docs

**Files:**
- Create: `app/routers/webhooks.py`, `Procfile` or `app.yaml` (DO App Platform spec), `README.md`
- Modify: `app/main.py` (register webhook router), `CHANGELOG.md`
- Test: `tests/test_webhooks.py`

- [ ] **Step 1: Write the failing test** `tests/test_webhooks.py` — `POST /webhooks/postmark` with a `Delivery` payload updates the matching `DeliveryAttempt` (looked up by `provider_message_id`) to `delivered` with `completed_at` set; a `Bounce` payload sets `failed` with the bounce description; an unknown `provider_message_id` returns 200 and changes nothing (webhooks must not error).

- [ ] **Step 2: Run test** — Expected: FAIL.

- [ ] **Step 3: Implement `app/routers/webhooks.py`** — `POST /webhooks/postmark` parses `RecordType`, finds the `DeliveryAttempt` by `MessageID`, updates status. Register the router in `app/main.py`.

- [ ] **Step 4: Run test** — Expected: PASS.

- [ ] **Step 5: Write deployment + docs** — DO App Platform `app.yaml` with two components (web: `uvicorn app.main:app`; worker: `arq app.worker.WorkerSettings`), managed Postgres + Redis, and every env var from `Settings`. `README.md`: local setup (`docker-compose up`, `alembic upgrade head`, run web + worker), env var reference, and how to run tests. Update `CHANGELOG.md` `[Unreleased]` with the Phase 1 feature set.

- [ ] **Step 6: Run the full suite** — `pytest -v` — Expected: all PASS.

- [ ] **Step 7: Commit** — `git commit -m "feat: Postmark webhook, deployment config, and docs"`

---

## Self-Review Notes

- **Spec coverage:** accounts (T8), districts (T6), officials sync+lookup (T7), drafting with caching (T10), email+voicemail+storage adapters (T4/T11), messages fan-out orchestration (T13), three flows — onboarding (T9), compose/send (T14), dashboard status (T15) — error handling (ambiguous address T6/T9, draft failure T10, delivery retry+failed+assisted_pending T12, webhook updates T16), Turnstile + daily cap (T8/T13), testing strategy (unit tests throughout, contract test T4, integration via routers, worker/idempotency T12). All spec sections map to a task.
- **Out of scope** items (local officials, AI voice, Phases 2–3, mass-send, ID verification) are correctly absent.
- **Type consistency:** dataclasses `GeocodeResult`, `RosterEntry`, `EmailResult`, `CallResult`, `DraftSpec` and exceptions `AmbiguousAddressError`, `SendCapExceeded` are each defined once and referenced consistently; job names `deliver_email_job`/`deliver_voicemail_job`/`send_confirmation_email_job`/`sync_officials_job` match between T12 and their callers.
