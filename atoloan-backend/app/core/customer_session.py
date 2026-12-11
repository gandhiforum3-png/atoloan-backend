"""
Customer session cookie: resolve it per request, set it on sign-in, clear it
on sign-out. The cookie holds a random token; only its hash is stored.
"""
import logging

from atoloans_auth_client import AuthError, AuthUnavailable, TokenVerifier
from fastapi import Depends, HTTPException, Request, Response

from app.core.config import get_settings
from app.db import get_engine
from app.services.customer_auth import SESSION_TTL, resolve_account, resolve_session

logger = logging.getLogger(__name__)

CUSTOMER_COOKIE = "atoloan_customer_session"


_MODES = ("cookie", "both", "token")
_verifier: TokenVerifier | None = None


def token_verifier() -> TokenVerifier:
    global _verifier
    if _verifier is None:
        settings = get_settings()
        if not settings.auth_issuer:
            raise RuntimeError("AUTH_ISSUER must be set when AUTH_MODE is both or token")
        _verifier = TokenVerifier(issuer=settings.auth_issuer, audience=settings.auth_audience)
    return _verifier


def _gateway_token(request: Request) -> str | None:
    scheme, _, credentials = (request.headers.get("authorization") or "").partition(" ")
    if scheme.lower() == "bearer" and credentials.strip():
        return credentials.strip()
    return (request.headers.get("x-auth-request-access-token") or "").strip() or None


async def optional_customer(request: Request) -> dict | None:
    """The signed-in customer's profile, or None. See AUTH_MODE in config.py."""
    mode = get_settings().auth_mode
    if mode not in _MODES:
        raise RuntimeError(f"AUTH_MODE must be one of {_MODES}")
    if mode in ("both", "token"):
        access_token = _gateway_token(request)
        if access_token:
            try:
                principal = await token_verifier().verify(access_token)
            except AuthError as exc:
                logger.info("gateway token refused: %s", exc.reason)
                return None  # a bad token is never rescued by a cookie
            except AuthUnavailable as exc:
                raise HTTPException(status_code=503, detail="sign-in check unavailable") from exc
            if principal.typ != "customer":
                return None
            async with get_engine().connect() as conn:
                return await resolve_account(conn, principal.sub)
    if mode in ("cookie", "both"):
        token = request.cookies.get(CUSTOMER_COOKIE)
        if token:
            async with get_engine().connect() as conn:
                return await resolve_session(conn, token)
    return None


async def get_current_customer(customer: dict | None = Depends(optional_customer)) -> dict:
    if customer is None:
        raise HTTPException(status_code=401, detail="sign in required")
    return customer


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=CUSTOMER_COOKIE,
        value=token,
        max_age=int(SESSION_TTL.total_seconds()),
        path="/",
        httponly=True,
        secure=get_settings().customer_cookie_secure,
        samesite="lax",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=CUSTOMER_COOKIE, path="/", httponly=True, secure=get_settings().customer_cookie_secure, samesite="lax"
    )
