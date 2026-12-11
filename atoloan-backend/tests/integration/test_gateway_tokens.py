"""
Customer routes take only the access token from atoloans-auth (through the gateway),
against the real database; tokens signed with a local ES256 key, JWKS from a fake issuer.
"""
import uuid

import pytest
from atoloans_auth_client import TokenVerifier
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.core.customer_session as customer_session
import app.db as db
from app.core.config import get_settings
from app.main import app
from tests.integration.conftest import TEST_ISSUER, TOKEN_HEADER, db_available, jwks_transport, make_token

_REAL_TOKEN_VERIFIER = customer_session.token_verifier

pytestmark = [pytest.mark.skipif(not db_available(), reason="local Postgres not reachable"), pytest.mark.anonymous_customer]


@pytest.fixture(autouse=True)
def _gateway(gateway):
    pass


@pytest.fixture(scope="module")
def client():
    db._engine = None
    with TestClient(app) as c:
        yield c
    db._engine = None


@pytest.fixture
def account(client):
    email = f"gw-{uuid.uuid4().hex[:10]}@example.com"

    async def create():
        async with db.get_engine().begin() as conn:
            return await conn.scalar(text("INSERT INTO users (email, first_name, last_name, last_login_at) "
                                          "VALUES (:e, 'Gate', 'Way', NOW()) RETURNING id"), {"e": email})

    async def drop():
        async with db.get_engine().begin() as conn:
            await conn.execute(text("DELETE FROM users WHERE email = :e"), {"e": email})

    account_id = client.portal.call(create)
    yield {"id": account_id, "email": email}
    client.portal.call(drop)


def _me(client, **headers):
    client.cookies.clear()
    return client.get("/me", headers=headers)


def test_gateway_header_signs_the_customer_in(client, account):
    resp = _me(client, **{TOKEN_HEADER: make_token(account["id"])})
    assert resp.status_code == 200 and resp.json()["email"] == account["email"]


def test_bearer_header_works_too(client, account):
    assert _me(client, Authorization=f"Bearer {make_token(account['id'])}").status_code == 200


def test_no_token_is_401(client):
    assert _me(client).status_code == 401


def test_the_old_session_cookie_is_ignored(client, account):
    client.cookies.set("atoloan_customer_session", "a-session-from-before-the-gateway")
    assert client.get("/me").status_code == 401
    client.cookies.clear()


@pytest.mark.parametrize("bad", [
    lambda a: make_token(a["id"], typ="dealer"),                       # a dealer token
    lambda a: make_token(a["id"], aud=("atoloans-dealer-api",)),       # for the dealer API
    lambda a: make_token(a["id"], key=ec.generate_private_key(ec.SECP256R1())),  # forged
    lambda a: make_token(a["id"], exp_in=-120),                        # expired
    lambda a: make_token(999999999),                                   # no such account
    lambda a: "not-a-token",
])
def test_bad_tokens_are_401(client, account, bad):
    assert _me(client, **{TOKEN_HEADER: bad(account)}).status_code == 401


def test_disabled_account_is_401(client, account):
    async def disable():
        async with db.get_engine().begin() as conn:
            await conn.execute(text("UPDATE users SET status = 'disabled' WHERE id = :i"), {"i": account["id"]})
    client.portal.call(disable)
    assert _me(client, **{TOKEN_HEADER: make_token(account["id"])}).status_code == 401


def test_jwks_down_is_503_not_401(client, account, monkeypatch):
    fresh = TokenVerifier(issuer=TEST_ISSUER, audience="atoloans-api", transport=jwks_transport({"down": True}))
    monkeypatch.setattr(customer_session, "token_verifier", lambda: fresh)
    assert _me(client, **{TOKEN_HEADER: make_token(account["id"])}).status_code == 503


def test_no_issuer_configured_is_503(client, account, monkeypatch):
    monkeypatch.setattr(get_settings(), "auth_issuer", "")
    monkeypatch.setattr(customer_session, "_verifier", None)
    monkeypatch.setattr(customer_session, "token_verifier", _REAL_TOKEN_VERIFIER)  # not the fixture's fake
    assert _me(client, **{TOKEN_HEADER: make_token(account["id"])}).status_code == 503
