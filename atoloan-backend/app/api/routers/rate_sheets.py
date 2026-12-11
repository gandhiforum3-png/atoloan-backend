"""
Rate sheet upload (/ratesheetuploader) and save (/update).

Both are pass-throughs to the atoloans-rate-sheets service, which owns the
parsing and ingestion pipeline. Request and response shapes are unchanged.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from app.core.security import acting_dealer, require_service
from app.integrations.rate_sheet_service import RateSheetServiceUnavailableError, forward

logger = logging.getLogger(__name__)

# Any signed-in dealer may submit a rate sheet; the lender stays pending until an admin approves it
router = APIRouter(tags=["rate-sheets"], dependencies=[Depends(require_service("ratesheets:upload")), Depends(acting_dealer())])

# One 20 MB rate sheet plus multipart overhead; the service enforces the per-file limit
MAX_UPLOAD_BYTES = 21 * 1024 * 1024


async def _forward(path: str, request: Request) -> JSONResponse:
    body = await request.body()
    if len(body) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="rate sheet exceeds 20 MB")
    try:
        status, payload = await forward(path, body, request.headers.get("content-type", ""))
    except RateSheetServiceUnavailableError as exc:
        raise HTTPException(status_code=502, detail="rate sheet service is currently unavailable") from exc
    return JSONResponse(payload, status_code=status)


@router.post("/ratesheetuploader")
async def ratesheetuploader(request: Request):
    """Parse uploaded rate sheet PDFs → {"status", "fields", "files": [{filename, parse_error, rate_sheet}]}."""
    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" not in content_type and "application/x-www-form-urlencoded" not in content_type:
        # Raw body path — nothing to parse
        await request.body()
        return {"status": "ok"}
    return await _forward("/rate-sheets/parse", request)


@router.post("/update")
async def update_rate_sheet(request: Request):
    """Upsert a full rate sheet → {"status", "bank_id", "rate_policy_items_count", "loan_program_items_count"}."""
    return await _forward("/rate-sheets/ingest", request)
