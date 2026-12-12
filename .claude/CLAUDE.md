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
3. **Credit Check + Bank Matching** (`POST /findback`): owned by the separate **atoloans-bank-finder** service (700Credit pull → bank matching → saves `users` / `loan_applications` → summary email). Not served here any more; this backend still owns the tables it writes.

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
RATE_SHEET_SERVICE_URL  # atoloans-rate-sheets base URL (default http://localhost:8002)
AUTH_CLIENT_ID / AUTH_CLIENT_SECRET  # this backend as a Hydra client (atoloan-api): its service token
                      # for atoloans-rate-sheets (client credentials). Unset secret = rate sheet calls 502.
AUTH_TOKEN_URL / AUTH_JWKS_URL  # only where the issuer URL isn't reachable (local docker)
ENABLE_DOCS           # true locally to expose /docs; off by default
APP_PGUSER / APP_PGPASSWORD  # migrations only: least-privilege role created for the API to log in as
AUTH_ISSUER / AUTH_AUDIENCE  # Hydra issuer (https://auth.atoloans.com) / atoloans-api. Customer routes take
                      # only the access token (X-Auth-Request-Access-Token from the gateway, or
                      # Authorization: Bearer), checked with atoloans-auth-client (private git
                      # dependency, tag client-v0.3.0). No AUTH_ISSUER = customer and service routes 503.
```

Service routes (`/credit-unions`, `/update`, `/ratesheetuploader`, `/users`, `/customers`, loan
applications) take dealer-hub's service token from Hydra (audience `atoloans-api`, one scope per
route group) plus the person it acts for: a dealer's own token in `X-Dealer-Access-Token` (the
only source of `dealer_id`), or an Atoloan staff member's in `X-Staff-Access-Token` on the
staff-only routes (step 5c; the old admin dealer role grants nothing). Mapping in
`app/core/security.py`. atoloans-auth's tables (`auth_*`: passkeys, staff accounts, invites)
are created by `scripts/run_migrations.py` too.

Public routes: `/validate-zipcode`, `/hello`, `/db-check`. Customers sign in and out at
`auth.<domain>` (atoloans-auth + Hydra, repo atoloan-auth), through the gateway on the API host
(`/oauth2/start`, `/oauth2/sign_out`); this backend has no sign-in routes, but owns the schema of
`users` and `customer_login_codes`, which atoloans-auth uses (`customer_sessions` is unused, left over).
Customer routes (access token): `/me`, `/me/applications`, `/me/close`,
`/me/applications/{id}/documents`. atoloans-bank-finder's `/findback` checks the same tokens.
An account's credit checks are locked to the person its first signed-in pull was for
(`locked_name` on `/me`, from `loan_applications`): the bank finder refuses any other name,
and `PATCH /me` refuses a name change (409) — support corrects names via the admin API.

CORS is configured for `http://localhost:5173` and `http://localhost:5174` (Vite dev servers),
with credentials. Cross-origin writes from any other Origin get 403 (CSRF guard in `app/main.py`).
