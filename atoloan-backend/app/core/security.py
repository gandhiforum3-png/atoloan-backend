"""
Service-to-service auth (auth plan step 4): calls from other services carry a
5-minute access token that Hydra issued to the calling service (client
credentials), for this service's audience ("atoloans-api") and only the scopes
the call needs. Checked with atoloans-auth-client: a person's token never passes
for a service token (no typ, sub == client_id).

Caller here: dealer-hub-backend (client "dealer-hub"). When it acts for a dealer
it also forwards the dealer's own access token in X-Dealer-Access-Token; that
token is the only source of dealer_id and of the admin role.

| Routes | Scope | Dealer token |
|---|---|---|
| GET /credit-unions | creditunions:read | any dealer |
| GET /credit-unions/{id}/ratesheet | creditunions:read | admin |
| DELETE /credit-unions/{id}, POST /credit-unions/{id}/approval | creditunions:write | admin |
| POST /ratesheetuploader, POST /update | ratesheets:upload | any dealer |
| GET /dealers/{dealer_id}/loan-applications[/summary] | loanapplications:read | that dealer (or an admin) |
| GET /loan-applications[/summary] | loanapplications:read | admin |
| /customers/* | customers:admin | admin |
| POST /users | users:write | — |

Without AUTH_ISSUER these routes answer 503: nothing can be checked.
"""
import logging
from functools import lru_cache

from atoloans_auth_client import Principal, TokenVerifier
from atoloans_auth_client.fastapi import ActingDealer, Authenticated
from fastapi import Depends, HTTPException, Request

from app.core.config import get_settings

logger = logging.getLogger(__name__)

AUDIENCE = "atoloans-api"
DEALER_AUDIENCE = "atoloans-dealer-api"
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


def acting_dealer(*roles: str):
    """Route dependency: the dealer dealer-hub acts for, from their own access token in
    X-Dealer-Access-Token (401 if missing or invalid, 403 without `roles`)."""
    role_set = frozenset(roles)

    async def dependency(request: Request) -> Principal:
        dealer = await ActingDealer(verifier(DEALER_AUDIENCE), roles=role_set)(request)
        logger.info("acting for dealer %s%s", dealer.dealer_id, " (admin)" if "admin" in dealer.roles else "")
        return dealer

    return dependency


async def own_dealer_id(dealer_id: str, dealer: Principal = Depends(acting_dealer())) -> str:
    """For /dealers/{dealer_id}/...: the path must name the dealer in the token
    (an admin may name any dealer). 403 otherwise."""
    if dealer_id != dealer.dealer_id and "admin" not in dealer.roles:
        logger.warning("dealer %s asked for dealer %s's data", dealer.dealer_id, dealer_id)
        raise HTTPException(status_code=403, detail="not allowed")
    return dealer_id
