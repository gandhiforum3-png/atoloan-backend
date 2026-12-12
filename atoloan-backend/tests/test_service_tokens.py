"""
Service tokens (auth plan step 4): dealer-hub calls with Hydra's token for this
service (audience atoloans-api) carrying only the route's scope, plus the dealer's
own token in X-Dealer-Access-Token whenever it acts for a dealer.
"""
import logging

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from tests.tokens import as_dealer_hub, dealer_token, service_token


@pytest.fixture
def client():
    return TestClient(app)


def _h(service=None, dealer=None):
    headers = {}
    if service:
        headers["Authorization"] = f"Bearer {service}"
    if dealer:
        headers["X-Dealer-Access-Token"] = dealer
    return headers


def _upload(client, headers):
    # /ratesheetuploader with a raw body: answered here, nothing forwarded
    return client.post("/ratesheetuploader", content=b"raw", headers={**headers, "Content-Type": "text/plain"})


def test_dealer_hub_acting_for_a_dealer_is_accepted_and_logged(client, caplog):
    headers = as_dealer_hub("ratesheets:upload")
    with caplog.at_level(logging.INFO, logger="app.core.security"):
        assert _upload(client, headers).status_code == 200
    assert "service call from dealer-hub: POST /ratesheetuploader" in caplog.text
    assert "acting for dealer DLR-000004" in caplog.text
    assert headers["Authorization"][7:] not in caplog.text


def test_no_token_is_a_401(client):
    assert _upload(client, {}).status_code == 401


@pytest.mark.parametrize("auth", ["Bearer garbage", "Basic abc", "Bearer " + service_token("ratesheets:upload", aud="atoloans-bank-finder")])
def test_garbage_or_another_audience_is_a_401(client, auth):
    assert _upload(client, {"Authorization": auth, "X-Dealer-Access-Token": dealer_token()}).status_code == 401


@pytest.mark.parametrize("token", [
    service_token("creditunions:read"),                                # another scope
    service_token("ratesheets:upload", client="bank-finder"),          # another service
    dealer_token(aud="atoloans-api", scp=["ratesheets:upload"]),       # a person's token, even with the scope
])
def test_wrong_caller_or_scope_is_a_403(client, token):
    assert _upload(client, _h(token, dealer_token())).status_code == 403


def test_the_dealer_token_is_required_and_checked(client):
    service = service_token("ratesheets:upload")
    assert _upload(client, _h(service)).status_code == 401
    assert _upload(client, _h(service, "garbage")).status_code == 401
    assert _upload(client, _h(service, dealer_token(aud="atoloans-api"))).status_code == 401   # not for the dealer API
    assert _upload(client, _h(service, service_token("ratesheets:upload", aud="atoloans-dealer-api"))).status_code == 401


def test_admin_only_routes_need_an_admin_dealer(client):
    for method, path, scope in [("get", "/credit-unions/1/ratesheet", "creditunions:read"),
                                ("delete", "/credit-unions/1", "creditunions:write"),
                                ("get", "/customers", "customers:admin"),
                                ("get", "/loan-applications", "loanapplications:read"),
                                ("get", "/loan-applications/summary", "loanapplications:read")]:
        assert getattr(client, method)(path, headers=as_dealer_hub(scope)).status_code == 403, path


def test_a_dealer_only_sees_their_own_applications(client):
    other = as_dealer_hub("loanapplications:read", dealer_id="DLR-000004")
    assert client.get("/dealers/DLR-000005/loan-applications", headers=other).status_code == 403
    assert client.get("/dealers/DLR-000005/loan-applications/summary", headers=other).status_code == 403


def test_users_route_takes_only_its_scope(client):
    body = {"email": "x@example.com"}
    assert client.post("/users", json=body, headers=_h(service_token("creditunions:read"))).status_code == 403
    assert client.post("/users", json=body).status_code == 401


def test_no_issuer_means_503(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "auth_issuer", "")
    assert _upload(client, as_dealer_hub("ratesheets:upload")).status_code == 503
