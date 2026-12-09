"""
Zip code lookup for the applicant forms (public). /findback moved to the
atoloans-bank-finder service.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.dependencies import get_conn

router = APIRouter(tags=["zipcode"])


@router.post("/validate-zipcode")
async def validate_zipcode(
    request: Request,
    conn: AsyncConnection = Depends(get_conn),
) -> dict:
    payload = await request.json()
    zipcode = payload.get("zipcode") if isinstance(payload, dict) else None
    if not zipcode:
        raise HTTPException(status_code=400, detail="zipcode is required")

    # city and state let the applicant's contact form fill itself in
    result = await conn.execute(
        text("SELECT city, state FROM zipcode WHERE zipcode = :zipcode LIMIT 1"),
        {"zipcode": str(zipcode)},
    )
    row = result.first()
    return {
        "zipcode": str(zipcode),
        "valid": row is not None,
        "city": row[0] if row else None,
        "state": row[1] if row else None,
    }
