"""
Client for the atoloans-rate-sheets service, which owns rate sheet parsing
(PDF → Claude → CreditUnionRateSheet) and ingestion (rate sheet → bank_info,
rate_policy_items, loan_program_items).

atoloan-backend keeps /ratesheetuploader and /update only as pass-throughs so
existing callers (dealer-hub-backend) don't have to change.
"""
import logging

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class RateSheetServiceUnavailableError(Exception):
    pass


async def forward(path: str, body: bytes, content_type: str) -> tuple[int, dict]:
    """POST the caller's body unchanged to the rate sheet service; return (status, json)."""
    settings = get_settings()
    url = f"{settings.rate_sheet_service_url.rstrip('/')}{path}"
    try:
        async with httpx.AsyncClient(timeout=settings.rate_sheet_service_timeout) as client:
            response = await client.post(
                url,
                content=body,
                headers={"Content-Type": content_type, "X-Service-Token": settings.token_for_rate_sheets},
            )
    except httpx.HTTPError as exc:
        logger.exception("rate sheet service request to %s failed", path)
        raise RateSheetServiceUnavailableError(str(exc)) from exc

    try:
        payload = response.json()
    except ValueError as exc:
        logger.error("rate sheet service returned non-JSON (%s) for %s", response.status_code, path)
        raise RateSheetServiceUnavailableError("invalid response") from exc
    if response.status_code == 401:
        # Our own credentials were refused — a deployment problem, not the caller's
        logger.error("rate sheet service rejected atoloan-backend's service token")
        raise RateSheetServiceUnavailableError("unauthorized")
    return response.status_code, payload
