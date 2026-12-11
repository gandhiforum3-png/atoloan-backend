# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository Layout

This repo has a nested structure. The active application lives in `atoloan-backend/` (the inner directory):

```
atoloan-backend/          ← outer directory (root)
├── atoloan-backend/      ← ACTIVE application directory
│   ├── .env              ← environment variables (not committed)
│   ├── app/
│   │   ├── main.py       ← FastAPI app, all route definitions
│   │   ├── db.py         ← async SQLAlchemy engine setup
│   │   ├── models/       ← Pydantic models
│   │   ├── services/     ← business logic
│   │   └── integrations/ ← third-party API clients
│   ├── tests/            ← pytest test suite
│   └── requirements.txt
```

**Always work from `atoloan-backend/atoloan-backend/` as the working context** when running the server or tests.

## Commands

```bash
# Activate virtual environment (from repo root)
source .venv/bin/activate

# Install dependencies
pip install -r atoloan-backend/requirements.txt

# Run the dev server (must cd into inner directory first)
cd atoloan-backend
uvicorn app.main:app --reload

# Run tests
cd atoloan-backend
pytest tests/

# Run a single test file
cd atoloan-backend
pytest tests/test_rate_sheets.py -v
```

## Architecture

### Request Flow

1. **PDF Upload** (`POST /ratesheetuploader`): forwarded unchanged to the **atoloans-rate-sheets** service (`POST /rate-sheets/parse`, PDF → Claude → `CreditUnionRateSheet` JSON) via `app/integrations/rate_sheet_service.py`
2. **Rate Sheet Save** (`POST /update`): forwarded to atoloans-rate-sheets `POST /rate-sheets/ingest` → PostgreSQL (`bank_info`, `rate_policy_items`, `loan_program_items`)
3. **Credit Check + Bank Matching** (`POST /findback`): owned by the separate **atoloans-bank-finder** service (700Credit pull → bank matching → saves `users` / `loan_applications` → summary email). Not served here any more; this backend still issues the customer session cookie it checks and owns the tables it writes.

### Service Layer (`app/services/`)

| File | Purpose |
|------|---------|
| `credit_unions.py` | SELECT and cascading DELETE for credit unions, rate policies, loan programs (upserts live in atoloans-rate-sheets) |

### Database Schema

- `bank_info` — credit union profile, contact, geographic eligibility (`out_region_list` is a PostgreSQL array of counties/states), loan policy flags
- `rate_policy_items` — discounts, rate adjustments, fees (linked to `bank_id`)
- `loan_program_items` — hierarchical: programs → tiers → terms; `item_type` discriminator (`'program'`, `'tier'`, `'term'`); `rate` stored as string (e.g. `"5.25%"`)
- `zipcode` — zipcode lookup (`/validate-zipcode` here; county lookup in atoloans-bank-finder)
- `user_table` — user management

### Key Design Patterns

- All DB access uses **async SQLAlchemy** (`AsyncEngine`, `AsyncConnection`). Connections are obtained in route handlers via `engine.begin()` and passed down to service functions — services never create their own connections.
- Rate sheet parsing and ingestion are owned by the separate **atoloans-rate-sheets** repo (its own FastAPI service, port 8002 locally). This repo keeps only the `/ratesheetuploader` and `/update` pass-throughs and still owns the table schema (`scripts/run_migrations.py`).

### Configuration (`.env` in `atoloan-backend/`)

```
PGHOST / PGPORT / PGUSER / PGPASSWORD / PGDATABASE
DATABASE_URL          # overrides individual PG vars if set
RATE_SHEET_SERVICE_URL  # atoloans-rate-sheets base URL (default http://localhost:8002); TOKEN_TO_RATE_SHEETS is sent to it
TOKEN_FROM_DEALER_HUB # dealer-hub-backend's own X-Service-Token, required on /credit-unions, /update,
                      # /ratesheetuploader, /users, /customers, loan applications. Each call logs its caller.
TOKEN_TO_RATE_SHEETS  # this backend's own token for atoloans-rate-sheets
SERVICE_TOKEN         # old shared token: sent where a pair's token is unset, accepted (with a warning)
                      # until ACCEPT_SHARED_SERVICE_TOKEN=false. None set = those routes 401.
ENABLE_DOCS           # true locally to expose /docs; off by default
APP_ENV               # dev/uat/prod from the ConfigMap; empty locally. When set, /auth/request-code
                      # refuses (503) unless TURNSTILE_SECRET_KEY is configured.
TURNSTILE_SECRET_KEY  # Cloudflare Turnstile secret (atoloan/turnstile in Secrets Manager)
APP_PGUSER / APP_PGPASSWORD  # migrations only: least-privilege role created for the API to log in as
AUTH_MODE             # cookie (default) | both | token: customer routes accept the gateway's access
                      # token (X-Auth-Request-Access-Token / Authorization: Bearer), checked with
                      # atoloans-auth-client (private git dependency, tag client-v0.2.0)
AUTH_ISSUER / AUTH_AUDIENCE  # Hydra issuer (required unless cookie mode) / atoloans-api
```

Public routes: `/validate-zipcode`, `/hello`, `/db-check`, and customer sign-in
`/auth/request-code` (Turnstile), `/auth/verify-code`, `/auth/logout`.
Customer-session routes (cookie `atoloan_customer_session`): `/me`,
`/me/applications/{id}/documents`. The same cookie is accepted by atoloans-bank-finder's `/findback`.
An account's credit checks are locked to the person its first signed-in pull was for
(`locked_name` on `/me`, from `loan_applications`): the bank finder refuses any other name,
and `PATCH /me` refuses a name change (409) — support corrects names via the admin API.

CORS is configured for `http://localhost:5173` and `http://localhost:5174` (Vite dev servers),
with credentials. Cross-origin writes from any other Origin get 403 (CSRF guard in `app/main.py`).
