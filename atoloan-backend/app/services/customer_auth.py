"""
Customer accounts as the access token names them. Sign-in itself (emailed codes,
customer_login_codes) belongs to atoloans-auth; this service only reads the account.
"""
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

PROFILE_COLUMNS = ("email", "first_name", "last_name", "phone_number", "address", "city", "state", "zipcode")


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def resolve_account(conn: AsyncConnection, account_id: str) -> dict | None:
    """The profile for an access token's subject (users.id), or None: unknown,
    never signed in (atoloans-auth sets last_login_at), or not active."""
    if not account_id.isdigit():
        return None
    row = (
        await conn.execute(
            text(f"""
                SELECT {", ".join(PROFILE_COLUMNS)} FROM users
                WHERE id = :i AND status = 'active' AND last_login_at IS NOT NULL
            """),
            {"i": int(account_id)},
        )
    ).mappings().first()
    return dict(row) if row else None
