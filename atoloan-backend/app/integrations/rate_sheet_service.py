"""
Client for the atoloans-rate-sheets service, which owns rate sheet parsing
(PDF → Claude → CreditUnionRateSheet) and ingestion (rate sheet → bank_info,
rate_policy_items, loan_program_items).

atoloan-backend keeps /ratesheetuploader and /update only as pass-throughs so
existing callers (dealer-hub-backend) don't have to change.
"""
import logging
from functools import lru_cache

import httpx
from atoloans_auth_client import ServiceTokenError, ServiceTokenSource

from app.core.config import get_settings

logger = logging.getLogger(__name__)

AUDIENCE = "atoloans-rate-sheets"
# Each call asks for only the scope it needs
SCOPES = {"/rate-sheets/parse": "ratesheets:parse", "/rate-sheets/ingest": "ratesheets:ingest"}


class RateSheetServiceUnavailableError(Exception):
    pass


@lru_cache
def _source_for(issuer: str, client_id: str, client_secret: str, token_url: str) -> ServiceTokenSource:
    return ServiceTokenSource(issuer=issuer, client_id=client_id, client_secret=client_secret, token_url=token_url or None)


def token_source() -> ServiceTokenSource:
    """This service as a Hydra client; ValueError if AUTH_ISSUER or AUTH_CLIENT_SECRET is unset."""
    s = get_settings()
    return _source_for(s.auth_issuer, s.auth_client_id, s.auth_client_secret, s.auth_token_url)


async def forward(path: str, body: bytes, content_type: str) -> tuple[int, dict]:
    """POST the caller's body unchanged to the rate sheet service; return (status, json)."""
    settings = get_settings()
    url = f"{settings.rate_sheet_service_url.rstrip('/')}{path}"
    scopes = [SCOPES[path]]
    try:
        auth = await token_source().headers(AUDIENCE, scopes)
    except (ServiceTokenError, ValueError) as exc:  # Hydra refused us, or our client isn't configured
        logger.error("no service token for the rate sheet service: %s", exc)
        raise RateSheetServiceUnavailableError("no service token") from exc
    try:
        async with httpx.AsyncClient(timeout=settings.rate_sheet_service_timeout) as client:
            response = await client.post(url, content=body, headers={"Content-Type": content_type, **auth})
    except httpx.HTTPError as exc:
        logger.exception("rate sheet service request to %s failed", path)
        raise RateSheetServiceUnavailableError(str(exc)) from exc

    try:
        payload = response.json()
    except ValueError as exc:
        logger.error("rate sheet service returned non-JSON (%s) for %s", response.status_code, path)
        raise RateSheetServiceUnavailableError("invalid response") from exc
    if response.status_code in (401, 403):
        # Our own token was refused — a deployment problem, not the caller's. Drop it,
        # so the next call fetches a fresh one.
        logger.error("rate sheet service refused atoloan-backend's service token (%s)", response.status_code)
        token_source().forget(AUDIENCE, scopes)
        raise RateSheetServiceUnavailableError("unauthorized")
    return response.status_code, payload
