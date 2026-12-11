import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest


class FakeTokenSource:
    """Stands in for Hydra's token endpoint on calls this service makes."""

    def __init__(self):
        self.asked, self.forgotten, self.error = [], [], None

    async def headers(self, audience, scopes):
        self.asked.append((audience, tuple(scopes)))
        if self.error is not None:
            raise self.error
        return {"Authorization": f"Bearer svc:{audience}:{' '.join(sorted(scopes))}"}

    def forget(self, audience, scopes):
        self.forgotten.append((audience, tuple(scopes)))


@pytest.fixture(autouse=True)
def service_auth(monkeypatch):
    """Service tokens (auth plan step 4): incoming ones checked against the test
    issuer's keys (tests/tokens.py), outgoing ones from a fake token source."""
    from atoloans_auth_client import TokenVerifier

    from app.core import security
    from app.core.config import get_settings
    from app.integrations import rate_sheet_service
    from tests.tokens import ISSUER, jwks_transport

    monkeypatch.setattr(get_settings(), "auth_issuer", ISSUER)
    monkeypatch.setattr(get_settings(), "auth_jwks_url", "")
    verifiers = {}

    def verifier_for(issuer, audience, jwks_url):
        if (issuer, audience) not in verifiers:
            verifiers[(issuer, audience)] = TokenVerifier(issuer=issuer, audience=audience, transport=jwks_transport())
        return verifiers[(issuer, audience)]

    monkeypatch.setattr(security, "_verifier_for", verifier_for)
    source = FakeTokenSource()
    monkeypatch.setattr(rate_sheet_service, "token_source", lambda: source)
    return source


TEST_CUSTOMER = {
    "email": "jane@example.com", "first_name": "Jane", "last_name": "Doe", "phone_number": None,
    "address": None, "city": None, "state": None, "zipcode": None,
}


@pytest.fixture(autouse=True)
def _signed_in_customer(request):
    """Customer routes need a session: unit tests run as TEST_CUSTOMER unless
    marked @pytest.mark.anonymous_customer (no session at all)."""
    if request.node.get_closest_marker("anonymous_customer"):
        yield
        return
    from app.core.customer_session import optional_customer
    from app.main import app

    app.dependency_overrides[optional_customer] = lambda: dict(TEST_CUSTOMER)
    yield
    app.dependency_overrides.pop(optional_customer, None)
