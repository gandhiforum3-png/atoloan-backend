"""
Credit union read, approval and delete endpoints. Creating and updating
lenders from rate sheets is the atoloans-rate-sheets service's job (see
rate_sheets.py for the /update pass-through).
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.dependencies import get_conn
from app.core.security import acting_dealer_or_staff, acting_staff, require_service
from app.services.credit_unions import (
    delete_credit_union_and_related,
    get_all_credit_unions,
    get_bank_info,
    get_loan_programs,
    get_rate_policy,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/credit-unions", tags=["credit-unions"])

# Dealers (their bank network) and staff (lender review) both list credit unions; only
# staff see a full rate sheet or approve and delete (auth plan step 5c)
_READ = [Depends(require_service("creditunions:read")), Depends(acting_dealer_or_staff)]
_READ_ADMIN = [Depends(require_service("creditunions:read")), Depends(acting_staff)]
_WRITE_ADMIN = [Depends(require_service("creditunions:write")), Depends(acting_staff)]


@router.get("", dependencies=_READ)
async def list_credit_unions(conn: AsyncConnection = Depends(get_conn)) -> dict:
    """Return all credit unions (id + name)."""
    credit_unions = await get_all_credit_unions(conn)
    return {"status": "success", "credit_unions": credit_unions, "count": len(credit_unions)}


@router.get("/{bank_id}/ratesheet", dependencies=_READ_ADMIN)
async def get_ratesheet(bank_id: int, conn: AsyncConnection = Depends(get_conn)) -> dict:
    """Return a complete rate sheet for a single credit union."""
    bank_info_data = await get_bank_info(conn, bank_id)
    if not bank_info_data:
        raise HTTPException(status_code=404, detail=f"Credit union {bank_id} not found")

    rate_policy_data = await get_rate_policy(conn, bank_id)
    loan_programs_data = await get_loan_programs(conn, bank_id)

    return {
        "bank_id": bank_id,
        "credit_union_info": bank_info_data["credit_union_info"],
        "rate_policy": rate_policy_data,
        "loan_programs": loan_programs_data,
        "guidelines": bank_info_data["guidelines"],
        "special_programs": bank_info_data["special_programs"],
        "participation_and_funding": bank_info_data["participation_and_funding"],
        "additional_details": bank_info_data["additional_details"],
    }


@router.delete("/{bank_id}", dependencies=_WRITE_ADMIN)
async def delete_credit_union(bank_id: int, conn: AsyncConnection = Depends(get_conn)) -> dict:
    """Delete a credit union and all its related data."""
    try:
        deleted = await delete_credit_union_and_related(conn, bank_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to delete credit union %s", bank_id)
        raise HTTPException(status_code=500, detail="failed to delete credit union") from exc

    return {
        "status": "success",
        "message": f"Credit union '{deleted['bank_name']}' deleted successfully",
        "deleted": deleted,
    }


@router.post("/{bank_id}/approval", dependencies=_WRITE_ADMIN)
async def set_approval(bank_id: int, request: Request, conn: AsyncConnection = Depends(get_conn)) -> dict:
    """Approve (or send back to pending) a lender. Only approved lenders are
    offered to customers by the bank finder."""
    payload = await request.json()
    status = payload.get("status") if isinstance(payload, dict) else None
    if status not in ("approved", "pending"):
        raise HTTPException(status_code=400, detail="status must be 'approved' or 'pending'")
    row = (
        await conn.execute(
            text("UPDATE bank_info SET approval_status = :status WHERE bank_id = :bank_id RETURNING name"),
            {"status": status, "bank_id": bank_id},
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Credit union {bank_id} not found")
    logger.info("bank_id=%s approval_status -> %s", bank_id, status)
    return {"bank_id": bank_id, "name": row[0], "approval_status": status}
