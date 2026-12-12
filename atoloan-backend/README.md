# ATOLoan Backend

FastAPI backend for the ATOLoan auto loan pre-qualification platform. Handles customer accounts (`/me`), loan application records, documents and lender administration. Customers sign in at `auth.<domain>` ([atoloan-auth](https://github.com/gandhiforum3-png/atoloan-auth): Hydra + atoloans-auth); the gateway (oauth2-proxy) passes their access token, which this backend checks with `atoloans-auth-client` (`AUTH_ISSUER`, `AUTH_AUDIENCE`). This backend still owns the sign-in tables' schema (`users`, `customer_login_codes`). Credit pre-qualification and bank matching (`POST /findback`) live in the separate [atoloans-bank-finder](https://github.com/gandhiforum3-png/atoloans-bank-finder) service, which checks the same tokens and uses this backend's database tables. Rate sheet parsing and ingestion live in the separate [atoloans-rate-sheets](https://github.com/gandhiforum3-png/atoloans-rate-sheets) service; this backend forwards `/ratesheetuploader` and `/update` to it.

---

## Table of Contents

- [Architecture Overview](#architecture-overview)
- [Prerequisites](#prerequisites)
- [Local Development Setup](#local-development-setup)
- [Environment Variables](#environment-variables)
- [Running the Server](#running-the-server)
- [Running Tests](#running-tests)
- [Database](#database)
- [Key API Endpoints](#key-api-endpoints)
- [Project Structure](#project-structure)
- [Deployment](#deployment)

---

## Architecture Overview

```
User Request
    │
    ▼
FastAPI (uvicorn)
    │
    ├── POST /ratesheetuploader  → forwarded to atoloans-rate-sheets POST /rate-sheets/parse  (PDF → Claude → JSON)
    ├── POST /update             → forwarded to atoloans-rate-sheets POST /rate-sheets/ingest (JSON → bank_info, rate_policy_items, loan_program_items)
    └── POST /validate-zipcode  → lookup zipcode table → { valid, city }

PostgreSQL (AWS RDS in prod, local in dev)
    ├── bank_info
    ├── rate_policy_items
    ├── loan_program_items
    ├── zipcode               (seeded with 2,657 California zip codes on first deploy)
    ├── users
    └── loan_applications
```

**Tech stack:** Python 3.12 · FastAPI · async SQLAlchemy 2.0 · asyncpg · PostgreSQL 16

---

## Prerequisites

Install these before setting up the project.

### System dependencies

| Dependency | Purpose | Install |
|---|---|---|
| Python 3.12+ | Runtime | `brew install python@3.12` |
| PostgreSQL | Local database | `brew install postgresql@16` |

### Accounts / API keys required

| Service | Purpose | Where to get it |
|---|---|---|

---

## Local Development Setup

```bash
# 1. Clone the repo
git clone <repo-url>
cd atoloan-backend

# 2. Create and activate virtual environment (from repo root)
python3.12 -m venv .venv
source .venv/bin/activate

# 3. Install Python dependencies
pip install -r atoloan-backend/requirements.txt

# 4. Create your local .env file (see Environment Variables section below)
cp atoloan-backend/.env.example atoloan-backend/.env
# Then edit .env with your actual values

# 5. Start local PostgreSQL
brew services start postgresql@16

# 6. Create the database
createdb atoloan

# 7. Run database migrations (creates all tables + seeds zip codes)
cd atoloan-backend
python scripts/run_migrations.py

# 8. Start the dev server
uvicorn app.main:app --reload
```

The API will be available at `http://localhost:8000`.
Interactive docs: `http://localhost:8000/docs`

---

## Environment Variables

Create `atoloan-backend/.env` with the following. **Never commit this file — it is in `.gitignore`.**

```env
# ── Database ─────────────────────────────────────────────────────────────────
PGHOST=localhost
PGPORT=5432
PGUSER=<your-postgres-username>
PGPASSWORD=<your-postgres-password>
PGDATABASE=atoloan

# DATABASE_URL overrides the individual PG vars above if set
# DATABASE_URL=postgresql+asyncpg://user:password@localhost:5432/atoloan

# ── Rate sheet service (atoloans-rate-sheets) ───────────────────────────────
# /ratesheetuploader and /update forward here, with this backend's own service token
RATE_SHEET_SERVICE_URL=http://localhost:8002

# ── Tokens (atoloans-auth + Hydra) ───────────────────────────────────────────
# AUTH_ISSUER: Hydra's issuer. Customers' tokens and other services' tokens are
# checked against its keys; without it those routes answer 503.
# AUTH_CLIENT_ID / AUTH_CLIENT_SECRET: this backend as a Hydra client (client
# credentials), for its calls to atoloans-rate-sheets.
AUTH_ISSUER=http://localhost:4444
AUTH_CLIENT_ID=atoloan-api
AUTH_CLIENT_SECRET=

# ── CORS ─────────────────────────────────────────────────────────────────────
# Comma-separated list of allowed origins (Vite dev server defaults shown)
CORS_ORIGINS=http://localhost:5173,http://localhost:5174
```

### Variable reference

| Variable | Required | Default | Description |
|---|---|---|---|
| `PGHOST` | Yes | `localhost` | PostgreSQL host |
| `PGPORT` | No | `5432` | PostgreSQL port |
| `PGUSER` | Yes | — | PostgreSQL username |
| `PGPASSWORD` | Yes | — | PostgreSQL password |
| `PGDATABASE` | No | `atoloan` | PostgreSQL database name |
| `DATABASE_URL` | No | — | Full connection string (overrides PG vars) |
| `RATE_SHEET_SERVICE_URL` | No | `http://localhost:8002` | atoloans-rate-sheets, behind `/ratesheetuploader` and `/update` |
| `RATE_SHEET_SERVICE_TIMEOUT` | No | `300` | Seconds to wait for it (parsing takes about a minute) |
| `CORS_ORIGINS` | No | `http://localhost:5173,...` | Comma-separated allowed origins |

*Required for the relevant feature to work; the server starts without them but those endpoints will return errors.

---

## Running the Server

```bash
# Always run from inside atoloan-backend/atoloan-backend/
cd atoloan-backend/atoloan-backend

# Development (auto-reload on file changes)
uvicorn app.main:app --reload

# Production-like (no reload, multiple workers)
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2
```

---

## Running Tests

```bash
cd atoloan-backend/atoloan-backend

# All tests
pytest tests/

# Unit tests only (no DB or external APIs needed)
pytest tests/ --ignore=tests/integration -v

# Integration tests (require a live DB and .env)
pytest tests/integration/ -v

# Single file
pytest tests/test_rate_sheets.py -v
```

### Test structure

| Path | Type | Requires |
|---|---|---|
| `tests/test_*.py` | Unit | Nothing |
| `tests/integration/` | Integration | Live DB |
| `tests/test_rate_sheets.py` | Unit | Nothing (rate sheet service mocked) |

---

## Database

### Schema

| Table | Description |
|---|---|
| `bank_info` | Credit union profiles, contact info, geographic eligibility, loan policies |
| `rate_policy_items` | Rate discounts, adjustments, fees per bank |
| `loan_program_items` | Loan programs → tiers → terms (hierarchical, `item_type` discriminator) |
| `zipcode` | Zipcode-to-city/county lookup (2,657 California zip codes pre-seeded) |
| `users` | User accounts (email is unique key) |
| `loan_applications` | Pre-qualification results and matched bank offer per user |

### Migrations

The migration script is idempotent — safe to run on every deploy:

```bash
cd atoloan-backend/atoloan-backend
python scripts/run_migrations.py
```

What it does:
1. Creates all missing tables (`CREATE TABLE IF NOT EXISTS`)
2. Applies additive column changes (`ALTER TABLE ... ADD COLUMN IF NOT EXISTS`)
3. Seeds the `zipcode` table from `scripts/us_zip_codes.csv` (upserts — refreshes existing rows)

In Kubernetes, this runs automatically as an **init container** before the API pod starts — no manual migration step needed on deploy.

---

## Key API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/hello` | Health check |
| `POST` | `/ratesheetuploader` | Upload a PDF rate sheet — returns parsed JSON (via atoloans-rate-sheets) |
| `POST` | `/update` | Save parsed rate sheet to database (via atoloans-rate-sheets) |
| `POST` | `/validate-zipcode` | Check if a zip code exists in the database |
| `GET` | `/credit-unions` | List all credit unions |
| `GET` | `/credit-unions/{id}` | Get a single credit union with all rate data |
| `DELETE` | `/credit-unions/{id}` | Delete a credit union and all related records |

Full interactive docs at `http://localhost:8000/docs` when running locally.

---

## Project Structure

```
atoloan-backend/              ← repo root
├── .venv/                    ← virtual environment (not committed)
└── atoloan-backend/          ← active application (always work from here)
    ├── app/
    │   ├── main.py                       ← FastAPI app + router registration
    │   ├── db.py                         ← async SQLAlchemy engine + metadata
    │   ├── core/
    │   │   ├── config.py                 ← Settings (pydantic-settings, lru_cache)
    │   │   └── dependencies.py           ← get_conn async DB dependency
    │   ├── api/routers/
    │   │   ├── health.py                 ← GET /hello
    │   │   ├── rate_sheets.py            ← /ratesheetuploader + /update pass-throughs
    │   │   ├── credit_unions.py          ← read / approve / delete credit unions
    │   │   ├── zipcode.py                ← POST /validate-zipcode
    │   │   ├── users.py                  ← user management
    │   │   └── documents.py              ← document upload
    │   ├── services/
    │   │   ├── loan_application_mutations.py ← user_id derivation (migrations backfill)
    │   │   └── credit_unions.py          ← SELECT / CASCADE DELETE
    │   ├── models/
    │   │   ├── user_table.py             ← SQLAlchemy users table + shared metadata
    │   │   └── loan_application_table.py ← SQLAlchemy loan_applications table
    │   └── integrations/
    │       └── rate_sheet_service.py     ← atoloans-rate-sheets client
    ├── scripts/
    │   ├── run_migrations.py             ← DB migration + zipcode seed
    │   ├── us_zip_codes.csv              ← 42,788 US zip codes (zipcode seed)
    ├── tests/
    │   ├── test_*.py                     ← unit tests
    │   └── integration/                  ← integration tests (require live services)
    ├── Dockerfile
    ├── .dockerignore
    ├── requirements.txt
    └── .env                              ← local only, never committed
```

---

## Deployment

### Docker

```bash
cd atoloan-backend/atoloan-backend

# Build for linux/amd64 (required for AWS EC2)
docker buildx build --platform linux/amd64 --provenance=false --sbom=false \
  --no-cache -t gandhiforum3/atoloan-api:latest --load .

# Push to Docker Hub
docker push gandhiforum3/atoloan-api:latest
```

### Kubernetes (Production)

The production cluster is a k3s 2-node setup on AWS (1 server + 1 agent, t3.small).
Secrets are pulled from AWS Secrets Manager via External Secrets Operator.

```bash
# Point kubectl at the prod cluster
export KUBECONFIG=~/.kube/config-aws-prod

# Deploy / update
kubectl apply -f ../atoloan-infra/k8s/aws-prod/backend-aws-prod.yaml   # manifests live in atoloan-infra

# Watch rollout
kubectl rollout status deployment/atoloan-api -n atoloan-backend-prod

# View application logs
kubectl logs -n atoloan-backend-prod -l app=atoloan-api -c api -f

# View migration logs (init container)
kubectl logs -n atoloan-backend-prod -l app=atoloan-api -c db-migrate --tail=50
```

### Service-to-service calls

Other services call this one with a 5-minute access token that Hydra issued to them (client
credentials, audience `atoloans-api`), carrying only the route's scope; dealer-hub-backend is
the only caller. It also forwards the person it acts for: a dealer's own access token in
`X-Dealer-Access-Token` (the only source of `dealer_id`), or, on its staff-only `/admin`
routes, an Atoloan staff member's in `X-Staff-Access-Token` (auth plan step 5c: `typ` staff,
audience `atoloans-admin-api`). The old `admin` dealer role grants nothing.

| Routes | Scope | Acting for |
|---|---|---|
| `GET /credit-unions` | `creditunions:read` | a dealer or staff |
| `GET /credit-unions/{id}/ratesheet` | `creditunions:read` | staff |
| `DELETE /credit-unions/{id}`, `POST /credit-unions/{id}/approval` | `creditunions:write` | staff |
| `POST /ratesheetuploader`, `POST /update` | `ratesheets:upload` | a dealer |
| `GET /dealers/{dealer_id}/loan-applications[/summary]` | `loanapplications:read` | that dealer |
| `GET /loan-applications[/summary]` | `loanapplications:read` | staff |
| `/customers/*` | `customers:admin` | staff |
| `POST /users` (no caller left) | `users:write` | — |

This backend calls atoloans-rate-sheets the same way, as client `atoloan-api`
(`ratesheets:parse` for `/ratesheetuploader`, `ratesheets:ingest` for `/update`).

### Required AWS Secrets Manager secrets

These must exist before deploying (created by Terraform in `atoloan-infra`):

| Secret name | Keys |
|---|---|
| `atoloan/postgres-prod` | `PGUSER`, `PGPASSWORD`, `PGHOST`, `PGPORT`, `PGDATABASE` |
| (see atoloan-infra `services-prod.tf`) | this backend's Hydra client secret (→ `AUTH_CLIENT_SECRET`) |
