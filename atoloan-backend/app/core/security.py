"""
Service-to-service auth (auth plan step 4): calls from other services carry a
5-minute access token that Hydra issued to the calling service (client
credentials), for this service's audience ("atoloans-api") and only the scopes
the call needs. Checked with atoloans-auth-client: a person's token never passes
for a service token (no typ, sub == client_id).

Caller here: dealer-hub-backend (client "dealer-hub"). It also forwards the
person it acts for: a dealer's own access token in X-Dealer-Access-Token (the only
source of dealer_id), or, on its /admin routes, an Atoloan staff member's in
X-Staff-Access-Token (auth plan step 5c: typ staff, audience atoloans-admin-api).
The old "admin" dealer role grants nothing.

| Routes | Scope | Acting for |
|---|---|---|
| GET /credit-unions | creditunions:read | a dealer or staff |
| GET /credit-unions/{id}/ratesheet | creditunions:read | staff |
| DELETE /credit-unions/{id}, POST /credit-unions/{id}/approval | creditunions:write | staff |
| POST /ratesheetuploader, POST /update | ratesheets:upload | a dealer |
| GET /dealers/{dealer_id}/loan-applications[/summary] | loanapplications:read | that dealer |
| GET /loan-applications[/summary] | loanapplications:read | staff |
| /customers/* | customers:admin | staff |
| POST /users | users:write | — |

Without AUTH_ISSUER these routes answer 503: nothing can be checked.
"""
import logging
from functools import lru_cache

from atoloans_auth_client import Principal, TokenVerifier
from atoloans_auth_client.fastapi import STAFF_HEADER, ActingDealer, ActingStaff, Authenticated
from fastapi import Depends, HTTPException, Request

from app.core.config import get_settings

logger = logging.getLogger(__name__)

AUDIENCE = "atoloans-api"
DEALER_AUDIENCE = "atoloans-dealer-api"
STAFF_AUDIENCE = "atoloans-admin-api"
DEALER_HUB = "dealer-hub"


@lru_cache
def _verifier_for(issuer: str, audience: str, jwks_url: str) -> TokenVerifier:
    return TokenVerifier(issuer=issuer, audience=audience, jwks_url=jwks_url or None)


def verifier(audience: str) -> TokenVerifier:
    settings = get_settings()
    if not settings.auth_issuer:
        logger.error("AUTH_ISSUER is not set: service calls can't be checked")
        raise HTTPException(status_code=503, detail="sign-in check unavailable")
    return _verifier_for(settings.auth_issuer, audience, settings.auth_jwks_url)


def require_service(*scopes: str, clients: tuple[str, ...] = (DEALER_HUB,)):
    """Route dependency: a service token from one of `clients` carrying `scopes`
    (401 / 403 / 503 otherwise). Returns the caller's Principal."""
    scope_set, client_set = frozenset(scopes), frozenset(clients)

    async def dependency(request: Request) -> Principal:
        caller = await Authenticated(verifier(AUDIENCE), service=True, scopes=scope_set, clients=client_set)(request)
        logger.info("service call from %s: %s %s", caller.client_id, request.method, request.url.path)
        return caller

    return dependency


async def acting_dealer(request: Request) -> Principal:
    """Route dependency: the dealer dealer-hub acts for, from their own access token in
    X-Dealer-Access-Token (401 if missing or invalid)."""
    dealer = await ActingDealer(verifier(DEALER_AUDIENCE))(request)
    logger.info("acting for dealer %s", dealer.dealer_id)
    return dealer


async def acting_staff(request: Request) -> Principal:
    """Route dependency: the Atoloan staff member dealer-hub acts for on its /admin
    routes, from their own access token in X-Staff-Access-Token (401 if missing or
    invalid, or a dealer's token of any role)."""
    staff = await ActingStaff(verifier(STAFF_AUDIENCE))(request)
    logger.info("acting for staff member %s", staff.sub)
    return staff


async def acting_dealer_or_staff(request: Request) -> Principal:
    """Either one, for routes both use: a staff token when one is sent, else a dealer's."""
    if request.headers.get(STAFF_HEADER):
        return await acting_staff(request)
    return await acting_dealer(request)


async def own_dealer_id(dealer_id: str, dealer: Principal = Depends(acting_dealer)) -> str:
    """For /dealers/{dealer_id}/...: the path must name the dealer in the token. 403
    otherwise. Staff see every dealer's applications through /loan-applications."""
    if dealer_id != dealer.dealer_id:
        logger.warning("dealer %s asked for dealer %s's data", dealer.dealer_id, dealer_id)
        raise HTTPException(status_code=403, detail="not allowed")
    return dealer_id
