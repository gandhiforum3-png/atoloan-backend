"""
/ratesheetuploader and /update are pass-throughs to the atoloans-rate-sheets
service. The service is replaced by an httpx MockTransport — no network.
"""
import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.integrations import rate_sheet_service
from app.main import app

AUTH = {"X-Service-Token": "test-service-token"}
PDF = b"%PDF-1.4 fake"
PARSED = {"status": "ok", "fields": {}, "files": [{"filename": "cu.pdf", "parse_error": None, "rate_sheet": {"x": 1}}]}
SAVED = {"status": "success", "bank_id": 7, "rate_policy_items_count": 2, "loan_program_items_count": 5}


@pytest.fixture
def service(monkeypatch):
    """Fake rate sheet service. Set state["response"] / state["error"] to change its reply; state["requests"] records calls."""
    state = {"requests": [], "response": None, "error": None}

    def handler(request: httpx.Request) -> httpx.Response:
        state["requests"].append(request)
        if state["error"] is not None:
            raise state["error"]
        if state["response"] is not None:
            return state["response"]
        return httpx.Response(200, json=PARSED if request.url.path == "/rate-sheets/parse" else SAVED)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        rate_sheet_service.httpx, "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    monkeypatch.setattr(get_settings(), "rate_sheet_service_url", "http://rate-sheets.test")
    return state


def test_upload_is_forwarded_to_parse_unchanged(service):
    resp = TestClient(app).post("/ratesheetuploader", files={"file": ("cu.pdf", PDF, "application/pdf")}, headers=AUTH)

    assert resp.status_code == 200 and resp.json() == PARSED
    sent = service["requests"][0]
    assert str(sent.url) == "http://rate-sheets.test/rate-sheets/parse"
    assert sent.headers["X-Service-Token"] == "test-service-token"
    assert sent.headers["Content-Type"].startswith("multipart/form-data; boundary=")
    assert PDF in sent.content and b'filename="cu.pdf"' in sent.content


def test_update_is_forwarded_to_ingest(service):
    resp = TestClient(app).post("/update", json={"credit_union_info": {"name": "Test CU"}}, headers=AUTH)

    assert resp.status_code == 200 and resp.json() == SAVED
    sent = service["requests"][0]
    assert sent.url.path == "/rate-sheets/ingest"
    assert sent.content == b'{"credit_union_info":{"name":"Test CU"}}'


def test_service_errors_are_passed_through(service):
    service["response"] = httpx.Response(422, json={"detail": "payload is not a valid rate sheet"})
    resp = TestClient(app).post("/update", json={"loan_programs": "not-a-list"}, headers=AUTH)
    assert resp.status_code == 422
    assert resp.json() == {"detail": "payload is not a valid rate sheet"}


def test_unreachable_service_is_a_502(service):
    service["error"] = httpx.ConnectError("connection refused")
    resp = TestClient(app).post("/update", json={}, headers=AUTH)
    assert resp.status_code == 502
    assert resp.json() == {"detail": "rate sheet service is currently unavailable"}


def test_service_refusing_our_token_is_a_502_not_a_401(service):
    service["response"] = httpx.Response(401, json={"detail": "not authorized"})
    assert TestClient(app).post("/update", json={}, headers=AUTH).status_code == 502


def test_oversized_upload_is_rejected_before_forwarding(service, monkeypatch):
    from app.api.routers import rate_sheets

    monkeypatch.setattr(rate_sheets, "MAX_UPLOAD_BYTES", 10)
    resp = TestClient(app).post("/ratesheetuploader", files={"file": ("cu.pdf", PDF, "application/pdf")}, headers=AUTH)
    assert resp.status_code == 413
    assert not service["requests"]


def test_raw_body_upload_is_not_forwarded(service):
    resp = TestClient(app).post("/ratesheetuploader", content=b"raw", headers={**AUTH, "Content-Type": "text/plain"})
    assert resp.json() == {"status": "ok"}
    assert not service["requests"]


@pytest.mark.parametrize("token", [None, "wrong"])
def test_ratesheetuploader_requires_service_token(token, service):
    headers = {"X-Service-Token": token} if token else {}
    response = TestClient(app).post("/ratesheetuploader", files={"file": ("cu.pdf", PDF, "application/pdf")}, headers=headers)
    assert response.status_code == 401
    assert not service["requests"]


@pytest.mark.parametrize("method,path", [("get", "/credit-unions"), ("delete", "/credit-unions/1"), ("post", "/update")])
def test_lender_routes_require_service_token(method, path):
    assert getattr(TestClient(app), method)(path).status_code == 401


def test_lender_routes_fail_closed_when_token_unset(monkeypatch):
    monkeypatch.setattr(get_settings(), "service_token", "")
    assert TestClient(app).get("/credit-unions", headers={"X-Service-Token": ""}).status_code == 401
