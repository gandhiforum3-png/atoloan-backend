import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest


TEST_SERVICE_TOKEN = "test-service-token"


@pytest.fixture(autouse=True)
def _service_token(monkeypatch):
    """Known X-Service-Token for the routes that require one."""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "service_token", TEST_SERVICE_TOKEN)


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
