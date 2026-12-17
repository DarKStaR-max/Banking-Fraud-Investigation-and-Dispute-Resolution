"""Cross-runtime parity on identical fixtures, plus evidence-tool and MCP adapter contracts."""

import asyncio
import uuid

import pytest

from fintrust.agents.base import get_runtime
from fintrust.tools import evidence
from fintrust.tools.evidence import simulate_outage


def _run(runtime, case):
    return get_runtime(runtime).investigate(case, None, f"RUN-{uuid.uuid4().hex[:10]}")


@pytest.mark.parametrize("case_id", ["BFS-FRD-1001", "BFS-FRD-1002", "BFS-FRD-1003"])
def test_runtime_parity_reference_cases(reference_cases, case_id):
    lg = _run("langgraph", reference_cases[case_id])
    adk = _run("adk", reference_cases[case_id])
    assert lg.parity_view() == adk.parity_view()
    assert [s.agent for s in lg.trace] == [s.agent for s in adk.trace]
    assert lg.narrative == adk.narrative  # deterministic in offline mode


@pytest.mark.parametrize("outage", ["get_transaction", "get_device_and_auth", "get_customer_history", "search_policy"])
def test_runtime_parity_under_outages(reference_cases, outage):
    with simulate_outage(outage):
        lg = _run("langgraph", reference_cases["BFS-FRD-1001"])
        adk = _run("adk", reference_cases["BFS-FRD-1001"])
    assert lg.parity_view() == adk.parity_view()


def test_tools_are_read_only():
    r = evidence.get_transaction("TXN-98765", "CUST-1024")
    r.data["amount"] = 1
    r.data["status"] = "REFUNDED"
    again = evidence.get_transaction("TXN-98765", "CUST-1024")
    assert again.data["amount"] == 45000 and again.data["status"] == "SETTLED"
    assert set(evidence.APPROVED_TOOLS) == {"get_transaction", "get_device_and_auth", "get_customer_history", "search_policy"}
    assert not any(k.startswith(("set_", "update_", "refund", "freeze", "block")) for k in dir(evidence))


def test_tool_retry_and_unavailable_status():
    with simulate_outage("get_customer_history"):
        r = evidence.get_customer_history("CUST-1024", "TXN-98765")
    assert r.status == "unavailable" and r.attempts == evidence.MAX_ATTEMPTS and r.data == {}
    assert evidence.get_customer_history("CUST-1024", "TXN-98765").status == "ok"


def test_env_configured_outage(monkeypatch):
    from fintrust import config

    monkeypatch.setenv("FINTRUST_UNAVAILABLE_TOOLS", "get_device_and_auth")
    config.reset_settings()
    assert evidence.get_device_and_auth("TXN-98765", "CUST-1024").status == "unavailable"


def test_device_auth_tool_contents():
    r = evidence.get_device_and_auth("TXN-98765", "CUST-1024")
    assert r.data["device"]["recognized"] is False
    assert r.data["authentication"]["status"] == "PENDING_ISSUER_CONFIRMATION"
    assert [l["login_event_id"] for l in r.data["recent_logins"]] == ["LGN-88120"]
    assert set(r.source_ids) == {"SRC-DEVICE-DEV-77X", "SRC-AUTH-5531", "SRC-LOGIN-LGN-88120"}


def test_mcp_adapter_exposes_read_only_tools():
    from fintrust.tools.mcp_server import server

    tools = asyncio.run(server.list_tools())
    names = {t.name for t in tools}
    assert names == {"get_transaction", "get_device_and_auth", "get_customer_history", "search_policy"}
    assert all(t.annotations.read_only_hint and not t.annotations.destructive_hint for t in tools)
    result = asyncio.run(server.call_tool("get_transaction", {"transaction_id": "TXN-98765", "customer_id": "CUST-1024"}))
    assert "SRC-CORE-TXN-98765" in str(result)
