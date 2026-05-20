# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Project scaffold: `pyproject.toml`, `app/config.py`, `docker-compose.yml`, `.env.example`
- Pydantic-settings based configuration with environment variable support
- Docker Compose services for PostgreSQL 16 and Redis 7
- SQLAlchemy async ORM models: `User`, `Address`, `UserDistrict`, `Official`, `Message`, `MessageDraft`, `DeliveryAttempt`
- Alembic migrations with initial schema
- Password hashing and signed-token security helpers
- Adapter interfaces and in-memory fakes for all external providers (Census, OpenStates, Claude, Postmark, Twilio)
- Census Bureau geocoder and congressional district lookup service
- OpenStates-backed state officials roster sync and lookup
- FastAPI app skeleton with session middleware and static file serving
- Accounts router: sign-up (with email confirmation token), confirm, login, logout
- Onboarding router: address entry with geocoding + district resolution, officials roster page
- AI-assisted message drafting service powered by Claude
- Email delivery adapter (Postmark) and voicemail delivery adapter (Twilio), with DigitalOcean Spaces audio storage
- ARQ background worker with `deliver_email_job` and `deliver_voicemail_job`, including transient-error retry logic
- Messages orchestration service with per-user daily send cap enforcement
- Compose router: officials selection, draft generation, audio recording upload, and send
- Dashboard router: message history list, per-message detail view, and HTMX status-polling fragment
- Postmark delivery/bounce webhook (`POST /webhooks/postmark`) that updates `DeliveryAttempt` status in real time
- DigitalOcean App Platform deployment spec (`app.yaml`) with managed Postgres, Redis, web, and worker components
- `README.md` with setup, environment variable reference, architecture overview, and deployment notes
