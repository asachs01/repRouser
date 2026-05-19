# repRouser

repRouser is a civic-outreach web app that lets citizens look up their state and federal elected officials by home address, draft an AI-assisted message, and deliver it by email or self-recorded voicemail — all in one workflow.

---

## Local Setup

### 1. Create a virtual environment and install dependencies

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 2. Start backing services

```bash
docker compose up -d          # starts PostgreSQL 16 and Redis 7
```

### 3. Apply database migrations

```bash
alembic upgrade head
```

### 4. Configure environment variables

Copy `.env.example` to `.env` and fill in the required values (see the table below). For local development without real provider credentials, set `USE_FAKE_ADAPTERS=true`.

### 5. Run the web app

```bash
uvicorn app.main:app --reload
```

### 6. Run the background worker

In a separate terminal:

```bash
arq app.worker.WorkerSettings
```

---

## Running Tests

```bash
pytest
```

The test suite uses an in-memory SQLite database and fake adapters — no real credentials or running services are needed.

---

## Environment Variables

| Variable | Description |
|---|---|
| `DATABASE_URL` | SQLAlchemy async URL (e.g. `postgresql+asyncpg://user:pass@localhost/reprouser`) |
| `REDIS_URL` | Redis connection URL (default: `redis://localhost:6379/0`) |
| `SESSION_SECRET` | Secret key for Starlette session middleware — use a long random string in production |
| `BASE_URL` | Public base URL of the app (default: `http://localhost:8000`) |
| `ANTHROPIC_API_KEY` | Anthropic API key for Claude-powered draft generation |
| `POSTMARK_TOKEN` | Postmark server token for transactional email delivery |
| `POSTMARK_FROM_EMAIL` | From address for outbound emails (default: `no-reply@reprouser.org`) |
| `TWILIO_ACCOUNT_SID` | Twilio account SID for voicemail delivery |
| `TWILIO_AUTH_TOKEN` | Twilio auth token |
| `TWILIO_FROM_NUMBER` | Twilio caller ID number (E.164 format) |
| `TURNSTILE_SECRET` | Cloudflare Turnstile secret key for bot protection |
| `TURNSTILE_SITE_KEY` | Cloudflare Turnstile site key (rendered in the browser) |
| `OPENSTATES_API_KEY` | OpenStates API key for state-level officials data |
| `SPACES_KEY` | DigitalOcean Spaces access key for audio file storage |
| `SPACES_SECRET` | DigitalOcean Spaces secret key |
| `SPACES_BUCKET` | Spaces bucket name (default: `reprouser-audio`) |
| `SPACES_REGION` | Spaces region (default: `nyc3`) |
| `SPACES_ENDPOINT` | Spaces endpoint URL (default: `https://nyc3.digitaloceanspaces.com`) |
| `DAILY_SEND_CAP` | Maximum messages a user may send per 24-hour window (default: `20`) |
| `USE_FAKE_ADAPTERS` | Set to `true` to use in-memory stubs instead of real providers (default: `false`) |

---

## Architecture

repRouser is a FastAPI + HTMX monolith backed by PostgreSQL (via SQLAlchemy async) and Redis. The web process handles HTTP requests and renders server-side HTML with Jinja2; slow delivery work (sending emails, placing voicemail calls) runs in an ARQ background worker that consumes jobs from Redis. Provider integrations are isolated behind adapter interfaces: the Census Bureau geocoder and OpenStates API supply district/officials data; Claude generates personalised message drafts; Postmark delivers emails and fires delivery/bounce webhooks back to `/webhooks/postmark`; Twilio places the voicemail calls. A `USE_FAKE_ADAPTERS` flag swaps all external adapters for deterministic in-memory fakes so the full application can run and be tested without any real credentials.

---

## Deployment

The app deploys to DigitalOcean App Platform using the spec in `app.yaml`. Before deploying:

1. Update the `github.repo` values in `app.yaml` with your repository path.
2. Fill in all secret env vars in the DO App Platform dashboard (or via `doctl apps create --spec app.yaml`).
3. After first deploy, run `alembic upgrade head` from a one-off container or the DO console to apply migrations.

> **Note on `app.yaml`:** The spec uses the Python buildpack with `pip install -e .` and DO's managed Postgres/Redis `${component.DATABASE_URL}` variable interpolation syntax. The `size: db-s-dev-database` slug targets the dev/hobby tier; change to a production-grade size before going live.
