"""
Customer routes with the gateway's access token (auth plan step 3), against the
real database; tokens signed with a local ES256 key, JWKS served by a fake issuer.
"""
import json
import time
import uuid

import httpx
import jwt
import pytest
from atoloans_auth_client import TokenVerifier
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.core.customer_session as customer_session
import app.db as db
from app.core.config import get_settings
from app.main import app
from tests.integration.conftest import db_available

pytestmark = [pytest.mark.skipif(not db_available(), reason="local Postgres not reachable"), pytest.mark.anonymous_customer]

ISSUER = "https://auth.atoloans.test"
KEY = ec.generate_private_key(ec.SECP256R1())


def _jwks_transport(state):
    def handler(request):
        if state.get("down"):
            return httpx.Response(503)
        jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(KEY.public_key()))
        return httpx.Response(200, json={"keys": [{**jwk, "kid": "k1", "alg": "ES256", "use": "sig"}]})
    return httpx.MockTransport(handler)


def _token(sub, typ="customer", aud=("atoloans-api",), key=KEY, exp_in=300):
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": list(aud), "sub": str(sub), "client_id": "customer-web", "iat": now, "nbf": now,
              "exp": now + exp_in, "jti": uuid.uuid4().hex, "scp": ["openid", "email"], "typ": typ}
    return jwt.encode(claims, key, algorithm="ES256", headers={"kid": "k1"})


@pytest.fixture
def jwks_state():
    return {}


@pytest.fixture(autouse=True)
def gateway(monkeypatch, jwks_state):
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_mode", "both")
    monkeypatch.setattr(settings, "auth_issuer", ISSUER)
    verifier = TokenVerifier(issuer=ISSUER, audience="atoloans-api", transport=_jwks_transport(jwks_state))
    monkeypatch.setattr(customer_session, "token_verifier", lambda: verifier)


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
    resp = _me(client, **{"X-Auth-Request-Access-Token": _token(account["id"])})
    assert resp.status_code == 200 and resp.json()["email"] == account["email"]


def test_bearer_header_works_too(client, account):
    assert _me(client, Authorization=f"Bearer {_token(account['id'])}").status_code == 200


@pytest.mark.parametrize("bad", [
    lambda a: _token(a["id"], typ="dealer"),                       # a dealer token
    lambda a: _token(a["id"], aud=("atoloans-dealer-api",)),       # for the dealer API
    lambda a: _token(a["id"], key=ec.generate_private_key(ec.SECP256R1())),  # forged
    lambda a: _token(a["id"], exp_in=-120),                        # expired
    lambda a: _token(999999999),                                   # no such account
    lambda a: "not-a-token",
])
def test_bad_tokens_are_401(client, account, bad):
    assert _me(client, **{"X-Auth-Request-Access-Token": bad(account)}).status_code == 401


def test_disabled_account_is_401(client, account):
    async def disable():
        async with db.get_engine().begin() as conn:
            await conn.execute(text("UPDATE users SET status = 'disabled' WHERE id = :i"), {"i": account["id"]})
    client.portal.call(disable)
    assert _me(client, **{"X-Auth-Request-Access-Token": _token(account["id"])}).status_code == 401


def test_jwks_down_is_503_not_401(client, account, jwks_state, monkeypatch):
    jwks_state["down"] = True
    fresh = TokenVerifier(issuer=ISSUER, audience="atoloans-api", transport=_jwks_transport(jwks_state))
    monkeypatch.setattr(customer_session, "token_verifier", lambda: fresh)
    assert _me(client, **{"X-Auth-Request-Access-Token": _token(account["id"])}).status_code == 503


def test_token_mode_ignores_the_cookie(client, account, sign_in, monkeypatch):
    sign_in(client, account["email"])  # a real cookie session
    monkeypatch.setattr(get_settings(), "auth_mode", "token")
    assert client.get("/me").status_code == 401


def test_both_mode_still_takes_the_cookie(client, account, sign_in):
    sign_in(client, account["email"])
    assert client.get("/me").json()["email"] == account["email"]


def test_cookie_mode_ignores_tokens(client, account, monkeypatch):
    monkeypatch.setattr(get_settings(), "auth_mode", "cookie")
    assert _me(client, **{"X-Auth-Request-Access-Token": _token(account["id"])}).status_code == 401


def test_a_bad_token_is_not_rescued_by_a_cookie(client, account, sign_in):
    sign_in(client, account["email"])
    resp = client.get("/me", headers={"X-Auth-Request-Access-Token": _token(account["id"], typ="dealer")})
    assert resp.status_code == 401
