"""
Shared fixtures for integration tests.
Loads the .env file so DB credentials, 700Credit settings, etc. are available.
"""
from pathlib import Path

from dotenv import load_dotenv

# Load .env from the inner app root (atoloan-backend/atoloan-backend/.env)
_ENV_FILE = Path(__file__).parents[2] / ".env"
if _ENV_FILE.exists():
    load_dotenv(_ENV_FILE, override=False)


import asyncio  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402

import httpx  # noqa: E402
import jwt  # noqa: E402
import pytest  # noqa: E402
from atoloans_auth_client import TokenVerifier  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402


async def ensure_users(conn, emails) -> list[str]:
    """Create a minimal users row for each email that has none, and return the ones
    created (so the test can delete exactly those). Seeding loan_applications
    directly skips the users insert the real /findback flow does first, which
    breaks on databases that carry a loan_applications.email → users FK."""
    from sqlalchemy import text

    created = []
    for email in dict.fromkeys(e for e in emails if e):
        row = await conn.execute(
            text("INSERT INTO users (email, first_name, last_name) VALUES (:e, 'Test', 'User') "
                 "ON CONFLICT (email) DO NOTHING RETURNING email"),
            {"e": email},
        )
        if row.first():
            created.append(email)
    return created


async def drop_users(conn, emails) -> None:
    from sqlalchemy import text

    if emails:
        await conn.execute(text("DELETE FROM users WHERE email = ANY(:e)"), {"e": list(emails)})


def db_available() -> bool:
    import app.db as db

    async def probe():
        try:
            await db.test_connection()
            return True
        except Exception:
            return False
        finally:
            await db.get_engine().dispose()
            db._engine = None

    return asyncio.run(probe())


# ── Signed-in customers: access tokens as atoloans-auth issues them ──────────────
# Signed with a local ES256 key; the verifier reads its JWKS from a fake issuer.

TEST_ISSUER = "https://auth.atoloans.test"
TOKEN_HEADER = "X-Auth-Request-Access-Token"  # what the gateway passes on
# Fixed, not random: pytest loads this file as `conftest` and tests import it as
# tests.integration.conftest, so it can exist twice; both must sign with one key.
_KEY = ec.derive_private_key(0x5EED_70_7E57, ec.SECP256R1())


def jwks_transport(state: dict | None = None) -> httpx.MockTransport:
    """state["down"] = True makes the issuer answer 503."""
    state = state if state is not None else {}

    def handler(request):
        if state.get("down"):
            return httpx.Response(503)
        jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(_KEY.public_key()))
        return httpx.Response(200, json={"keys": [{**jwk, "kid": "k1", "alg": "ES256", "use": "sig"}]})

    return httpx.MockTransport(handler)


def make_token(sub, typ="customer", aud=("atoloans-api",), key=None, exp_in=300) -> str:
    now = int(time.time())
    claims = {"iss": TEST_ISSUER, "aud": list(aud), "sub": str(sub), "client_id": "customer-web", "iat": now,
              "nbf": now, "exp": now + exp_in, "jti": uuid.uuid4().hex, "scp": ["openid", "email"], "typ": typ}
    return jwt.encode(claims, key or _KEY, algorithm="ES256", headers={"kid": "k1"})


@pytest.fixture
def gateway(monkeypatch):
    """Customer routes check tokens from TEST_ISSUER."""
    import app.core.customer_session as customer_session
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "auth_issuer", TEST_ISSUER)
    verifier = TokenVerifier(issuer=TEST_ISSUER, audience="atoloans-api", transport=jwks_transport())
    monkeypatch.setattr(customer_session, "token_verifier", lambda: verifier)


def sign_out(client) -> None:
    client.headers.pop(TOKEN_HEADER, None)


async def _signed_in_account(email: str) -> int:
    """What atoloans-auth does once the emailed code checks out: the account,
    created on first sign-in (a row typed earlier by a guest or a dealer keeps
    none of its contact details), and last_login_at."""
    import app.db as db
    from sqlalchemy import text

    first_sign_in = "users.last_login_at IS NULL"
    async with db.get_engine().begin() as conn:
        return (
            await conn.execute(
                text(f"""
                    INSERT INTO users (email, first_name, last_name, last_login_at) VALUES (:e, '', '', NOW())
                    ON CONFLICT (email) DO UPDATE SET
                        first_name   = CASE WHEN {first_sign_in} THEN '' ELSE users.first_name END,
                        last_name    = CASE WHEN {first_sign_in} THEN '' ELSE users.last_name END,
                        phone_number = CASE WHEN {first_sign_in} THEN NULL ELSE users.phone_number END,
                        address      = CASE WHEN {first_sign_in} THEN NULL ELSE users.address END,
                        city         = CASE WHEN {first_sign_in} THEN NULL ELSE users.city END,
                        state        = CASE WHEN {first_sign_in} THEN NULL ELSE users.state END,
                        zipcode      = CASE WHEN {first_sign_in} THEN NULL ELSE users.zipcode END,
                        last_login_at = NOW()
                    RETURNING id
                """),
                {"e": email.strip().lower()},
            )
        ).scalar_one()


@pytest.fixture
def sign_in(gateway):
    """sign_in(client, email) -> GET /me as that customer: the account as
    atoloans-auth leaves it after sign-in, and its access token on every request."""

    def _sign_in(client, email):
        sign_out(client)
        account_id = client.portal.call(_signed_in_account, email)
        client.headers[TOKEN_HEADER] = make_token(account_id)
        resp = client.get("/me")
        assert resp.status_code == 200
        return resp

    return _sign_in
