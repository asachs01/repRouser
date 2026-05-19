# repRouser — Phase 1 Design (Core Outreach Engine)

**Date:** 2026-05-19
**Status:** Approved design — ready for implementation planning
**Scope:** Phase 1 of 3

## Purpose

repRouser is a public web app that helps people contact their state and federal
elected officials by email and by voicemail. A user describes an issue in plain
language; the app drafts a personalized message and either emails it to the
official or delivers a voicemail recorded in the user's own voice. The product's
core promise is **honest, reliable delivery** — the user always sees the true
state of every message.

## Phasing

The full product vision has three layers. Each phase is independently shippable
and gets its own spec → plan → build cycle.

- **Phase 1 (this spec) — Core Outreach Engine.** Accounts, address → district
  lookup, bring-your-own-issue, AI drafting, email send, in-browser voice
  recording + voicemail delivery.
- **Phase 2 — Rep Activity Feed.** Pulls each user's officials' recent votes and
  sponsored bills (congress.gov + Open States) for users to react to.
- **Phase 3 — Curated Campaigns.** Editorial/trending issues with shared talking
  points.

Phases 2 and 3 are out of scope here, noted only so the Phase 1 architecture
leaves clean seams for them (the synced `officials` table is the main one).

## Key Product Decisions

- **Audience:** public web app — multi-user with accounts.
- **Voice:** user records their *own* voice in-browser; the app delivers it as a
  voicemail. No AI-generated voice (avoids FCC AI-disclosure exposure and the
  credibility hit of synthetic calls to offices).
- **Email:** AI drafts a personalized message; the user edits it; the app sends
  it from repRouser's mail provider with the user's email as `Reply-To`.
- **Government levels:** federal (Senate + House), governor/state executive,
  state legislature (state senate + state house). Local government is out of
  scope (no unified data source).
- **Identity:** self-attested home address + email confirmation. No ID check.
  This is the civic-tech standard.
- **Issue source (Phase 1):** user brings their own issue. Discovery features
  are Phases 2–3.
- **Anti-abuse:** Cloudflare Turnstile CAPTCHA on signup and on send, plus
  per-user daily send caps; unconfirmed accounts cannot send.

## Tech Stack

- **Language/framework:** Python + FastAPI.
- **Frontend:** server-rendered Jinja templates + HTMX; minimal vanilla JS,
  used only for in-browser audio recording (`MediaRecorder`).
- **Datastore:** PostgreSQL.
- **Queue / sessions:** Redis.
- **Background jobs:** ARQ (async, Redis-backed).
- **Object storage:** S3-compatible (DigitalOcean Spaces) for voicemail audio.
- **Hosting:** DigitalOcean App Platform with managed Postgres and Redis.
- **Config/secrets:** environment variables (`.env` locally, platform secrets
  in production). No secrets committed.

## Architecture (Approach B — Monolith + Job Queue)

One repository, one deploy, two processes plus managed datastores.

### Processes

- **Web app** — FastAPI + Jinja/HTMX. Serves accounts, address lookup, drafting
  UI, recording UI, and accepts "send" requests. Enqueues delivery work; never
  performs slow provider calls inline.
- **Worker** — ARQ process consuming jobs from Redis. Performs the slow/flaky
  work: email delivery, voicemail call placement, delivery-status handling, and
  the nightly officials-roster sync.
- **Postgres** — relational data.
- **Redis** — ARQ job queue and session store.

### Internal Modules (the seams)

- `accounts` — signup, email confirmation, login, sessions.
- `districts` — address → geocode → congressional + state legislative districts.
- `officials` — resolve districts → the specific people and their contact
  methods, backed by a synced local table.
- `drafting` — AI message generation (Claude) from user issue + official +
  constituent context.
- `delivery` — adapters: `email_adapter`, `voicemail_adapter`. Each exposes
  `send()` and `check_status()`. Thin and mockable.
- `messages` — orchestration: persists a message, enqueues delivery jobs, tracks
  per-official status.

### External Services (each behind one adapter)

- **Census Geocoder** (free, official) — address → districts. No paid fallback
  in Phase 1; on outage, lookups queue or error gracefully.
- **Officials dataset** — `unitedstates/congress-legislators` YAML (federal) and
  Open States API v3 (state). Synced nightly into the `officials` table, not
  queried live.
- **Claude API** — drafting. Model `claude-opus-4-7`. Prompt caching on the
  static drafting system prompt; one call per official.
- **Email provider** — Postmark. Transactional send with delivery/bounce
  webhooks.
- **Twilio Programmable Voice** — places the voicemail-delivery call and plays
  the user's recorded audio via TwiML `<Play>`, with answering-machine
  detection.
- **Cloudflare Turnstile** — CAPTCHA on signup and send.

### Honest Limitation: Email vs. Webforms

Not every federal office accepts direct email; many require webforms, sometimes
with CAPTCHAs. The `email_adapter` sends to offices that have a real email
address. For webform-only offices, Phase 1 uses **assisted submit**: the
delivery attempt is marked `assisted_pending`, and the user's dashboard shows a
card with the polished draft pre-formatted to copy and a deep link to the
official's webform. Messages are never silently dropped.

## Data Model

- **`users`** — id, email, password_hash, email_confirmed_at, full_name,
  created_at.
- **`addresses`** — id, user_id, street, city, state, zip, lat, lng,
  geocoded_at. History retained for audit; the newest row is the active address.
- **`user_districts`** — id, address_id, level (`federal_house` / `state_senate`
  / `state_house`), district_code. Derived from geocoding; recomputed when the
  address changes.
- **`officials`** — id, level (`us_senate` / `us_house` / `governor` /
  `state_senate` / `state_house`), state, district_code (null for senators and
  governor), full_name, party, email, webform_url, phone, dataset_source,
  synced_at, active. Synced, not user-owned.
- **`messages`** — id, user_id, subject (issue title), body_user_input (the
  user's plain-language input), created_at. One row per "speak up" action.
- **`message_drafts`** — id, message_id, official_id, channel (`email` /
  `voicemail`), generated_body, final_body (after user edits), audio_file_path
  (voicemail only). One draft per official chosen.
- **`delivery_attempts`** — id, draft_id, status (`queued` / `sending` /
  `delivered` / `failed` / `assisted_pending`), provider, provider_message_id,
  error, attempted_at, completed_at. Multiple rows per draft (one per retry).

The `messages` → `message_drafts` → `delivery_attempts` fan-out (1 → N → N) is
deliberate: one grievance, several officials, each over a chosen channel, each
retried independently. Attempts are their own table — not a status column —
so the user sees a truthful per-official delivery history.

Voicemail audio lives in object storage; `audio_file_path` holds the key/URL.

## Key Flows

### Flow A — Onboarding & District Resolution

1. User signs up (Turnstile on the form) → receives email confirmation link →
   confirmed.
2. User enters home address → `districts` calls Census Geocoder → lat/lng +
   district codes → rows written to `addresses` and `user_districts`.
3. `officials` joins `user_districts` against the synced `officials` table →
   user sees their 2 senators, 1 US House rep, governor, 1 state senator, 1
   state house rep.
4. If geocoding fails or is ambiguous → user gets an inline "confirm your
   address" correction step, never a dead end.

### Flow B — Compose & Send Email

1. User selects one or more officials and clicks "Speak up."
2. User types their issue in plain language (grievance + their ask).
3. `drafting` calls Claude once per official → a personalized draft addressed to
   that official with the constituent's name and address woven in. Drafts are
   shown in editable textareas.
4. User edits, completes Turnstile, and sends. `messages` persists the message
   and drafts and enqueues one delivery job per draft.
5. Worker, per draft: if the official has an email → `email_adapter.send()` with
   the user's name in the body and `Reply-To` set to the user's email. If the
   official is webform-only → attempt marked `assisted_pending` and surfaced on
   the dashboard as an assisted-submit card.
6. Postmark delivery webhooks update `delivery_attempts`. Transient failures
   retry 3× with exponential backoff, then `failed`.

### Flow C — Record & Deliver Voicemail

1. After drafting, for officials with a phone number, the user can record. The
   browser's `MediaRecorder` captures 30–90s of audio; AI-generated talking
   points are shown on screen as a script to read.
2. The audio blob uploads to object storage; `audio_file_path` is set on the
   draft.
3. On send, the worker calls `voicemail_adapter` → Twilio places a call to the
   office. With answering-machine detection: if a machine/voicemail is detected,
   the recording plays after the beep; if a human answers, a short spoken intro
   ("A voicemail message from your constituent [name]") plays, followed by the
   recording.
4. Call status and outcome flow back into `delivery_attempts`.

**Limitation:** hitting a voicemail box cannot be guaranteed — offices answer
live, have full mailboxes, or use phone trees. "Delivered" means the call
connected and the audio played (to a machine or a human); the actual call
outcome is shown honestly rather than overclaimed.

## Error Handling

Guiding rule: **never silently drop a message, never overclaim delivery.** Every
queued job, `assisted_pending` webform, and failed attempt stays visible to the
user.

- **Address / districts:** geocoder no-match or ambiguity → inline correction
  step. Address resolves but a district has no matching `officials` row → that
  official shows as "unavailable," others still work; logged for the next sync.
- **Drafting:** Claude failure/timeout → that draft marked `draft_failed`; the
  user retries just that one. Sending other drafts is never blocked.
- **Email delivery:** transient failures (provider 5xx, timeout) retry 3× with
  exponential backoff; hard bounce or invalid address → `failed` immediately
  with reason. Webform-only offices → `assisted_pending`.
- **Voicemail delivery:** no-answer / busy / dead line → retry up to 2×;
  connected but answering-machine detection inconclusive → counted as connected,
  outcome shown honestly; Twilio API error → retry, then `failed`.
- **External outages:** Census / Open States / Postmark / Twilio down → jobs
  stay queued and retry; the user sees "queued, will deliver." Officials-sync
  failure → keep serving the previous roster, alert.
- **Abuse / safety:** Turnstile on signup and send; per-user daily send caps;
  unconfirmed accounts cannot send. Raw user input never reaches an official
  unfiltered — it always passes through drafting, and the user reviews final
  text before send.

## Testing Strategy

- **Unit tests** — per module: `districts` geocoder-response parsing (fixture
  JSON, no network); `officials` roster-sync upsert/deactivate against a test
  DB; `drafting` prompt construction (the assembled prompt, not the AI output);
  `delivery` adapter request building and response parsing.
- **Adapter contract tests** — each external service has a real and a fake
  implementation behind one interface. Tests run against the fake; a contract
  suite asserts both implementations honor the same interface so the fakes
  cannot silently drift.
- **Integration tests** — the three flows end to end with fakes wired in,
  including a forced email-failure case, a webform `assisted_pending` case, and
  a voicemail flow using a fixture audio file.
- **Worker/job tests** — retry-with-backoff behavior, idempotency (a job running
  twice does not double-send), and recoverable state after a mid-job crash.
- **Out of scope for Phase 1 tests** — live calls to real providers or real
  officials, and browser E2E automation. The recording UI gets a manual browser
  smoke test before launch (`MediaRecorder` behavior varies by browser).

## Out of Scope (Phase 1)

- Local government officials.
- AI-generated voice calls.
- Rep activity feed (Phase 2) and curated campaigns (Phase 3).
- Fully automated mass-send without per-message review.
- Identity verification beyond self-attested address + email confirmation.
