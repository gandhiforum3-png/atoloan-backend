"""
The signed-in customer: their access token from atoloans-auth (Hydra), passed by the
gateway (oauth2-proxy) as X-Auth-Request-Access-Token, or sent as Authorization: Bearer.
The account is re-read on every request, so a disabled or closed account is refused at once.
"""
import logging

from atoloans_auth_client import AuthError, AuthUnavailable, TokenVerifier
from fastapi import Depends, HTTPException, Request

from app.core.config import get_settings
from app.db import get_engine
from app.services.customer_auth import resolve_account

logger = logging.getLogger(__name__)

_verifier: TokenVerifier | None = None


def token_verifier() -> TokenVerifier:
    global _verifier
    if _verifier is None:
        settings = get_settings()
        if not settings.auth_issuer:
            logger.error("AUTH_ISSUER is not set: customer sign-in is unavailable")
            raise HTTPException(status_code=503, detail="sign-in check unavailable")
        _verifier = TokenVerifier(issuer=settings.auth_issuer, audience=settings.auth_audience,
                                  jwks_url=settings.auth_jwks_url or None)
    return _verifier


def _access_token(request: Request) -> str | None:
    scheme, _, credentials = (request.headers.get("authorization") or "").partition(" ")
    if scheme.lower() == "bearer" and credentials.strip():
        return credentials.strip()
    return (request.headers.get("x-auth-request-access-token") or "").strip() or None


async def optional_customer(request: Request) -> dict | None:
    """The signed-in customer's profile, or None (no token, a bad one, or an
    account that is unknown, disabled or closed)."""
    access_token = _access_token(request)
    if not access_token:
        return None
    try:
        principal = await token_verifier().verify(access_token)
    except AuthError as exc:
        logger.info("access token refused: %s", exc.reason)
        return None
    except AuthUnavailable as exc:
        raise HTTPException(status_code=503, detail="sign-in check unavailable") from exc
    if principal.typ != "customer":
        return None
    async with get_engine().connect() as conn:
        return await resolve_account(conn, principal.sub)


async def get_current_customer(customer: dict | None = Depends(optional_customer)) -> dict:
    if customer is None:
        raise HTTPException(status_code=401, detail="sign in required")
    return customer
