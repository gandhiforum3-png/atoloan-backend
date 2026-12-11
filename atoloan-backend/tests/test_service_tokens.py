"""
Per-caller service tokens (auth plan step 1): dealer-hub-backend has its own
token here, the backend has its own token for atoloans-rate-sheets, and the old
shared SERVICE_TOKEN keeps working, with a warning, until it's switched off.
"""
import logging

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from tests.test_rate_sheets import PDF, service  # noqa: F401  (fixture)

DEALER_HUB_TOKEN = "dealer-hub-own-token"


@pytest.fixture
def dealer_hub_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "token_from_dealer_hub", DEALER_HUB_TOKEN)


def _credit_unions(token):
    return TestClient(app).get("/credit-unions", headers={"X-Service-Token": token})


def test_dealer_hub_token_is_accepted_and_logged(dealer_hub_token, caplog):
    with caplog.at_level(logging.INFO, logger="app.core.security"):
        resp = TestClient(app).post("/ratesheetuploader", content=b"raw",
                                    headers={"X-Service-Token": DEALER_HUB_TOKEN, "Content-Type": "text/plain"})
    assert resp.status_code == 200
    assert "service call from dealer-hub: POST /ratesheetuploader" in caplog.text
    assert DEALER_HUB_TOKEN not in caplog.text


def test_shared_token_still_accepted_with_a_warning(dealer_hub_token, caplog):
    with caplog.at_level(logging.INFO, logger="app.core.security"):
        resp = TestClient(app).post("/ratesheetuploader", content=b"raw",
                                    headers={"X-Service-Token": "test-service-token", "Content-Type": "text/plain"})
    assert resp.status_code == 200
    assert any(r.levelno == logging.WARNING and "shared SERVICE_TOKEN" in r.getMessage() for r in caplog.records)


def test_shared_token_refused_after_switch_over(dealer_hub_token, monkeypatch):
    monkeypatch.setattr(get_settings(), "accept_shared_service_token", False)
    headers = {"Content-Type": "text/plain"}
    client = TestClient(app)
    assert client.post("/ratesheetuploader", content=b"raw", headers={**headers, "X-Service-Token": "test-service-token"}).status_code == 401
    assert client.post("/ratesheetuploader", content=b"raw", headers={**headers, "X-Service-Token": DEALER_HUB_TOKEN}).status_code == 200


@pytest.mark.parametrize("token", ["", "wrong", "dealer-hub-own-tokenX", "ünïcode"])
def test_unknown_tokens_are_refused(dealer_hub_token, token):
    assert TestClient(app).post("/ratesheetuploader", content=b"raw",
                                headers={"X-Service-Token": token.encode(), "Content-Type": "text/plain"}).status_code == 401


def test_unset_tokens_never_match_an_empty_header(monkeypatch):
    monkeypatch.setattr(get_settings(), "service_token", "")
    assert _credit_unions("").status_code == 401


def test_rate_sheets_get_the_backends_own_token(service, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "token_to_rate_sheets", "backend-to-rate-sheets")
    TestClient(app).post("/ratesheetuploader", files={"file": ("cu.pdf", PDF, "application/pdf")},
                         headers={"X-Service-Token": "test-service-token"})
    assert service["requests"][0].headers["X-Service-Token"] == "backend-to-rate-sheets"


def test_rate_sheets_fall_back_to_the_shared_token(service):  # noqa: F811
    TestClient(app).post("/ratesheetuploader", files={"file": ("cu.pdf", PDF, "application/pdf")},
                         headers={"X-Service-Token": "test-service-token"})
    assert service["requests"][0].headers["X-Service-Token"] == "test-service-token"
