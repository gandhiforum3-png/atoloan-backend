from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient

import app.main as main
from app.core.dependencies import get_conn


async def _noop() -> None:
    return None


def _client_with_row(monkeypatch, row):
    monkeypatch.setattr(main, "create_tables", _noop)
    monkeypatch.setattr(main, "test_connection", _noop)
    result = MagicMock()
    result.first.return_value = row
    conn = MagicMock()
    conn.execute = AsyncMock(return_value=result)

    async def fake_conn():
        yield conn

    main.app.dependency_overrides[get_conn] = fake_conn
    return TestClient(main.app), conn


def test_known_zip_returns_city_and_state(monkeypatch) -> None:
    client, conn = _client_with_row(monkeypatch, ("Phoenix", "AZ"))
    try:
        resp = client.post("/validate-zipcode", json={"zipcode": "85016"})
    finally:
        main.app.dependency_overrides.clear()
    assert resp.status_code == 200
    assert resp.json() == {"zipcode": "85016", "valid": True, "city": "Phoenix", "state": "AZ"}
    assert conn.execute.await_args.args[1] == {"zipcode": "85016"}


def test_unknown_zip_is_invalid(monkeypatch) -> None:
    client, _ = _client_with_row(monkeypatch, None)
    try:
        resp = client.post("/validate-zipcode", json={"zipcode": "00000"})
    finally:
        main.app.dependency_overrides.clear()
    assert resp.json() == {"zipcode": "00000", "valid": False, "city": None, "state": None}


def test_zip_is_required(monkeypatch) -> None:
    client, _ = _client_with_row(monkeypatch, None)
    try:
        resp = client.post("/validate-zipcode", json={})
    finally:
        main.app.dependency_overrides.clear()
    assert resp.status_code == 400
