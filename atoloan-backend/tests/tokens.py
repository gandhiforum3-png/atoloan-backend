"""
Access tokens as Hydra issues them, for tests: signed with a fixed local ES256 key
(fixed, not random: a conftest can be loaded twice, and both copies must agree),
verified against a fake issuer's JWKS.

- service_token(): what a service gets with client credentials (no typ, sub == client_id)
- dealer_token(): a dealer's own access token (audience atoloans-dealer-api)
- staff_token(): an Atoloan staff member's own token (audience atoloans-admin-api, step 5c)
- as_dealer_hub(): the headers dealer-hub sends when acting for a dealer
- as_staff(): the headers dealer-hub sends when acting for a staff member (its /admin routes)
"""
import json
import time
import uuid

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec

ISSUER = "https://auth.atoloans.test"
_KEY = ec.derive_private_key(0x5E41_CE_70_4E5, ec.SECP256R1())
_JWK = {**json.loads(jwt.algorithms.ECAlgorithm.to_jwk(_KEY.public_key())), "kid": "svc", "alg": "ES256", "use": "sig"}


def jwks_transport() -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(200, json={"keys": [_JWK]}))


def _sign(claims: dict, key=None) -> str:
    now = int(time.time())
    base = {"iss": ISSUER, "iat": now, "nbf": now, "exp": now + 300, "jti": uuid.uuid4().hex}
    payload = {k: v for k, v in {**base, **claims}.items() if v is not None}
    return jwt.encode(payload, key or _KEY, algorithm="ES256", headers={"kid": "svc"})


def service_token(*scopes: str, client: str = "dealer-hub", aud: str = "atoloans-api", **overrides) -> str:
    return _sign({"aud": [aud], "sub": client, "client_id": client, "scp": list(scopes), **overrides})


def dealer_token(dealer_id: str = "DLR-000004", roles=("dealer",), aud: str = "atoloans-dealer-api", **overrides) -> str:
    return _sign({"aud": [aud], "sub": dealer_id, "client_id": "dealer-web", "typ": "dealer", "dealer_id": dealer_id,
                  "roles": list(roles), "scp": ["openid", "email"], "email": "dealer@example.com", **overrides})


def staff_token(staff_id: str = "STF-000001", roles=("staff",), aud: str = "atoloans-admin-api", typ="staff", **overrides) -> str:
    return _sign({"aud": [aud], "sub": staff_id, "client_id": "staff-web", "typ": typ, "roles": list(roles),
                  "scp": ["openid", "email"], "email": "staff@atoloan.test", **overrides})


def as_dealer_hub(*scopes: str, dealer_id: str = "DLR-000004", roles=("dealer",)) -> dict[str, str]:
    return {"Authorization": f"Bearer {service_token(*scopes)}",
            "X-Dealer-Access-Token": dealer_token(dealer_id, roles=roles)}


def as_staff(*scopes: str, staff_id: str = "STF-000001") -> dict[str, str]:
    return {"Authorization": f"Bearer {service_token(*scopes)}", "X-Staff-Access-Token": staff_token(staff_id)}
