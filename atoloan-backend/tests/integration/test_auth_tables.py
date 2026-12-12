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
