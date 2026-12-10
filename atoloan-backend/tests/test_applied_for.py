from app.services.applied_for import build_applied_for, credit_band, dti_band


def test_dti_band_boundaries() -> None:
    assert dti_band(None) is None
    assert dti_band(0) == "healthy"
    assert dti_band(35.9) == "healthy"
    assert dti_band(36) == "elevated"
    assert dti_band(43) == "elevated"
    assert dti_band(43.01) == "high"


def test_credit_band_boundaries() -> None:
    assert credit_band(None) is None
    assert credit_band(0) is None and credit_band(900) is None  # not a real score
    assert credit_band(300) == "building"
    assert credit_band(579) == "building"
    assert credit_band(580) == "fair"
    assert credit_band(669) == "fair"
    assert credit_band(670) == "good"
    assert credit_band(739) == "good"
    assert credit_band(740) == "excellent"
    assert credit_band(850) == "excellent"


def _payload(**answers):
    return {"answers": answers, "timeAtJobMonths": "8", "jobTitle": "Nurse", "contactInfo": {"firstName": "Ann"}}


def test_applied_for_keeps_parsed_answers_only() -> None:
    applied = build_applied_for(
        _payload(employment="fulltime", **{"time-at-job": "lessthanayear", "cosigner": "by-myself"}),
        vehicle_type="Used",
        vehicle_price=28000.0,
        vehicle_mileage=45000,
        down_payment=2800.0,
        loan_amount=25200.0,
        monthly_income=3500.0,
    )
    assert applied == {
        "vehicle_type": "Used",
        "vehicle_price": 28000.0,
        "vehicle_mileage": 45000,
        "down_payment": 2800.0,
        "loan_amount": 25200.0,
        "monthly_income": 3500.0,
        "employment": "fulltime",
        "time_at_job": "lessthanayear",
        "time_at_job_months": 8,
        "cosigner": "by-myself",
    }
    # No free text or contact details
    assert "Nurse" not in str(applied) and "Ann" not in str(applied)


def test_applied_for_drops_unknown_values_and_new_car_miles() -> None:
    applied = build_applied_for(
        _payload(employment="<script>", **{"time-at-job": "forever"}),
        vehicle_type="New",
        vehicle_price=None,
        vehicle_mileage=12,
        down_payment=None,
        loan_amount=None,
        monthly_income=None,
    )
    assert applied["employment"] is None
    assert applied["time_at_job"] is None
    assert applied["vehicle_mileage"] is None
    assert applied["vehicle_price"] is None


def test_months_only_kept_when_in_range() -> None:
    payload = {"answers": {}, "timeAtJobMonths": "14"}
    applied = build_applied_for(payload, vehicle_type=None, vehicle_price=None, vehicle_mileage=None,
                                down_payment=None, loan_amount=None, monthly_income=None)
    assert applied["time_at_job_months"] is None
