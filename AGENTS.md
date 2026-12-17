# AGENTS.md

## Commands
- Setup: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
- Tests (offline, deterministic): `.venv/bin/python -m pytest`
- Demo: `.venv/bin/python scripts/run_demo.py --offline`
- Runtime comparison: `.venv/bin/python scripts/compare_runtimes.py`
- API: `.venv/bin/uvicorn fintrust.api.main:app --port 8000`
- UI: `.venv/bin/streamlit run ui/streamlit_app.py` (needs the API; `FINTRUST_API_URL` overrides the URL)

## Conventions
- Business rules live in `fintrust/agents/specialists.py`; runtimes only orchestrate. Keep LangGraph/ADK parity
  (`InvestigationReport.parity_view`) and add new scenarios to `tests/test_parity_and_tools.py`.
- Tools in `fintrust/tools/evidence.py` must stay read-only and return `ToolResult` with a status, never fabricated data.
- The LLM must never decide the route. The schema forbids automated actions and fraud verdicts.
- Tests force `FINTRUST_LLM_MODE=offline`; the `tests/conftest.py` autouse fixture isolates DBs and resets caches.
- Library versions are recent: mcp 2.x uses `MCPServer` (not FastMCP); ADK 2.x `Runner(app_name=..., agent=...)`.
