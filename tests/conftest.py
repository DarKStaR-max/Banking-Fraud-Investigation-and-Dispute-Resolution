import os

import pytest
from fastapi.testclient import TestClient

os.environ["FINTRUST_LLM_MODE"] = "offline"  # deterministic, no network in tests


def _reset_caches():
    from fintrust import config, security, service
    from fintrust.agents.adk_runtime import ADKRuntime
    from fintrust.genai import rag
    from fintrust.genai.llm import _client

    ADKRuntime._instance = None
    config.reset_settings()
    security.reset_registry()
    service._store.cache_clear()
    rag.reset_policy_index()
    _client.cache_clear()


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("FINTRUST_LLM_MODE", "offline")
    monkeypatch.setenv("FINTRUST_DB", str(tmp_path / "fintrust.db"))
    monkeypatch.setenv("FINTRUST_CHECKPOINT_DB", str(tmp_path / "checkpoints.db"))
    monkeypatch.delenv("FINTRUST_UNAVAILABLE_TOOLS", raising=False)
    monkeypatch.delenv("FINTRUST_POLICY_DIR", raising=False)
    monkeypatch.delenv("FINTRUST_USERS_JSON", raising=False)
    _reset_caches()
    yield
    _reset_caches()


TOKENS = {
    "cust1024": "demo-customer-1024",
    "cust2048": "demo-customer-2048",
    "cust3072": "demo-customer-3072",
    "analyst1": "demo-analyst-01",
    "analyst2": "demo-analyst-02",
    "supervisor": "demo-supervisor-01",
    "auditor": "demo-auditor-01",
}


def auth(who: str) -> dict:
    return {"Authorization": f"Bearer {TOKENS[who]}"}


@pytest.fixture
def client():
    from fintrust.api.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def reference_cases():
    from fintrust.tools.evidence import fixtures

    return {c["case_id"]: dict(c) for c in fixtures()["reference_cases"]}


@pytest.fixture
def submit(client, reference_cases):
    def _submit(ref="BFS-FRD-1001", who=None, runtime="langgraph", **overrides):
        body = {**reference_cases[ref], "runtime": runtime, **overrides}
        who = who or {"CUST-2048": "cust2048", "CUST-3072": "cust3072"}.get(body["customer_id"], "cust1024")
        return client.post("/cases", json=body, headers=auth(who))

    return _submit
