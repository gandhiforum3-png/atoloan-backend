"""
atoloans-auth's tables (auth plan step 5b) come from these migrations, re-runnably.
Runs against the local Postgres; skipped when it isn't reachable.
"""
import asyncio

import pytest
from sqlalchemy import text

import app.db as db
from scripts import run_migrations


def _run(coro):
    async def wrapped():
        try:
            return await coro
        finally:
            await db.get_engine().dispose()
            db._engine = None

    return asyncio.run(wrapped())


async def _probe():
    try:
        await db.test_connection()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _run(_probe()), reason="local Postgres not reachable")

EXPECTED = {
    "auth_passkeys": {"id", "subject", "credential_id", "public_key", "sign_count", "transports", "aaguid", "name",
                      "created_at", "last_used_at"},
    "auth_second_factor": {"subject", "enroll_deadline", "created_at"},
    "auth_challenges": {"id", "subject", "purpose", "challenge", "code_hash", "attempts", "login_challenge",
                        "expires_at", "created_at"},
    "auth_password_resets": {"token_hash", "subject", "email", "expires_at", "used_at", "requested_ip", "created_at"},
    "auth_staff": {"staff_id", "email", "name", "active", "created_at", "last_login_at", "created_by", "password_hash"},
    "auth_staff_login_failures": {"id", "email", "ip", "failed_at"},
    "auth_staff_invites": {"token_hash", "staff_id", "expires_at", "used_at", "created_at"},
}


async def _columns():
    async with db.get_engine().connect() as conn:
        rows = await conn.execute(text(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name LIKE 'auth\\_%'"))
        found = {}
        for table, column in rows:
            found.setdefault(table, set()).add(column)
        return found


def test_auth_tables_exist_and_rerun_cleanly():
    _run(run_migrations.run())
    _run(run_migrations.run())  # a second run changes nothing and doesn't fail
    found = _run(_columns())
    for table, columns in EXPECTED.items():
        assert found.get(table) == columns, table


def test_challenge_purpose_is_constrained():
    async def bad_purpose():
        async with db.get_engine().begin() as conn:
            await conn.execute(text(
                "INSERT INTO auth_challenges (subject, purpose, expires_at) VALUES ('USR-000001', 'other', now())"))

    with pytest.raises(Exception, match="check constraint"):
        _run(bad_purpose())


def test_staff_purposes_are_allowed_and_staff_emails_unique():
    async def run():
        async with db.get_engine().begin() as conn:
            for purpose in ("staff_login", "staff_register"):
                await conn.execute(text(
                    "INSERT INTO auth_challenges (subject, purpose, expires_at) VALUES ('STF-000001', :p, now())"), {"p": purpose})
            await conn.execute(text("DELETE FROM auth_challenges WHERE subject = 'STF-000001'"))
            staff_id = "STF-" + str(await conn.scalar(text("SELECT nextval('auth_staff_id_seq')"))).zfill(6)
            await conn.execute(text("INSERT INTO auth_staff (staff_id, email, name) VALUES (:s, 'Kim@Atoloan.test', 'Kim')"),
                               {"s": staff_id})
        try:
            async with db.get_engine().begin() as conn:
                await conn.execute(text("INSERT INTO auth_staff (staff_id, email, name) VALUES ('STF-999999', 'kim@atoloan.test', 'K')"))
            raise AssertionError("a second account for the same email (any case) was accepted")
        except Exception as exc:
            assert "auth_staff_email_lower" in str(exc)
        finally:
            async with db.get_engine().begin() as conn:
                await conn.execute(text("DELETE FROM auth_staff WHERE staff_id = :s"), {"s": staff_id})

    _run(run_migrations.run())
    _run(run())
