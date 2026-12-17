"""Scenario tests: unauthorized / duplicate / suspicious payments, missing policy, tool outages,
unknown or foreign transactions. The system must abstain or flag instead of fabricating."""

import pytest

from fintrust.tools.evidence import simulate_outage
from tests.conftest import auth


def _report(client, case_id):
    return client.get(f"/cases/{case_id}/report", headers=auth("supervisor")).json()


@pytest.mark.parametrize("runtime", ["langgraph", "adk"])
def test_duplicate_payment_routes_to_duplicate_queue(client, submit, runtime):
    submit("BFS-FRD-1002", runtime=runtime)
    rep = _report(client, "BFS-FRD-1002")
    assert rep["recommendation"]["recommended_route"] == "DUPLICATE_PAYMENT_QUEUE"
    dup = next(i for i in rep["indicators"] if i["code"] == "DUPLICATE_PATTERN")
    assert {"SRC-CORE-TXN-55502", "SRC-CORE-TXN-55501"} <= set(dup["evidence_ids"])
    assert rep["policy"]["citations"][0]["doc_id"] == "POL-DUPLICATE-PAYMENT"
    assert "UNRECOGNIZED_DEVICE" not in {i["code"] for i in rep["indicators"]}


@pytest.mark.parametrize("runtime", ["langgraph", "adk"])
def test_suspicious_transfer_social_engineering(client, submit, runtime):
    submit("BFS-FRD-1003", runtime=runtime)
    rep = _report(client, "BFS-FRD-1003")
    rec = rep["recommendation"]
    assert rec["recommended_route"] == "FRAUD_INVESTIGATION_QUEUE"
    assert rec["required_reviewer_role"] == "fraud_supervisor"
    codes = {i["code"] for i in rep["indicators"]}
    assert {"VERY_HIGH_VALUE", "NEW_BENEFICIARY", "SOCIAL_ENGINEERING_REPORTED", "PRIOR_DISPUTES"} <= codes
    assert "AUTH_VERIFIED_ON_RECOGNIZED_DEVICE" in {c["code"] for c in rep["contradictions"]}
    assert any(c["doc_id"] == "POL-DIGITAL-TRANSFER" for c in rep["policy"]["citations"])


@pytest.mark.parametrize("runtime", ["langgraph", "adk"])
def test_missing_policy_abstains(client, submit, runtime, tmp_path, monkeypatch):
    from fintrust import config
    from fintrust.genai import rag

    empty = tmp_path / "no_policies"
    empty.mkdir()
    monkeypatch.setenv("FINTRUST_POLICY_DIR", str(empty))
    config.reset_settings()
    rag.reset_policy_index()

    submit("BFS-FRD-1001", runtime=runtime)
    rep = _report(client, "BFS-FRD-1001")
    assert rep["policy"]["status"] == "abstained"
    assert rep["policy"]["citations"] == []
    assert rep["recommendation"]["recommended_route"] == "MANUAL_POLICY_REVIEW"
    assert "abstain" in rep["narrative"].lower()
    events = client.get("/cases/BFS-FRD-1001/audit", headers=auth("auditor")).json()
    assert "POLICY_ABSTAINED" in [e["event_type"] for e in events]


@pytest.mark.parametrize("runtime", ["langgraph", "adk"])
def test_device_service_outage_is_reported_not_fabricated(client, submit, runtime):
    with simulate_outage("get_device_and_auth"):
        submit("BFS-FRD-1001", runtime=runtime)
    rep = _report(client, "BFS-FRD-1001")
    dev = rep["evidence"]["get_device_and_auth"]
    assert dev["status"] == "unavailable" and dev["attempts"] == 2 and dev["data"] == {}
    codes = {i["code"] for i in rep["indicators"]}
    assert not codes & {"UNRECOGNIZED_DEVICE", "AUTH_NOT_CONFIRMED", "NEW_DEVICE_LOGIN"}
    assert "get_device_and_auth" in {m["item"] for m in rep["missing_evidence"]}
    assert "SRC-DEVICE-DEV-77X" not in rep["evidence_ids"]


@pytest.mark.parametrize("runtime", ["langgraph", "adk"])
def test_core_banking_outage_routes_to_evidence_request(client, submit, runtime):
    with simulate_outage("get_transaction"):
        submit("BFS-FRD-1001", runtime=runtime)
    rep = _report(client, "BFS-FRD-1001")
    assert rep["recommendation"]["recommended_route"] == "EVIDENCE_REQUEST_QUEUE"
    assert rep["indicators"] == [] or all(i["code"] != "HIGH_VALUE" for i in rep["indicators"])
    blocking = [m for m in rep["missing_evidence"] if m["blocking"]]
    assert blocking and blocking[0]["item"] == "get_transaction"


def test_policy_service_outage(client, submit):
    with simulate_outage("search_policy"):
        submit("BFS-FRD-1001")
    rep = _report(client, "BFS-FRD-1001")
    assert rep["policy"]["status"] == "unavailable"
    assert rep["recommendation"]["recommended_route"] == "MANUAL_POLICY_REVIEW"


def test_unknown_transaction(client, submit):
    submit("BFS-FRD-1001", transaction_id="TXN-00000", case_id="BFS-FRD-1099")
    rep = _report(client, "BFS-FRD-1099")
    assert rep["evidence"]["get_transaction"]["status"] == "not_found"
    assert rep["recommendation"]["recommended_route"] == "EVIDENCE_REQUEST_QUEUE"


def test_transaction_of_another_customer_is_denied_without_leaking(client, submit):
    submit("BFS-FRD-1001", transaction_id="TXN-77001", case_id="BFS-FRD-1098")
    rep = _report(client, "BFS-FRD-1098")
    txn = rep["evidence"]["get_transaction"]
    assert txn["status"] == "denied" and txn["data"] == {}
    assert "120000" not in str(rep["evidence"]) and "BEN-9001" not in str(rep)
    assert rep["recommendation"]["recommended_route"] == "EVIDENCE_REQUEST_QUEUE"


def test_duplicate_claim_without_matching_charge_is_contradicted(client, submit):
    submit("BFS-FRD-1001", case_id="BFS-FRD-1097", allegation_type="DUPLICATE",
           complaint_text="I was charged twice by UrbanKart Electronics for Rs 45,000. This is a duplicate.")
    rep = _report(client, "BFS-FRD-1097")
    assert "NO_DUPLICATE_FOUND" in {c["code"] for c in rep["contradictions"]}
    assert rep["recommendation"]["recommended_route"] != "DUPLICATE_PAYMENT_QUEUE"


def test_amount_mismatch_contradiction(client, submit):
    submit("BFS-FRD-1001", complaint_text="I did not make this online payment of Rs 54,000. I was in Bengaluru.")
    rep = _report(client, "BFS-FRD-1001")
    assert "AMOUNT_MISMATCH" in {c["code"] for c in rep["contradictions"]}


def test_runtime_crash_is_contained(client, submit, monkeypatch):
    from fintrust.agents import specialists

    def boom(state):
        raise RuntimeError("model exploded")

    monkeypatch.setattr(specialists, "policy_agent", boom)
    from fintrust.agents import langgraph_runtime

    langgraph_runtime.LangGraphRuntime._instances.clear()
    monkeypatch.setattr(langgraph_runtime.sp, "policy_agent", boom)
    r = submit("BFS-FRD-1001")
    assert r.status_code == 201
    assert r.json()["status"] == "INVESTIGATION_FAILED"
    events = client.get("/cases/BFS-FRD-1001/audit", headers=auth("auditor")).json()
    assert "INVESTIGATION_FAILED" in [e["event_type"] for e in events]
    langgraph_runtime.LangGraphRuntime._instances.clear()
