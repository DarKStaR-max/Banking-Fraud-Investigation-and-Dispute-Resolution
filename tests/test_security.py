"""Authentication, authorization, input validation and audit-immutability tests."""

import sqlite3

import pytest

from tests.conftest import auth

REVIEW = {"decision": "APPROVE", "rationale": "Evidence reviewed and route is appropriate."}


def test_missing_or_invalid_token_rejected(client):
    assert client.get("/cases").status_code == 401
    assert client.get("/cases", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/health").status_code == 200


def test_customer_cannot_open_case_for_another_customer(client, submit):
    r = submit("BFS-FRD-1001", who="cust2048")
    assert r.status_code == 403


def test_customer_cannot_see_other_customers_case(client, submit):
    submit("BFS-FRD-1001")
    assert client.get("/cases/BFS-FRD-1001", headers=auth("cust2048")).status_code == 404
    assert client.get("/cases", headers=auth("cust2048")).json() == []
    assert len(client.get("/cases", headers=auth("cust1024")).json()) == 1


def test_customer_cannot_read_reports_audit_queue_or_review(client, submit):
    submit("BFS-FRD-1001")
    h = auth("cust1024")
    assert client.get("/cases/BFS-FRD-1001/report", headers=h).status_code == 403
    assert client.get("/cases/BFS-FRD-1001/audit", headers=h).status_code == 403
    assert client.get("/review-queue", headers=h).status_code == 403
    assert client.post("/cases/BFS-FRD-1001/review", headers=h, json=REVIEW).status_code == 403
    assert client.post("/cases/BFS-FRD-1001/investigate", headers=h).status_code == 403


def test_auditor_is_read_only(client, submit):
    submit("BFS-FRD-1001")
    h = auth("auditor")
    assert client.get("/cases/BFS-FRD-1001/audit", headers=h).status_code == 200
    assert client.post("/cases/BFS-FRD-1001/review", headers=h, json=REVIEW).status_code == 403
    assert client.post("/cases", headers=h, json={}).status_code in (403, 422)


def test_supervisor_required_for_high_value_social_engineering_case(client, submit):
    submit("BFS-FRD-1003")
    r = client.post("/cases/BFS-FRD-1003/review", headers=auth("analyst1"), json=REVIEW)
    assert r.status_code == 403 and "supervisor" in r.json()["detail"]
    assert client.post("/cases/BFS-FRD-1003/review", headers=auth("supervisor"), json=REVIEW).status_code == 200


def test_four_eyes_creator_cannot_review(client, reference_cases):
    body = {**reference_cases["BFS-FRD-1001"]}
    assert client.post("/cases", json=body, headers=auth("analyst1")).status_code == 201
    r = client.post("/cases/BFS-FRD-1001/review", headers=auth("analyst1"), json=REVIEW)
    assert r.status_code == 403 and "Four-eyes" in r.json()["detail"]
    assert client.post("/cases/BFS-FRD-1001/review", headers=auth("analyst2"), json=REVIEW).status_code == 200


def test_double_review_rejected(client, submit):
    submit("BFS-FRD-1001")
    assert client.post("/cases/BFS-FRD-1001/review", headers=auth("analyst1"), json=REVIEW).status_code == 200
    assert client.post("/cases/BFS-FRD-1001/review", headers=auth("analyst2"), json=REVIEW).status_code == 409


def test_duplicate_case_id_conflict(submit):
    assert submit("BFS-FRD-1001").status_code == 201
    assert submit("BFS-FRD-1001").status_code == 409


@pytest.mark.parametrize(
    "override",
    [
        {"customer_id": "1024"},
        {"transaction_id": "98765; DROP TABLE cases"},
        {"case_id": "../../etc/passwd"},
        {"complaint_text": "short"},
        {"complaint_text": "x" * 4001},
        {"complaint_text": "valid text but has \x00 null byte"},
        {"allegation_type": "REFUND_NOW"},
        {"reported_location": "<script>alert(1)</script>"},
        {"runtime": "crewai"},
        {"approve_refund": True},
    ],
)
def test_input_validation(submit, override):
    r = submit("BFS-FRD-1001", **override)
    assert r.status_code == 422, r.text


@pytest.mark.parametrize(
    "body",
    [
        {"decision": "APPROVE", "rationale": "too short"},
        {"decision": "AUTO_REFUND", "rationale": "Customer is clearly right about this charge."},
        {"decision": "APPROVE", "rationale": "Evidence reviewed and route is appropriate.", "refund": True},
        {"decision": "REJECT", "rationale": "Evidence reviewed but route is not appropriate."},
        {"decision": "REJECT", "final_route": "FRAUD_INVESTIGATION_QUEUE", "rationale": "Same route as recommended here."},
        {"decision": "APPROVE", "final_route": "DISPUTE_RESOLUTION_QUEUE", "rationale": "Approve but sneak a different route."},
        {"decision": "REJECT", "final_route": "REFUND_QUEUE", "rationale": "Route that does not exist in the system."},
    ],
)
def test_review_validation(client, submit, body):
    submit("BFS-FRD-1001")
    r = client.post("/cases/BFS-FRD-1001/review", headers=auth("analyst1"), json=body)
    assert r.status_code == 422, r.text
    assert client.get("/cases/BFS-FRD-1001", headers=auth("analyst1")).json()["status"] == "PENDING_HUMAN_REVIEW"


def test_invalid_case_id_path(client):
    assert client.get("/cases/1%20OR%201=1", headers=auth("analyst1")).status_code == 422


def test_access_denials_are_audited(client, submit):
    submit("BFS-FRD-1001")
    client.get("/cases/BFS-FRD-1001", headers=auth("cust2048"))
    events = client.get("/cases/BFS-FRD-1001/audit", headers=auth("auditor")).json()
    denied = [e for e in events if e["event_type"] == "ACCESS_DENIED"]
    assert denied and denied[0]["actor_id"] == "CUST-2048"


def test_audit_log_is_append_only_and_tamper_evident(client, submit):
    from fintrust.config import get_settings

    submit("BFS-FRD-1001")
    db = get_settings().db_path
    conn = sqlite3.connect(db)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("UPDATE audit_events SET actor_id = 'attacker' WHERE seq = 1")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM audit_events")
    # Simulate a privileged attacker bypassing triggers: the hash chain detects it.
    conn.execute("DROP TRIGGER audit_no_update")
    conn.execute("UPDATE audit_events SET payload_json = '{}' WHERE seq = 2")
    conn.commit()
    conn.close()
    result = client.get("/audit/verify", headers=auth("auditor")).json()
    assert result == {**result, "valid": False, "broken_at_seq": 2}


def test_security_headers(client):
    r = client.get("/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
