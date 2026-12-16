"""
Database migration script — run this before starting the API server.

Executed by the Kubernetes init container on every deployment.
Safe to run repeatedly: all statements use IF NOT EXISTS / IF EXISTS guards.

What it does:
  1. Creates all tables that don't exist yet (via SQLAlchemy metadata.create_all).
  2. Runs additive ALTER TABLE statements for columns added after initial schema
     creation (these are idempotent — IF NOT EXISTS).
  3. If APP_PGUSER / APP_PGPASSWORD are set, creates that least-privilege
     login role (data read/write only — no DDL) for the API to connect as.
     Migrations themselves keep running as the owner/master user.
  4. Exits 0 on success, non-zero on failure (causing the init container to
     fail and preventing the API pod from starting).
"""

import asyncio
import logging
import os
import sys
from pathlib import Path

# Ensure the project root (parent of scripts/) is on sys.path so `app` is importable
# whether running locally or inside the Docker container (CWD=/app).
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# Load .env when running locally (no-op in production where env vars are injected)
_env_file = _ROOT / ".env"
if _env_file.exists():
    from dotenv import load_dotenv
    load_dotenv(_env_file, override=False)

from sqlalchemy import text

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tables not managed by SQLAlchemy metadata — created via raw DDL.
# Order matters: respect foreign key dependencies.
#   1. bank_info (no deps)
#   2. zipcode   (no deps)
#   3. rate_policy_items  (FK → bank_info)
#   4. loan_program_items (FK → bank_info, rate_policy_items)
# ---------------------------------------------------------------------------
_CREATE_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS bank_info (
        bank_id                             SERIAL PRIMARY KEY,
        name                                TEXT UNIQUE,
        approval_status                     TEXT NOT NULL DEFAULT 'pending',
        effective_date                      DATE,
        replaces_rate_sheet_date            DATE,
        address                             TEXT,
        contact_phone                       TEXT,
        contact_fax                         TEXT,
        contact_email                       TEXT,
        contact_website                     TEXT,
        contact_person                      TEXT,
        membership_eligibility              TEXT,
        branch_locations                    TEXT[],
        notes                               TEXT,
        maximum_debt_to_income_ratio        TEXT,
        is_cosigner_allowed                 BOOLEAN,
        is_cosigner_same_address_required   BOOLEAN,
        cosigner_requirement_guidelines     TEXT[],
        accept_out_region_loans             BOOLEAN,
        out_region_list                     TEXT[],
        is_credit_union_member_required     BOOLEAN,
        ftd_is_participant                  BOOLEAN,
        ftd_guidelines                      TEXT[],
        ftd_description                     TEXT,
        ftd_max_amount                      TEXT,
        ftd_max_term                        TEXT,
        ftd_ltv                             TEXT,
        ftd_fico_pricing                    TEXT,
        ftd_requirements                    TEXT,
        subprime_description                TEXT,
        subprime_fico_limit                 TEXT,
        subprime_max_amount                 TEXT,
        subprime_max_term                   TEXT,
        subprime_ltv                        TEXT,
        subprime_income_proof_required      TEXT,
        subprime_auto_history_requirement   TEXT,
        dealer_participation_percentage     TEXT,
        dealer_participation_minimum        TEXT,
        dealer_participation_maximum        TEXT,
        dealer_participation_conditions     TEXT,
        chargeback_policy                   TEXT,
        funding_method                      TEXT,
        funding_contact_email               TEXT,
        funding_contact_phone               TEXT,
        funding_hours                       TEXT,
        funding_address                     TEXT,
        lien_holder_name                    TEXT,
        lien_holder_mailing_address         TEXT,
        lien_holder_physical_address        TEXT,
        lien_holder_insurance_address       TEXT,
        lien_holder_electronic_lien_code    TEXT,
        disclaimers                         TEXT[],
        rate_change_policy                  TEXT,
        eligibility_notes                   TEXT,
        other_comments                      TEXT,
        created_at                          TIMESTAMP DEFAULT NOW(),
        updated_at                          TIMESTAMP DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS zipcode (
        zipcode                  TEXT PRIMARY KEY,
        city                     TEXT,
        county                   TEXT,
        state                    TEXT,
        zip_type                 TEXT,
        active                   BOOLEAN,
        other_acceptable_cities  TEXT,
        timezone                 TEXT,
        area_codes               TEXT,
        latitude                 DOUBLE PRECISION,
        longitude                DOUBLE PRECISION
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rate_policy_items (
        id          SERIAL PRIMARY KEY,
        bank_id     INTEGER NOT NULL REFERENCES bank_info(bank_id) ON DELETE CASCADE,
        item_type   TEXT NOT NULL,
        description TEXT NOT NULL,
        value       TEXT,
        value_type  TEXT,
        conditions  TEXT,
        created_at  TIMESTAMP DEFAULT NOW(),
        updated_at  TIMESTAMP DEFAULT NOW(),
        UNIQUE (bank_id, item_type, description)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS loan_program_items (
        loan_program_id  SERIAL PRIMARY KEY,
        bank_id          INTEGER NOT NULL REFERENCES bank_info(bank_id) ON DELETE CASCADE,
        rate_policy_id   INTEGER REFERENCES rate_policy_items(id) ON DELETE SET NULL,
        item_type        TEXT NOT NULL,
        parent_id        INTEGER,
        program_name     TEXT,
        vehicle_type     TEXT,
        model_year_range TEXT,
        min_model_year   INTEGER,
        max_model_year   INTEGER,
        mileage_limit    TEXT,
        base_ltv         TEXT,
        max_ltv          TEXT,
        ltv_notes        TEXT,
        tier_name        TEXT,
        credit_score_range TEXT,
        min_credit_score INTEGER,
        max_credit_score INTEGER,
        term_in_months   INTEGER,
        min_loan_amount  INTEGER,
        max_loan_amount  INTEGER,
        rate             TEXT,
        term_conditions  TEXT,
        created_at       TIMESTAMP DEFAULT NOW(),
        updated_at       TIMESTAMP DEFAULT NOW(),
        UNIQUE (bank_id, item_type, program_name, tier_name, term_in_months)
    )
    """,
]

# atoloans-auth's tables: the dealer passkey second factor and dealer password reset (auth
# plan step 5b), and Atoloan staff accounts with their invites (step 5c). atoloans-auth reads and writes them; their schema lives here with the
# rest of the shared database's. `subject` is the token subject (a dealer user, USR-…).
_AUTH_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS auth_passkeys (
        id            BIGSERIAL PRIMARY KEY,
        subject       TEXT NOT NULL,
        credential_id BYTEA NOT NULL UNIQUE,
        public_key    BYTEA NOT NULL,
        sign_count    BIGINT NOT NULL DEFAULT 0,
        transports    TEXT[],
        aaguid        TEXT,
        name          TEXT,
        created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        last_used_at  TIMESTAMPTZ
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_auth_passkeys_subject ON auth_passkeys (subject)",
    # When a dealer user without a passkey must have set one up (a 14-day grace from first sight)
    """
    CREATE TABLE IF NOT EXISTS auth_second_factor (
        subject         TEXT PRIMARY KEY,
        enroll_deadline TIMESTAMPTZ NOT NULL,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    # Short-lived ceremony state, bound to a Hydra login challenge: WebAuthn challenges and
    # the emailed code that must precede a passkey registration
    """
    CREATE TABLE IF NOT EXISTS auth_challenges (
        id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        subject         TEXT NOT NULL,
        purpose         TEXT NOT NULL CHECK (purpose IN ('passkey_register', 'passkey_login', 'enroll_code')),
        challenge       BYTEA,
        code_hash       BYTEA,
        attempts        INTEGER NOT NULL DEFAULT 0,
        login_challenge TEXT,
        expires_at      TIMESTAMPTZ NOT NULL,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_auth_challenges_subject_purpose ON auth_challenges (subject, purpose)",
    # Password-reset links: only the token's hash is stored; single use, 30 minutes
    """
    CREATE TABLE IF NOT EXISTS auth_password_resets (
        token_hash   BYTEA PRIMARY KEY,
        subject      TEXT NOT NULL,
        email        TEXT NOT NULL,
        expires_at   TIMESTAMPTZ NOT NULL,
        used_at      TIMESTAMPTZ,
        requested_ip TEXT,
        created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_auth_password_resets_email ON auth_password_resets (email, created_at)",
    # Atoloan staff (auth plan step 5c): their own accounts, signing in with a password, then a passkey.
    # staff_id "STF-######" from the sequence; their passkeys are auth_passkeys rows with that subject.
    "CREATE SEQUENCE IF NOT EXISTS auth_staff_id_seq",
    """
    CREATE TABLE IF NOT EXISTS auth_staff (
        staff_id      TEXT PRIMARY KEY,
        email         TEXT NOT NULL,
        name          TEXT NOT NULL,
        active        BOOLEAN NOT NULL DEFAULT true,
        created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        last_login_at TIMESTAMPTZ,
        created_by    TEXT
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS auth_staff_email_lower ON auth_staff (lower(email))",
    # Emailed links to register a staff member's passkey: only the token's hash; single use
    """
    CREATE TABLE IF NOT EXISTS auth_staff_invites (
        token_hash BYTEA PRIMARY KEY,
        staff_id   TEXT NOT NULL REFERENCES auth_staff (staff_id) ON DELETE CASCADE,
        expires_at TIMESTAMPTZ NOT NULL,
        used_at    TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    # Staff sign in with a password too, then their passkey: a bcrypt hash, NULL until their
    # invite sets it (and again after a reset). Wrong passwords are kept for the throttle
    # (5 per email and address, 50 per email, in 15 minutes), shared by every replica.
    "ALTER TABLE auth_staff ADD COLUMN IF NOT EXISTS password_hash TEXT",
    """
    CREATE TABLE IF NOT EXISTS auth_staff_login_failures (
        id        BIGSERIAL PRIMARY KEY,
        email     TEXT NOT NULL,
        ip        TEXT NOT NULL,
        failed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_auth_staff_login_failures_email ON auth_staff_login_failures (email, failed_at)",
    # Staff ceremonies join the purposes. Re-created only while it lacks them, so a rerun
    # takes no lock on a table already migrated.
    """
    DO $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint
            WHERE conname = 'auth_challenges_purpose_check'
              AND conrelid = 'auth_challenges'::regclass
              AND pg_get_constraintdef(oid) LIKE '%staff_register%'
        ) THEN
            ALTER TABLE auth_challenges DROP CONSTRAINT IF EXISTS auth_challenges_purpose_check;
            ALTER TABLE auth_challenges ADD CONSTRAINT auth_challenges_purpose_check CHECK (
                purpose IN ('passkey_register', 'passkey_login', 'enroll_code', 'staff_login', 'staff_register'));
        END IF;
    END $$
    """,
]

# Additive ALTER TABLE statements — add a line here whenever a column is
# added to an already-existing table.
_ALTER_STATEMENTS = [
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS city VARCHAR(100)",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS state VARCHAR(100)",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS zipcode VARCHAR(20)",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS drivers_license_key VARCHAR(1024)",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS paycheck_key VARCHAR(1024)",
    # Rate sheet schema optimization (docs/rate_sheet_schema_optimization.md), Phase 1 (#1-#4):
    # numeric fields derived alongside the existing free-text ones so matching/ranking
    # doesn't have to re-parse strings at query time. NULL on rows ingested before this
    # migration until that bank's rate sheet is re-uploaded.
    "ALTER TABLE bank_info ADD COLUMN IF NOT EXISTS maximum_debt_to_income_ratio_value NUMERIC",
    "ALTER TABLE loan_program_items ADD COLUMN IF NOT EXISTS base_ltv_value NUMERIC",
    "ALTER TABLE loan_program_items ADD COLUMN IF NOT EXISTS max_ltv_value NUMERIC",
    "ALTER TABLE loan_program_items ADD COLUMN IF NOT EXISTS mileage_limit_value INTEGER",
    "ALTER TABLE loan_program_items ADD COLUMN IF NOT EXISTS rate_value NUMERIC",
    # Rate sheet schema optimization, Phase 2 (#6, #9, #10): constrained categorical fields
    # (values are enforced at the Pydantic/LLM-extraction layer via Literal types, not a DB
    # CHECK constraint, matching how item_type/value_type are already handled).
    "ALTER TABLE bank_info ADD COLUMN IF NOT EXISTS credit_bureau TEXT",
    "ALTER TABLE bank_info ADD COLUMN IF NOT EXISTS credit_score_model TEXT",
    "ALTER TABLE rate_policy_items ADD COLUMN IF NOT EXISTS fee_category TEXT",
    "ALTER TABLE loan_program_items ADD COLUMN IF NOT EXISTS tier_rank INTEGER",
    # Rate sheet schema optimization, Phase 6 (#28, #30): condition classification for
    # discounts/adjustments, and multi-path membership eligibility, so bank_finder can apply
    # discounts and pre-filter by membership without re-parsing free text at query time.
    "ALTER TABLE rate_policy_items ADD COLUMN IF NOT EXISTS condition_type TEXT",
    "ALTER TABLE rate_policy_items ADD COLUMN IF NOT EXISTS threshold_value NUMERIC",
    "ALTER TABLE bank_info ADD COLUMN IF NOT EXISTS membership_paths TEXT[]",
    # Dealer-scoped soft pull: link an application to the dealer who ran it,
    # and store every matched bank's own offer (not just the single best).
    "ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS dealer_id VARCHAR(20)",
    "ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS matched_banks JSONB",
    # Deterministic per-email user_id (see loan_application_mutations.user_id_from_email) —
    # a stable join key across users/loan_applications independent of raw email matching.
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS user_id BIGINT",
    # Postgres has no ADD CONSTRAINT IF NOT EXISTS for UNIQUE — a unique
    # index is the idempotent equivalent.
    "CREATE UNIQUE INDEX IF NOT EXISTS users_user_id_key ON users (user_id)",
    "ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS user_id BIGINT",
    # Lenders: existing rows are grandfathered as approved; anything inserted
    # afterwards (dealer-submitted rate sheets) starts pending until an admin
    # approves it, and only approved lenders are matched to customers.
    "ALTER TABLE bank_info ADD COLUMN IF NOT EXISTS approval_status TEXT NOT NULL DEFAULT 'approved'",
    "ALTER TABLE bank_info ALTER COLUMN approval_status SET DEFAULT 'pending'",
    # Credit-pull audit trail (FCRA): who ran it, consent time, origin IP
    "ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS consent_at TIMESTAMPTZ",
    "ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS client_ip VARCHAR(64)",
    "ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS upload_token_hash VARCHAR(64)",
    # Uploaded documents belong to the application, not to an unverified email
    "ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS drivers_license_key VARCHAR(1024)",
    "ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS paycheck_key VARCHAR(1024)",
    # Customer accounts (sign-in tables themselves come from metadata.create_all)
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'active'",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS id BIGINT GENERATED BY DEFAULT AS IDENTITY",
    "CREATE UNIQUE INDEX IF NOT EXISTS users_id_key ON users (id)",
    "ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS customer_email VARCHAR(320)",
    "CREATE INDEX IF NOT EXISTS ix_loan_applications_customer_email ON loan_applications (customer_email)",
    "ALTER TABLE customer_login_codes ADD COLUMN IF NOT EXISTS failures INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE customer_login_codes ADD COLUMN IF NOT EXISTS failures_window_started_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
    # Nationwide zipcode data (scripts/us_zip_codes.csv) — columns beyond the
    # original California-only zipcode/city/county.
    "ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS applied_for JSONB",
    "ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS dti_band VARCHAR(16)",
    # Which bureau 700Credit pulled (TU / XPN / EFX) — dealers choose it in dealer-hub
    "ALTER TABLE loan_applications ADD COLUMN IF NOT EXISTS prequal_bureau VARCHAR(8)",
    "ALTER TABLE zipcode ADD COLUMN IF NOT EXISTS state TEXT",
    "ALTER TABLE zipcode ADD COLUMN IF NOT EXISTS zip_type TEXT",
    "ALTER TABLE zipcode ADD COLUMN IF NOT EXISTS active BOOLEAN",
    "ALTER TABLE zipcode ADD COLUMN IF NOT EXISTS other_acceptable_cities TEXT",
    "ALTER TABLE zipcode ADD COLUMN IF NOT EXISTS timezone TEXT",
    "ALTER TABLE zipcode ADD COLUMN IF NOT EXISTS area_codes TEXT",
    "ALTER TABLE zipcode ADD COLUMN IF NOT EXISTS latitude DOUBLE PRECISION",
    "ALTER TABLE zipcode ADD COLUMN IF NOT EXISTS longitude DOUBLE PRECISION",
]


async def run() -> None:
    # Import here so env vars are already loaded before SQLAlchemy reads them
    from app.db import get_engine, metadata  # noqa: PLC0415

    engine = get_engine()
    logger.info("Running migrations...")

    async with engine.begin() as conn:
        # Step 1: raw DDL tables (bank_info, zipcode, rate_policy_items, loan_program_items)
        logger.info("Creating core tables...")
        for stmt in _CREATE_STATEMENTS:
            await conn.execute(text(stmt))
        logger.info("Core tables OK")

        # Step 2: SQLAlchemy-managed tables (users, loan_applications)
        logger.info("Creating metadata-managed tables...")
        await conn.run_sync(metadata.create_all)
        logger.info("Metadata tables OK")

        # Step 2b: atoloans-auth's tables
        for stmt in _AUTH_STATEMENTS:
            await conn.execute(text(stmt))
        logger.info("atoloans-auth tables OK")

        # Step 3: additive column migrations on existing tables
        for stmt in _ALTER_STATEMENTS:
            logger.info("Executing: %s", stmt.strip())
            await conn.execute(text(stmt))

        # Step 4: seed zipcode table from CSV (upsert — idempotent, refreshes existing rows)
        await _seed_zipcodes(conn)

        # Step 5: backfill user_id for rows written before that column existed
        await _backfill_user_ids(conn)

        # Step 6: the API's own role — after all tables exist so the grants cover them
        await _ensure_app_role(conn)

    logger.info("All migrations complete.")


async def _ensure_app_role(conn) -> None:
    """Create/refresh the API's login role: read/write data, nothing else.
    A SQL injection or stolen API credential then can't drop tables, create
    roles or read other databases the way the RDS master user could."""
    user = os.getenv("APP_PGUSER", "").strip()
    password = os.getenv("APP_PGPASSWORD", "")
    if not user or not password:
        logger.info("APP_PGUSER/APP_PGPASSWORD not set — skipping app role (API uses the migration user)")
        return

    exists = await conn.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :u"), {"u": user})
    verb = "ALTER" if exists else "CREATE"
    # Identifiers and the password literal are quoted by Postgres' format(%I/%L);
    # exec_driver_sql so a ':' in the generated SQL is never read as a bind param.
    statements = [
        f"SELECT format('{verb} ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD %L', CAST(:u AS text), CAST(:p AS text))",
        "SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), CAST(:u AS text))",
        "SELECT format('GRANT USAGE ON SCHEMA public TO %I', CAST(:u AS text))",
        "SELECT format('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO %I', CAST(:u AS text))",
        "SELECT format('GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO %I', CAST(:u AS text))",
    ]
    for stmt in statements:
        sql = await conn.scalar(text(stmt), {"u": user, "p": password})
        await conn.exec_driver_sql(sql)
    logger.info("App role %s ready (%s)", user, verb.lower())


async def _backfill_user_ids(conn) -> None:
    from app.services.loan_application_mutations import user_id_from_email  # noqa: PLC0415

    result = await conn.execute(text("SELECT email FROM users WHERE user_id IS NULL"))
    emails = [row[0] for row in result.fetchall()]
    for email in emails:
        uid = user_id_from_email(email)
        await conn.execute(
            text("UPDATE users SET user_id = :uid WHERE email = :email"),
            {"uid": uid, "email": email},
        )
        await conn.execute(
            text("UPDATE loan_applications SET user_id = :uid WHERE email = :email AND user_id IS NULL"),
            {"uid": uid, "email": email},
        )
    if emails:
        logger.info("Backfilled user_id for %d user(s)", len(emails))


async def _seed_zipcodes(conn) -> None:
    import csv

    csv_path = Path(__file__).parent / "us_zip_codes.csv"
    if not csv_path.exists():
        logger.warning("Zipcode CSV not found at %s — skipping seed", csv_path)
        return

    def _text(value: str | None) -> str | None:
        value = (value or "").strip()
        return value or None

    def _float(value: str | None) -> float | None:
        value = (value or "").strip()
        return float(value) if value else None

    def _bool(value: str | None) -> bool | None:
        value = (value or "").strip().lower()
        if value in ("true", "1", "yes"):
            return True
        if value in ("false", "0", "no"):
            return False
        return None

    rows = []
    with csv_path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            zipcode = _text(row.get("zip_code"))
            if not zipcode:
                continue
            rows.append({
                "zipcode": zipcode,
                "city": _text(row.get("primary_city")),
                "county": _text(row.get("county")),
                "state": _text(row.get("state")),
                "zip_type": _text(row.get("zip_type")),
                "active": _bool(row.get("active")),
                "other_acceptable_cities": _text(row.get("other_acceptable_cities")),
                "timezone": _text(row.get("timezone")),
                "area_codes": _text(row.get("area_codes")),
                "latitude": _float(row.get("latitude")),
                "longitude": _float(row.get("longitude")),
            })

    if not rows:
        logger.warning("Zipcode CSV is empty — skipping seed")
        return

    # Upsert so rows seeded from the old California-only CSV pick up the new
    # columns, and edits to the CSV propagate on the next deploy.
    upsert = text("""
        INSERT INTO zipcode (
            zipcode, city, county, state, zip_type, active,
            other_acceptable_cities, timezone, area_codes, latitude, longitude
        ) VALUES (
            :zipcode, :city, :county, :state, :zip_type, :active,
            :other_acceptable_cities, :timezone, :area_codes, :latitude, :longitude
        )
        ON CONFLICT (zipcode) DO UPDATE SET
            city                    = EXCLUDED.city,
            county                  = EXCLUDED.county,
            state                   = EXCLUDED.state,
            zip_type                = EXCLUDED.zip_type,
            active                  = EXCLUDED.active,
            other_acceptable_cities = EXCLUDED.other_acceptable_cities,
            timezone                = EXCLUDED.timezone,
            area_codes              = EXCLUDED.area_codes,
            latitude                = EXCLUDED.latitude,
            longitude               = EXCLUDED.longitude
    """)

    batch_size = 2000
    for i in range(0, len(rows), batch_size):
        await conn.execute(upsert, rows[i : i + batch_size])

    logger.info("Zipcode seed: %d rows upserted from %s", len(rows), csv_path.name)

if __name__ == "__main__":
    try:
        asyncio.run(run())
    except Exception:
        logger.exception("Migration failed")
        sys.exit(1)
