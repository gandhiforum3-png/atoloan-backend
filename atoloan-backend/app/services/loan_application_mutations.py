"""
user_id derivation shared with the migrations backfill. Saving /findback results
(users + loan_applications rows) moved to the atoloans-bank-finder service, which
derives user_id the same way.
"""
import hashlib


def user_id_from_email(email: str) -> int:
    """
    Deterministic numeric id derived from the email — same email always
    produces the same user_id, so it can be used to tie a user's records
    together (and as a stable dedup key) without a lookup. Not a security
    hash: emails aren't secret, this is purely an identifier.

    First 15 hex digits of SHA-256(lowercased, trimmed email) as an int —
    fits comfortably inside a signed 64-bit BIGINT (max ~9.2e18 vs this
    value's max ~1.15e18).
    """
    digest = hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()
    return int(digest[:15], 16)
