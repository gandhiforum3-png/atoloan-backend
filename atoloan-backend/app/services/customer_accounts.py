"""
Customer account data shared by the customer portal (/me) and the admin API
(/customers): the editable profile, an account's own applications, and closing
an account.
"""
import logging

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services.applied_for import credit_band
from app.services.customer_auth import PROFILE_COLUMNS, normalize_email

logger = logging.getLogger(__name__)

_NAME_FIELDS = ("first_name", "last_name")
_ADDRESS_FIELDS = ("address", "city", "state", "zipcode")


class NameLocked(Exception):
    """A customer tried to change their name after a credit check."""


class ProfileUpdate(BaseModel):
    """Contact fields a customer (or an admin, for them) may change. Email is the
    sign-in identity and is not editable; unknown fields are ignored."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    first_name: str | None = Field(None, min_length=1, max_length=100)
    last_name: str | None = Field(None, min_length=1, max_length=100)
    phone_number: str | None = Field(None, pattern=r"^\d{10}$")
    address: str | None = Field(None, min_length=1, max_length=255)
    city: str | None = Field(None, min_length=1, max_length=100)
    state: str | None = Field(None, pattern=r"^[A-Z]{2}$")
    zipcode: str | None = Field(None, pattern=r"^\d{5}$")


_PROFILE_SELECT = ", ".join(PROFILE_COLUMNS)


async def get_profile(conn: AsyncConnection, email: str) -> dict | None:
    row = (
        await conn.execute(text(f"SELECT {_PROFILE_SELECT} FROM users WHERE email = :e"), {"e": normalize_email(email)})
    ).mappings().first()
    return dict(row) if row else None


def _person_key(first_name: str | None, last_name: str | None) -> tuple[str, str]:
    """Case- and spacing-insensitive, the same comparison atoloans-bank-finder makes."""
    return tuple(" ".join(str(n or "").split()).lower() for n in (first_name, last_name))


async def locked_name(conn: AsyncConnection, email: str) -> dict | None:
    """The name this account's credit checks are locked to: the person its first
    signed-in pull was for (atoloans-bank-finder refuses any other), or None
    before the first pull. Read from the pulls, not the editable profile, so it
    survives profile edits and closing and reopening the account."""
    row = (
        await conn.execute(
            text("SELECT first_name, last_name FROM loan_applications "
                 "WHERE customer_email = :e ORDER BY created_at, id LIMIT 1"),
            {"e": normalize_email(email)},
        )
    ).mappings().first()
    return dict(row) if row else None


async def with_name_lock(conn: AsyncConnection, profile: dict | None) -> dict | None:
    """The customer's profile plus `locked_name`, so the UI can fill the name on
    an application from it and not let it be edited."""
    if profile is None:
        return None
    return {**profile, "locked_name": await locked_name(conn, profile["email"])}


async def update_profile(
    conn: AsyncConnection, email: str, changes: ProfileUpdate, *, as_customer: bool = False
) -> tuple[dict, dict] | None:
    """(before, after) profile, or None when there's no such account.

    as_customer: the account holder editing their own profile. After their first
    credit check they can't change their name (NameLocked) — that goes through
    support, i.e. the admin API, which edits without this check. An address
    change is accepted (people move) but logged."""
    before = await get_profile(conn, email)
    if before is None:
        return None
    fields = changes.model_dump(exclude_unset=True, exclude_none=True)
    if not fields:
        return before, before
    lock = await locked_name(conn, email) if as_customer else None
    if lock:
        new_name = _person_key(fields.get("first_name", before["first_name"]), fields.get("last_name", before["last_name"]))
        # Resending the name already shown (profile or lock) is fine; anything else isn't
        if new_name not in (_person_key(before["first_name"], before["last_name"]),
                            _person_key(lock["first_name"], lock["last_name"])):
            raise NameLocked
        if any(name in fields and fields[name] != before[name] for name in _ADDRESS_FIELDS):
            account_id = await conn.scalar(text("SELECT id FROM users WHERE email = :e"), {"e": normalize_email(email)})
            logger.info("customer account id=%s changed its address after a credit check", account_id)
    # Column names come from the model's fixed field list, never from the client
    assignments = ", ".join(f"{name} = :{name}" for name in fields)
    after = (
        await conn.execute(
            text(f"UPDATE users SET {assignments}, last_modified_at = NOW() WHERE email = :e RETURNING {_PROFILE_SELECT}"),
            {**fields, "e": normalize_email(email)},
        )
    ).mappings().one()
    return before, dict(after)


async def list_customer_applications(
    conn: AsyncConnection, email: str, *, include_credit_bands: bool = False
) -> list[dict]:
    """The account's own pulls (run while signed in), newest first: offer, document
    status and what the customer applied for — never the credit score, tier, DTI
    ratio or the report's debt.

    The coarse credit-score and DTI bands come only with include_credit_bands
    (staff, via the admin API). A signed-in customer has proved they own an inbox,
    not that they are the person whose credit was pulled, so their own view
    doesn't get them until identity is verified (SSN last 4 / date of birth)."""
    rows = (
        await conn.execute(
            text("""
                SELECT id, created_at, bank_id, bank_name, interest_rate, term_in_months, program_name,
                       applied_for, dti_band, COALESCE(credit_score, prequal_score) AS score,
                       drivers_license_key IS NOT NULL AS has_drivers_license,
                       paycheck_key IS NOT NULL AS has_paycheck
                FROM loan_applications
                WHERE customer_email = :e
                ORDER BY created_at DESC, id DESC
                LIMIT 100
            """),
            {"e": normalize_email(email)},
        )
    ).mappings().all()
    apps = [
        {
            "id": row["id"],
            "created_at": row["created_at"],
            "status": "matched" if row["bank_id"] is not None else "in_review",
            "bank_name": row["bank_name"],
            "interest_rate": row["interest_rate"],
            "term_in_months": row["term_in_months"],
            "program_name": row["program_name"],
            "documents": {"drivers_license": row["has_drivers_license"], "paycheck": row["has_paycheck"]},
            "applied_for": row["applied_for"],
        }
        for row in rows
    ]
    if include_credit_bands:
        for app, row in zip(apps, rows):
            app["dti_band"] = row["dti_band"]
            app["credit_band"] = credit_band(row["score"])
    return apps


async def close_account(conn: AsyncConnection, email: str) -> bool:
    """Delete the account: profile, sessions (cascade) and any pending code.
    Applications and credit-pull records stay — they are the FCRA/ECOA audit trail."""
    email = normalize_email(email)
    await conn.execute(text("DELETE FROM customer_login_codes WHERE email = :e"), {"e": email})
    deleted = await conn.execute(text("DELETE FROM users WHERE email = :e"), {"e": email})
    return deleted.rowcount > 0
