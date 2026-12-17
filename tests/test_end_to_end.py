"""End-to-end investigation of the synthetic reference case BFS-FRD-1001 through the REST API
on both runtimes, including the mandatory human decision and audit history."""

import pytest

from tests.conftest import auth


@pytest.mark.parametrize("runtime", ["langgraph", "adk"])
def test_reference_case_end_to_end(client, submit, runtime):
    # 1. customer submits complaint; sees only a status view
    r = submit("BFS-FRD-1001", runtime=runtime)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body == {**body, "case_id": "BFS-FRD-1001", "status": "PENDING_HUMAN_REVIEW"}
    assert "report" not in body and "indicators" not in str(body)

    # 2. analyst sees the case in the review queue with a recommendation
    queue = client.get("/review-queue", headers=auth("analyst1")).json()
    assert [q["case_id"] for q in queue] == ["BFS-FRD-1001"]
    assert queue[0]["recommended_route"] == "FRAUD_INVESTIGATION_QUEUE"
    assert queue[0]["runtime"] == runtime

    report = client.get("/cases/BFS-FRD-1001/report", headers=auth("analyst1")).json()
    rec = report["recommendation"]
    assert rec["review_priority"] == "P1"
    assert rec["requires_human_review"] is True
    assert rec["automated_action_taken"] is False
    assert rec["fraud_determination"] == "NOT_DETERMINED_HUMAN_REVIEW_REQUIRED"
    codes = {i["code"] for i in report["indicators"]}
    assert {"LOCATION_MISMATCH", "UNRECOGNIZED_DEVICE", "AUTH_NOT_CONFIRMED", "HIGH_VALUE"} <= codes
    assert "issuer_authentication_confirmation" in {m["item"] for m in report["missing_evidence"]}
    assert report["policy"]["status"] == "found"
    assert all(c["doc_id"] and c["version"] and c["section"] and c["chunk_id"] for c in report["policy"]["citations"])
    assert {"SRC-CORE-TXN-98765", "SRC-DEVICE-DEV-77X", "SRC-AUTH-5531"} <= set(report["evidence_ids"])
    assert {e["tool"] for e in report["evidence"].values()} >= {"get_transaction", "get_device_and_auth", "get_customer_history"}
    assert [s["agent"] for s in report["trace"]] == [
        "complaint_intake_agent", "transaction_device_evidence_agent", "risk_indicator_history_agent",
        "policy_retrieval_agent", "reporting_recommendation_agent",
    ]

    # 3. analyst records the decision -> case routed
    r = client.post("/cases/BFS-FRD-1001/review", headers=auth("analyst1"),
                    json={"decision": "APPROVE", "rationale": "Location mismatch and unrecognized device verified."})
    assert r.status_code == 200, r.text
    review = r.json()
    assert review["final_route"] == "FRAUD_INVESTIGATION_QUEUE"
    assert review["reviewer_id"] == "ANL-01"
    assert len(review["audit_event_ids"]) == 2
    assert review["disposition"]["automated_action_taken"] is False

    # 4. customer sees routed status, no internals
    cust = client.get("/cases/BFS-FRD-1001", headers=auth("cust1024")).json()
    assert cust["status"] == "ROUTED" and "final_route" not in cust

    # 5. auditable history and intact hash chain
    events = client.get("/cases/BFS-FRD-1001/audit", headers=auth("auditor")).json()
    types = [e["event_type"] for e in events]
    for expected in ["CASE_CREATED", "INTAKE_COMPLETED", "INVESTIGATION_STARTED", "EVIDENCE_TOOL_CALLED",
                     "POLICY_RETRIEVED", "RECOMMENDATION_GENERATED", "HUMAN_REVIEW_REQUIRED",
                     "HUMAN_REVIEW_RECORDED", "CASE_ROUTED"]:
        assert expected in types
    assert types.index("HUMAN_REVIEW_RECORDED") > types.index("RECOMMENDATION_GENERATED")
    assert set(review["audit_event_ids"]) <= {e["event_id"] for e in events}
    assert client.get("/audit/verify", headers=auth("auditor")).json()["valid"] is True


def test_analyst_can_rerun_with_other_runtime_for_comparison(client, submit):
    submit("BFS-FRD-1001", runtime="langgraph")
    r = client.post("/cases/BFS-FRD-1001/investigate?runtime=adk", headers=auth("analyst1"))
    assert r.status_code == 200 and r.json()["runtime"] == "adk"
    case = client.get("/cases/BFS-FRD-1001", headers=auth("analyst1")).json()
    assert [(i["runtime"], i["status"]) for i in case["investigations"]] == [
        ("langgraph", "SUPERSEDED"), ("adk", "PENDING_HUMAN_REVIEW")]
    r = client.post("/cases/BFS-FRD-1001/review", headers=auth("analyst2"),
                    json={"decision": "REJECT", "final_route": "EVIDENCE_REQUEST_QUEUE",
                          "rationale": "Request issuer 3DS logs before fraud queue assignment."})
    assert r.status_code == 200 and r.json()["final_route"] == "EVIDENCE_REQUEST_QUEUE"
    assert client.post("/cases/BFS-FRD-1001/investigate", headers=auth("analyst1")).status_code == 409


def test_health_and_policies(client):
    assert client.get("/health").json()["llm"] == "offline-deterministic"
    docs = client.get("/policies", headers=auth("analyst1")).json()["documents"]
    assert {d["doc_id"] for d in docs} == {"POL-CARD-DISPUTE", "POL-DUPLICATE-PAYMENT", "POL-DIGITAL-TRANSFER", "POL-AI-GOVERNANCE"}
