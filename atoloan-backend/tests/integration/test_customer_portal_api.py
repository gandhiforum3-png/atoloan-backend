"""
Signed-in customer portal: own applications, profile edits, closing the
account. Real accounts and access tokens against the local Postgres (skipped when unreachable).
"""
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, insert, text

import app.db as db
from app.main import app
from app.models.loan_application_table import loan_applications_table as la
from tests.integration.conftest import db_available, drop_users, ensure_users, sign_out

pytestmark = [
    pytest.mark.skipif(not db_available(), reason="local Postgres not reachable"),
    pytest.mark.anonymous_customer,  # real tokens, not the unit-test stand-in
]


@pytest.fixture(scope="module")
def client():
    db._engine = None
    with TestClient(app) as c:
        yield c
    db._engine = None


@pytest.fixture
def email(client):
    address = f"portal-{uuid.uuid4().hex[:10]}@example.com"
    yield address
    sign_out(client)

    async def cleanup():
        async with db.get_engine().begin() as conn:
            await conn.execute(delete(la).where(la.c.email.in_([address, "other-" + address])))
            await conn.execute(text("DELETE FROM customer_login_codes WHERE email = :e"), {"e": address})
            await conn.execute(text("DELETE FROM users WHERE email = :e"), {"e": address})
            await drop_users(conn, _SEEDED_USERS)
            _SEEDED_USERS.clear()

    client.portal.call(cleanup)


_SEEDED_USERS: list[str] = []


def _seed(client, rows):
    keys = set().union(*rows)
    rows = [{key: row.get(key) for key in keys} for row in rows]  # one executemany needs one key set

    async def go():
        async with db.get_engine().begin() as conn:
            _SEEDED_USERS.extend(await ensure_users(conn, [r["email"] for r in rows]))
            return (await conn.execute(insert(la).returning(la.c.id), rows)).scalars().all()

    return client.portal.call(go)


def test_lists_only_own_applications(client, email, sign_in):
    own_matched, own_review, guest, other = _seed(client, [
        {"first_name": "J", "last_name": "D", "email": email, "customer_email": email, "bank_id": 1,
         "bank_name": "Alpha CU", "interest_rate": "5.49%", "term_in_months": 60, "program_name": "Used",
         "prequal_score": 712, "prequal_tier": "B", "drivers_license_key": "k/dl.jpg",
         "applied_for": {"vehicle_type": "Used", "vehicle_price": 28000.0, "down_payment": 2800.0}, "dti_band": "elevated"},
        {"first_name": "J", "last_name": "D", "email": email, "customer_email": email},
        {"first_name": "J", "last_name": "D", "email": email, "customer_email": None},  # guest pull, same email
        {"first_name": "O", "last_name": "P", "email": "other-" + email, "customer_email": "other-" + email},
    ])
    sign_in(client, email)

    apps = client.get("/me/applications").json()

    assert [a["id"] for a in apps] == [own_review, own_matched]  # newest first
    matched = apps[1]
    assert matched["status"] == "matched"
    assert matched["bank_name"] == "Alpha CU" and matched["interest_rate"] == "5.49%" and matched["term_in_months"] == 60
    assert matched["documents"] == {"drivers_license": True, "paycheck": False}
    assert matched["applied_for"] == {"vehicle_type": "Used", "vehicle_price": 28000.0, "down_payment": 2800.0}
    assert apps[0]["applied_for"] is None
    assert apps[0]["status"] == "in_review"
    assert guest not in [a["id"] for a in apps] and other not in [a["id"] for a in apps]


def test_no_score_fields_in_response(client, email, sign_in):
    # SR-1: a verified inbox isn't proof the account holder is the person pulled,
    # so not even the coarse credit or DTI band reaches the customer
    _seed(client, [{"first_name": "J", "last_name": "D", "email": email, "customer_email": email,
                    "prequal_score": 700, "dti_band": "elevated"}])
    sign_in(client, email)
    app_row = client.get("/me/applications").json()[0]
    assert not {"prequal_score", "prequal_tier", "score", "tier", "credit_score", "prequal_raw",
                "dti_ratio", "monthly_debt", "credit_band", "dti_band"} & set(app_row)


def test_applications_require_session(client):
    sign_out(client)
    assert client.get("/me/applications").status_code == 401


def test_patch_validates_and_updates(client, email, sign_in):
    sign_in(client, email)

    bad = client.patch("/me", json={"phone_number": "555", "state": "California", "zipcode": "9410"})
    assert bad.status_code == 422

    resp = client.patch("/me", json={"first_name": " Jane ", "phone_number": "4155550100", "state": "CA", "zipcode": "94102"})
    assert resp.status_code == 200
    assert resp.json()["first_name"] == "Jane"
    assert client.get("/me").json()["phone_number"] == "4155550100"


def test_patch_cannot_change_email(client, email, sign_in):
    sign_in(client, email)
    resp = client.patch("/me", json={"email": "taken@example.com", "city": "Oakland"})
    assert resp.status_code == 200
    assert resp.json()["email"] == email
    assert resp.json()["city"] == "Oakland"


def test_close_requires_matching_email(client, email, sign_in):
    sign_in(client, email)
    resp = client.post("/me/close", json={"confirm_email": "someone@example.com"})
    assert resp.status_code == 400
    assert client.get("/me").status_code == 200


def test_close_deletes_account_keeps_applications(client, email, sign_in):
    (app_id,) = _seed(client, [{"first_name": "J", "last_name": "D", "email": email, "customer_email": email}])
    sign_in(client, email)

    async def pending_code():  # a code atoloans-auth sent and nobody used: it must go too
        async with db.get_engine().begin() as conn:
            await conn.execute(text("INSERT INTO customer_login_codes (email, code_hash, expires_at) "
                                    "VALUES (:e, 'x', NOW() + INTERVAL '10 minutes')"), {"e": email})

    client.portal.call(pending_code)

    resp = client.post("/me/close", json={"confirm_email": email.upper()})

    assert resp.status_code == 200 and resp.json() == {"status": "closed"}
    assert client.get("/me").status_code == 401

    async def counts():
        async with db.get_engine().connect() as conn:
            return {
                table: await conn.scalar(text(f"SELECT COUNT(*) FROM {table} WHERE email = :e"), {"e": email})
                for table in ("users", "customer_login_codes")
            } | {"applications": await conn.scalar(text("SELECT COUNT(*) FROM loan_applications WHERE id = :i"), {"i": app_id})}

    assert client.portal.call(counts) == {"users": 0, "customer_login_codes": 0, "applications": 1}


def test_same_email_can_sign_up_after_close(client, email, sign_in):
    sign_in(client, email)
    assert client.post("/me/close", json={"confirm_email": email}).status_code == 200
    sign_in(client, email)
    assert client.get("/me").json()["email"] == email


# --- Name locked after the first credit check (SR-1) ---

def _first_pull(client, email, first="Jane", last="Doe"):
    _seed(client, [{"first_name": first, "last_name": last, "email": email, "customer_email": email}])


def test_name_unlocked_before_any_credit_check(client, email, sign_in):
    sign_in(client, email)
    assert client.get("/me").json()["locked_name"] is None
    assert client.patch("/me", json={"first_name": "Janet", "last_name": "Doe"}).status_code == 200


def test_me_reports_the_locked_name(client, email, sign_in):
    _seed(client, [  # the first pull is the lock, not a later one or a guest pull
        {"first_name": "Guest", "last_name": "Pull", "email": email, "customer_email": None},
        {"first_name": "Jane", "last_name": "Doe", "email": email, "customer_email": email},
    ])
    profile = sign_in(client, email).json()
    assert profile["locked_name"] == {"first_name": "Jane", "last_name": "Doe"}
    assert client.get("/me").json()["locked_name"] == {"first_name": "Jane", "last_name": "Doe"}


def test_name_cannot_change_after_a_credit_check(client, email, sign_in):
    _first_pull(client, email)
    sign_in(client, email)
    assert client.patch("/me", json={"first_name": "Jane", "last_name": "Doe"}).status_code == 200

    resp = client.patch("/me", json={"first_name": "John", "last_name": "Stranger"})
    assert resp.status_code == 409
    assert "contact support" in resp.json()["detail"]
    assert client.patch("/me", json={"last_name": "Stranger"}).status_code == 409
    assert client.get("/me").json()["last_name"] == "Doe"

    # same person, typed differently, is not a change
    assert client.patch("/me", json={"first_name": " jane ", "last_name": "DOE"}).status_code == 200


def test_address_can_change_after_a_credit_check_and_is_logged(client, email, sign_in, caplog):
    _first_pull(client, email)
    sign_in(client, email)
    with caplog.at_level("INFO", logger="app.services.customer_accounts"):
        resp = client.patch("/me", json={"address": "9 New Rd", "city": "Oakland", "state": "CA", "zipcode": "94607"})
    assert resp.status_code == 200 and resp.json()["city"] == "Oakland"
    assert "changed its address after a credit check" in caplog.text
    assert email not in caplog.text and "9 New Rd" not in caplog.text


def test_lock_survives_closing_and_reopening(client, email, sign_in):
    _first_pull(client, email)
    sign_in(client, email)
    assert client.post("/me/close", json={"confirm_email": email}).status_code == 200
    sign_in(client, email)
    assert client.get("/me").json()["locked_name"] == {"first_name": "Jane", "last_name": "Doe"}
    assert client.patch("/me", json={"first_name": "John", "last_name": "Stranger"}).status_code == 409
