# Devin Engineering Assignment Record

## Assignment

> Build the FinTrust Bank AI-assisted fraud investigation system from the capstone case study: a FastAPI
> case-management API, a GenAI intake and policy-RAG layer (Gemini), read-only evidence tools, LangGraph and Google ADK
> runtimes behind one interface, an enforced human decision gate, an append-only audit trail, a Streamlit UI, automated
> validation/security/scenario/parity tests and documentation. Use SQLite and synthetic data only.

Decisions confirmed with the requester before implementation: full system scope, Gemini as the LLM, SQLite
persistence and a Streamlit UI.

Guardrails given to Devin: no automated refunds, freezes or fraud verdicts; read-only tools only; no secrets in the repo; the
system must run and be testable without an API key.

## Workflow followed

1. **Environment.** Created a venv, pinned dependency versions in `requirements.txt` and inspected the installed library APIs
   (google-adk 2.17, langgraph 1.3, mcp 2.3) before writing code. Spike scripts checked ADK session-state
   propagation and LangGraph `interrupt()` + `SqliteSaver` resume.
2. **Implementation, in layers.** Schemas → store/audit → auth → GenAI (intake, guard, RAG) → tools → shared specialists →
   runtimes → service → API → UI → scripts.
3. **Verification.** pytest suite (89 tests), end-to-end demo, framework comparison harness.
4. **Self-review.** Each failing test was traced to its root cause before fixing (below).

## Issues found and fixed during development

| # | Finding | Root cause | Fix |
|---|---|---|---|
| 1 | ADK logged "Event from an unknown agent" | Two `Runner`s with different root agents shared one session | Single root `CoordinatorAgent` that delegates to the investigation or disposition pipeline based on gate state |
| 2 | `resume(None)` in LangGraph raised `UnboundLocalError`; `resume({})` raised `KeyError` | `Command(resume=None/{})` is treated as "no resume value" by LangGraph, so the graph re-interrupted | Runtime pre-validates the review and verifies the disposition step completed, raising `HumanReviewRequired` otherwise |
| 3 | MCP adapter failed to import `FastMCP` | mcp 2.x renamed it to `MCPServer` and moved `ToolAnnotations` fields to snake_case | Ported the adapter to `mcp.server.mcpserver.MCPServer` and `read_only_hint` |
| 4 | Case-ID path parameter accepted arbitrary strings | Wrong `Query` annotation on a path parameter | Shared `CaseId = Annotated[str, Path(pattern=...)]` on every route; test added |
| 5 | ADK `DatabaseSessionService` unavailable | Requires the `google-adk[db]` extra (SQLAlchemy) | Kept the dependency footprint small: the application persists reports and rehydrates sessions; restart test added |
| 6 | Tests interfered with each other through singletons | Cached settings, store, policy index and ADK runtime | Autouse fixture isolates DB paths and resets all caches per test |

## Review checklist applied

- [x] No write or financial-action operations in tools (test asserts no `set_/update_/refund/freeze/block` functions).
- [x] Recommendation schema cannot express an automated action or a fraud verdict (pydantic literals, tested).
- [x] LLM output cannot change routing; injected complaint text is flagged and routing stays identical (tested on both runtimes).
- [x] PII (card numbers, OTPs, emails) is redacted before persistence (tested).
- [x] Every access denial, tool call, recommendation and decision is audited; the chain is tamper-evident (tested by dropping a trigger and editing a row).
- [x] Secrets: only `.env.example` is committed; `.env` is git-ignored; demo tokens are documented as development-only.

## Test evidence

- `docs/evidence/pytest_report.txt`: 89 passed (offline deterministic mode).
- `docs/evidence/runtime_comparison.md|json`: parity, validity and gate compliance across 7 scenarios × 2 runtimes.
- `docs/evidence/BFS-FRD-1001_langgraph_trace.json`, `BFS-FRD-1101_adk_trace.json`: full report, human decision and
  audit trail for the reference case on each runtime.

| Test module | Coverage |
|---|---|
| `test_end_to_end.py` | Reference case via REST on both runtimes, re-run comparison, REJECT re-route, closed-case protection |
| `test_security.py` | 401/403/404 rules, ownership, four-eyes, supervisor cases, double review, 10 input and 7 review validation cases, audit immutability & tamper detection, headers |
| `test_human_gate.py` | Interrupt + checkpoint, restart resume, refusal without an authorized review (both runtimes), schema literals |
| `test_scenarios.py` | Duplicate, suspicious transfer, missing policy, device/core/policy outages, unknown and foreign transactions, contradictions, runtime crash containment |
| `test_genai.py` | Intake extraction, unknowns, conflicts, injection, redaction, RAG provenance/abstention/applicability, output guard, Gemini fallback & schema validation (mocked) |
| `test_parity_and_tools.py` | Parity on 3 cases + 4 outage modes, read-only tools, retries, env-configured outages, MCP adapter |

## Suggested follow-up assignments

1. Run the comparison harness with a real `GOOGLE_API_KEY` and calibrate `FINTRUST_RAG_MIN_SCORE_GEMINI`.
2. Replace demo bearer tokens with OIDC/JWT and move from SQLite to PostgreSQL for multi-instance deployments.
3. Add `google-adk[db]` and a `DatabaseSessionService` so ADK sessions persist natively.
