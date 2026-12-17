# FinTrust Bank – AI-Powered Fraud Investigation & Dispute Resolution

> **TRAINING USE ONLY • SYNTHETIC DATA.** All customers, cards, transactions and policies are fictional.

An explainable, human-governed investigation system. It takes a card or digital-transfer dispute, gathers
evidence through approved read-only tools, retrieves versioned policy passages and recommends a
**review route and priority**. A **mandatory, enforced human decision gate** sits before any routing.
The system never issues refunds, freezes accounts or makes fraud determinations.

Two interchangeable agent runtimes implement the same workflow behind one interface:
**LangGraph** (typed state, SQLite checkpoints, native `interrupt()`) and **Google ADK** (coordinator + specialist
agents, application-level approval gate). Parity on identical fixtures is tested automatically.

## Quick start

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env            # optional: set GOOGLE_API_KEY to enable Gemini

.venv/bin/python -m pytest                              # 89 tests, offline & deterministic
.venv/bin/python scripts/run_demo.py --offline          # BFS-FRD-1001 end-to-end on both runtimes
.venv/bin/python scripts/compare_runtimes.py            # framework comparison table

.venv/bin/uvicorn fintrust.api.main:app --port 8000     # REST API  -> http://localhost:8000/docs
.venv/bin/streamlit run ui/streamlit_app.py             # Portal    -> http://localhost:8501
```

**LLM modes** (`FINTRUST_LLM_MODE`): `auto` (default) uses Gemini (`gemini-2.5-flash`, `gemini-embedding-001`) when
`GOOGLE_API_KEY` is set. Otherwise it uses deterministic offline fallbacks: a rule-based extractor, TF-IDF retrieval
and template narratives. Each Gemini call falls back on failure, so a model outage never blocks a case.

## Architecture

```
 Streamlit portal ──HTTP/Bearer──▶ FastAPI (validation, authN/Z, RBAC, four-eyes, audit views)
                                        │
                                        ▼
                                  CaseService ──▶ SQLite: cases · investigations · reviews (immutable)
                                        │                  · audit_events (append-only, SHA-256 hash chain)
              GenAI intake (Gemini JSON schema │ rule-based) + injection guard + PII redaction
                                        │
                     ┌──────────────────┴──────────────────┐
                     ▼                                     ▼
          LangGraph runtime                         Google ADK runtime
  StateGraph + SqliteSaver checkpoints     CoordinatorAgent ▶ SequentialAgent of
  interrupt() human_review node            specialist BaseAgents ▶ ApprovalGateAgent
                     └──────────── shared specialists ─────┘
   1 complaint_intake  2 transaction_device_evidence  3 risk_indicator_history
   4 policy_retrieval (RAG)  5 reporting_recommendation  6 human_review_compliance_control
                                        │
              Approved read-only tools (also exposed via MCP server, readOnlyHint=true)
   get_transaction · get_device_and_auth · get_customer_history · search_policy
```

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · Framework comparison:
[docs/FRAMEWORK_COMPARISON.md](docs/FRAMEWORK_COMPARISON.md) · Devin engineering record:
[docs/DEVIN_ENGINEERING_ASSIGNMENT.md](docs/DEVIN_ENGINEERING_ASSIGNMENT.md)

## Reference case: BFS-FRD-1001

`CUST-1024 / TXN-98765`, ₹45,000 online card payment. The customer reports being in Bengaluru, the transaction is
associated with Mumbai, the device is unrecognized and 3DS is pending. Both runtimes produce:

| Field | Value |
|---|---|
| Indicators | LOCATION_MISMATCH, UNRECOGNIZED_DEVICE, NEW_DEVICE_LOGIN, AUTH_NOT_CONFIRMED, HIGH_VALUE (score 90) |
| Missing evidence | issuer_authentication_confirmation |
| Policy citations | POL-CARD-DISPUTE@v3.2 §2, §3, §4 |
| Recommendation | FRAUD_INVESTIGATION_QUEUE, priority P1, reviewer role fraud_analyst |
| Fraud determination | `NOT_DETERMINED_HUMAN_REVIEW_REQUIRED`; `automated_action_taken=false` |

Additional fixtures: `BFS-FRD-1002` (duplicate charge → DUPLICATE_PAYMENT_QUEUE) and `BFS-FRD-1003` (₹1.2L UPI
transfer after a social-engineering call → FRAUD_INVESTIGATION_QUEUE, supervisor required, contradiction:
authenticated on a recognized device).

## REST API

| Method | Path | Roles |
|---|---|---|
| GET | `/health` | public |
| POST | `/cases` | customer (own account), analyst, supervisor |
| GET | `/cases`, `/cases/{id}` | customer (own, redacted status view), staff, auditor |
| POST | `/cases/{id}/investigate?runtime=langgraph\|adk` | analyst, supervisor |
| GET | `/cases/{id}/report` | staff, auditor |
| GET | `/review-queue` | analyst, supervisor |
| POST | `/cases/{id}/review` | analyst (≤ ₹50,000, not case creator), supervisor |
| GET | `/cases/{id}/audit` | staff, auditor |
| GET | `/audit/verify` | auditor, supervisor |
| GET | `/policies` | staff, auditor |

Demo bearer tokens (development only, override with `FINTRUST_USERS_JSON`): `demo-customer-1024`,
`demo-customer-2048`, `demo-customer-3072`, `demo-analyst-01`, `demo-analyst-02`, `demo-supervisor-01`,
`demo-auditor-01`.

```bash
curl -s -X POST localhost:8000/cases -H 'Authorization: Bearer demo-customer-1024' -H 'Content-Type: application/json' \
  -d '{"case_id":"BFS-FRD-1001","customer_id":"CUST-1024","transaction_id":"TXN-98765","allegation_type":"UNAUTHORIZED",
       "reported_location":"Bengaluru","runtime":"adk",
       "complaint_text":"I did not make this Rs 45,000 payment. I was in Bengaluru and my card is with me."}'
curl -s localhost:8000/cases/BFS-FRD-1001/report -H 'Authorization: Bearer demo-analyst-01'
curl -s -X POST localhost:8000/cases/BFS-FRD-1001/review -H 'Authorization: Bearer demo-analyst-01' \
  -H 'Content-Type: application/json' -d '{"decision":"APPROVE","rationale":"Location mismatch and new device verified."}'
```

## How the evaluation criteria are met

| Criterion | Where |
|---|---|
| End-to-end same case in LangGraph and ADK | `tests/test_end_to_end.py`, `scripts/run_demo.py`, `docs/evidence/BFS-FRD-*_trace.json` |
| ≥3 approved evidence tools, citations, unavailable info | `fintrust/tools/evidence.py`, `fintrust/genai/rag.py`, `tests/test_scenarios.py` |
| Explainable outputs, enforced human gate | `Recommendation` schema literals, `interrupt()` / `ApprovalGateAgent`, `tests/test_human_gate.py` |
| REST API, validation/security tests, audit history | `fintrust/api/main.py`, `tests/test_security.py`, hash-chained `audit_events` |
| Scenarios: unauthorized/duplicate, missing policy, outages, injection, access control | `tests/test_scenarios.py`, `tests/test_genai.py`, `tests/test_security.py` |
| Framework comparison | `scripts/compare_runtimes.py`, `docs/FRAMEWORK_COMPARISON.md` |
| Devin engineering assignment | `docs/DEVIN_ENGINEERING_ASSIGNMENT.md`, `docs/evidence/pytest_report.txt` |

## Project layout

```
fintrust/
  api/main.py            FastAPI app
  service.py             case orchestration, authorization rules, human gate, audit writes
  db.py                  SQLite store, append-only hash-chained audit log
  security.py            bearer auth, roles, review limits
  schemas.py             pydantic contracts (normalized report, recommendation, review)
  genai/                 llm.py (Gemini), intake.py, guard.py (injection/PII), rag.py (policy index)
  tools/                 evidence.py (read-only tools), mcp_server.py (MCP adapter)
  agents/                specialists.py (shared logic), langgraph_runtime.py, adk_runtime.py, base.py
  data/                  fixtures.json, policies/*.md (synthetic)
ui/streamlit_app.py      customer / analyst / auditor portal
scripts/                 run_demo.py, compare_runtimes.py
tests/                   pytest suite
docs/                    architecture, comparison, Devin record, evidence/
```
