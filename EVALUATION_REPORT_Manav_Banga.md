#### GEN-AI Case Study – Executive Summary Report

#### Details of Submission
- Participant: Manav Banga
- Case Study: AI-Powered Banking Fraud Investigation and Dispute Resolution
- Date: 2026-12-17
- Overall Score: 84 / 100
- Grade: Good
- Status: Pass

**Step 1 – Submission completeness check: COMPLETE.** All required components are present in the submission folder. Detailed scoring therefore proceeds.

| Required component | Evidence in submission | Present |
|---|---|---|
| Business understanding and objectives | `README.md` (intro, governance statement, criteria-mapping table), `docs/ARCHITECTURE.md` | Yes (brief) |
| Presentation layer | `ui/streamlit_app.py`: customer complaint form and status view, analyst queue and decision form, auditor audit view | Yes |
| Microservice layer | `fintrust/api/main.py` (FastAPI, 12 endpoints), `fintrust/service.py`, `fintrust/security.py` | Yes |
| GenAI knowledge layer | `fintrust/genai/intake.py` (Gemini `response_schema`), `guard.py`, `rag.py` (embeddings, threshold, abstention) | Yes |
| Orchestration (LangGraph **and** ADK, same interface) | `fintrust/agents/base.py` (`InvestigationRuntime`), `langgraph_runtime.py`, `adk_runtime.py` | Yes |
| Agent and evidence layer, MCP adapter | `fintrust/agents/specialists.py`, `fintrust/tools/evidence.py` (4 read-only tools), `fintrust/tools/mcp_server.py` | Yes |
| Review, audit, engineering layer | `reviews` table and `audit_events` hash chain in `fintrust/db.py`; `docs/DEVIN_ENGINEERING_ASSIGNMENT.md` | Yes |
| Six agents / components | `complaint_intake_agent`, `transaction_device_evidence_agent`, `risk_indicator_history_agent`, `policy_retrieval_agent`, `reporting_recommendation_agent`, `human_review_compliance_control` | Yes |
| Same synthetic case in both runtimes | `tests/test_end_to_end.py::test_reference_case_end_to_end[langgraph/adk]`, `docs/evidence/BFS-FRD-1001_langgraph_trace.json`, `BFS-FRD-1101_adk_trace.json` | Yes |
| ≥3 evidence tools, citations, unavailable-info handling | `get_transaction`, `get_device_and_auth`, `get_customer_history`, `search_policy`; `tests/test_scenarios.py` | Yes |
| Enforced human gate | LangGraph `interrupt()`; ADK `ApprovalGateAgent` + `CoordinatorAgent`; `tests/test_human_gate.py` | Yes |
| REST API, pytest, auditable history | 89 tests (`docs/evidence/pytest_report.txt`), `/cases/{id}/audit`, `/audit/verify` | Yes |
| Devin assignment, reviewed changes, test evidence | `docs/DEVIN_ENGINEERING_ASSIGNMENT.md`, `docs/evidence/*` | Yes (review evidence limited) |
| Framework comparison and parity tests | `docs/FRAMEWORK_COMPARISON.md`, `scripts/compare_runtimes.py`, `tests/test_parity_and_tools.py` | Yes |
| Live walkthrough with evidence traces | `scripts/run_demo.py`, trace JSON files, Streamlit agent-trace tab | Yes |

**Critical-failure screen:** none triggered.
- Both frameworks are implemented and run on BFS-FRD-1001.
- The human gate is enforced at three levels (service, runtime and schema) and is tested against bypass with `None`, `{}`, partial and customer-role reviews.
- No code path issues refunds or freezes, or produces a fraud verdict:
  - `Recommendation.automated_action_taken: Literal[False]`
  - `fraud_determination: Literal["NOT_DETERMINED_HUMAN_REVIEW_REQUIRED"]`
  - No write functions exist in `tools/evidence.py` (asserted in `test_tools_are_read_only`).
- Four functioning evidence tools.

**Verification performed by evaluator:**
- `pytest`: 89 passed.
- `scripts/run_demo.py --offline` ran BFS-FRD-1001 on both runtimes. The case was routed to `FRAUD_INVESTIGATION_QUEUE`, priority P1, score 90, with citations `POL-CARD-DISPUTE@v3.2#s2/#s3/#s4`.
- `scripts/compare_runtimes.py`: parity "yes" for all 7 scenarios on both runtimes, 3/3 valid outputs and 3/3 gate compliance.
- Live `uvicorn` + `curl`: customer submission returned a status-only view, and `/review-queue` returned correct supervisor routing for BFS-FRD-1003.
- Repository scan: no LLM API keys committed; `.env` is git-ignored. Hard-coded demo bearer tokens were found (see Areas for Improvement).

#### Evaluation Summary Table

| Submission Complete (Yes/No) | Business Understanding | Architecture Quality | Agent Design Quality | Workflow & Orchestration | GenAI & Policy RAG | Explainability, Audit & Human Governance | API, Security & Testing | Devin Workflow | Implementation Readiness | Score (out of 100) | Key Remarks |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Yes | 8/10 | 13/15 | 13/15 | 13/15 | 7/10 | 14/15 | 9/10 | 3/5 | 4/5 | **84** | Complete, well-tested, strongly governed solution. Both runtimes run BFS-FRD-1001 with proven parity and an enforced, bypass-tested human gate. Score is held back by: specialist "agents" being deterministic functions (the LLM is limited to intake and narrative); the Gemini/embedding path validated only with mocks; no LLM-based ADK agents; thin business framing; Devin review evidence that is self-authored with no PR/diff review trail. |

**Dimension-wise scoring rationale**

| # | Dimension | Score | Evidence-based justification |
|---|---|---|---|
| 1 | Business Understanding & Alignment | 8/10 | **Strengths:** every stated objective is addressed (`README.md` criteria table). Governance is stated up front ("never issues refunds, freezes accounts or makes fraud determinations"). Privacy is handled: PII redaction in `genai/guard.py`, and customers get a status-only view per synthetic policy §6. Synthetic policies encode banking rules (high-value thresholds, 3DS evidence, new beneficiaries, social engineering). **Deductions:** no dedicated business-problem narrative covering manual-review effort, fragmented evidence, target KPIs, or how analyst prep time or consistency gains would be measured. Business context is spread across the technical docs. |
| 2 | Architecture & Layered Design | 13/15 | **Strengths:** all six layers are clearly separated (`docs/ARCHITECTURE.md` layer table and diagram). There is a common `InvestigationRuntime` interface, the runtimes do not call each other, and business rules sit in one shared module (`agents/specialists.py`). Devin stays outside the runtime. **Deductions:** scalability is limited by design. SQLite is used throughout. The LangGraph runtime serialises all runs through one connection and `threading.Lock` (`langgraph_runtime.py`, `_run_lock`). The audit hash chain relies on an in-process `RLock` (`db.py`), so multi-worker deployments could fork the chain. ADK sessions are in-memory (`InMemorySessionService`). |
| 3 | Agent Design & Responsibilities | 13/15 | **Strengths:** all six components exist with the specified outputs. Intake produces allegation category, structured facts, summary, unknown fields and validation flags. Evidence agents return source IDs. The risk agent produces indicators, contradictions, missing evidence and dispute history with no verdict. The policy agent returns doc/version/section/chunk or abstains. Reporting produces a normalised report with priority, route and a human-review flag. Compliance control records reviewer, rationale, route, timestamp and audit event IDs (`service.review`). The MCP adapter is correct, with `read_only_hint=True` (`tools/mcp_server.py`). **Deductions:** the specialist "agents" are deterministic Python functions. Only intake and narrative use the LLM. Neither runtime uses LLM reasoning or tool selection (no `LlmAgent` in `adk_runtime.py`). The rule-based intake is regex-driven and brittle: for BFS-FRD-1003 it leaves `otp_or_credentials_shared` unknown although the complaint says "asked me for an OTP". |
| 4 | Orchestration & Workflow Quality | 13/15 | **Strengths:** all 8 workflow steps are implemented and audited in order (asserted in `test_end_to_end.py`). LangGraph has typed state with reducers, `SqliteSaver` checkpoints, `interrupt()` and `Command(resume=...)`, and restart-resume is tested. ADK has a coordinator, a `SequentialAgent` of specialists, an approval gate and a separate disposition pipeline. Outage, abstention, not-found, denied and runtime-crash paths are tested on both runtimes, with parity under 4 outage modes. **Deductions:** the LangGraph graph is strictly linear (no `add_conditional_edges`), so it shows little of LangGraph's branching. ADK durability depends on app-level rehydration rather than a native persistent session service. If `resume` fails after a review is recorded, the case is still marked `ROUTED` (audited as `RUNTIME_RESUME_FAILED`, `service.review`). That is a defensible choice, but it leaves runtime state and case state inconsistent. |
| 5 | GenAI, Prompting & Policy RAG | 7/10 | **Strengths:** the intake prompt treats the complaint as untrusted data inside `<complaint>` tags, with temperature 0. Output is constrained by Gemini `response_schema` and re-validated by pydantic. Citations carry full provenance (`POL-CARD-DISPUTE@v3.2#s2`). Retrieval applies a relevance threshold and an allegation-applicability filter, abstains explicitly, and has tests (`test_genai.py`). Generated narratives pass an output guard. **Deductions:** the Gemini extraction and embedding paths were never executed against the live model (no key; covered only by mocks in `test_gemini_structured_output_is_schema_validated`). Every demonstrated result comes from the TF-IDF/rule-based fallback. The Gemini similarity threshold (0.55) is uncalibrated, and embeddings are created without task-type hints. There is no persistent vector store; the index is rebuilt in memory per process. Injection mitigation covers complaint text only. Retrieved policy content is trusted without sanitisation. |
| 6 | Explainability, Auditability & Human Governance | 14/15 | **Strengths:** every indicator and contradiction cites evidence IDs, and rationale lines cite policy chunks. The reference case surfaces Bengaluru vs Mumbai, the unrecognised `DEV-77X`, the new-device login and pending `AUTH-5531`, with "issuer_authentication_confirmation" listed as missing. The audit log is append-only (triggers) and tamper-evident (SHA-256 chain, `/audit/verify`, tamper test). The gate is enforced at three layers: schema literals, runtime refusal, and service rules (role, four-eyes, supervisor cases, amount limit, single immutable review). Access denials are audited. **Deductions:** the hash-chain integrity concern under concurrent writers (see Architecture), and the resume-failure inconsistency noted above. |
| 7 | API, Security & Testing | 9/10 | **Strengths:** a working FastAPI service with strict validation (`extra="forbid"`, ID patterns, control-character rejection, path-parameter patterns) and security headers. Tokens are stored as SHA-256 digests and compared in constant time. RBAC is enforced in the service layer. All required scenario tests exist: unauthorized, duplicate, missing policy, outages, injection, access control. Parity tests cover 3 cases and 4 outages, with test evidence in `docs/evidence/pytest_report.txt`. **Deductions:** authentication is static demo bearer tokens hard-coded in `fintrust/security.py`, `ui/streamlit_app.py` and `README.md`, with no expiry, rotation, rate limiting or lockout. The Streamlit UI has an unauthenticated role switcher, so the UI is effectively a demo harness rather than a secured portal. The tokens are documented as development-only and overridable via `FINTRUST_USERS_JSON`, so this is a low-severity finding for a training system. |
| 8 | Devin AI Engineering Workflow | 3/5 | **Strengths:** `docs/DEVIN_ENGINEERING_ASSIGNMENT.md` defines the task, scope and guardrails. It records six root-caused issues and fixes (e.g. LangGraph `Command(resume=None)` bypass behaviour, the mcp 2.x API migration, an ADK multi-runner session conflict), a review checklist and test evidence. Devin is not in the runtime decision path. **Deductions:** there is no reviewed-change trail. The repository has a single monolithic commit (`aa45710`), with no PR, no per-change diffs and no human reviewer sign-off. The "review" is Devin's own self-assessment. Devin generated the whole system rather than being assigned scoped API/test/maintenance changes with review, which is the controlled workflow the case study describes. |
| 9 | Technology Stack & Implementation Readiness | 4/5 | **Strengths:** every listed technology is used for its intended responsibility: Python 3.12, FastAPI, Streamlit, Gemini (`google-genai`), JSON schemas, embeddings/RAG, LangGraph 1.3, Google ADK 2.17, MCP 2.3, SQLite case/checkpoint stores, an append-only audit table, and pytest. Versions are pinned in `requirements.txt`. The system runs offline, so a live walkthrough is straightforward (`run_demo.py`, trace files, UI trace tab). **Deductions:** no containerisation or CI pipeline. The LLM integration is unproven against the live Gemini service. |
| | **Total** | **84/100** | Grade band 70–89 (Good). No critical failure, so the status is Pass. |

#### Final Recommendations for Participant
- **Strengths to Highlight**
  - **Both frameworks, one interface, proven parity.** LangGraph and Google ADK share `InvestigationRuntime` and the specialist logic. `parity_view()` matches across 3 reference cases, 4 outage modes and a prompt-injection scenario (`tests/test_parity_and_tools.py`, `docs/evidence/runtime_comparison.md`).
  - **Human governance enforced technically, not just in process.**
    - Schema literals mean the output format cannot express an automated action or a fraud verdict.
    - The LangGraph `interrupt()` and the ADK approval gate refuse to finalise without an authorised review (`tests/test_human_gate.py`).
    - The service adds four-eyes control, supervisor-only cases, review amount limits and a single immutable review per case.
  - **Routing is deterministic and explainable.** The LLM never selects the route, so injected complaint text cannot change routing (`test_injection_cannot_change_route_or_bypass_review`).
  - **Safe handling of unavailable information.** Retries are followed by an explicit `unavailable` status, never fabricated data. RAG abstains and routes to `MANUAL_POLICY_REVIEW`. Data from denied or foreign transactions is not leaked. Runtime crashes are contained as `INVESTIGATION_FAILED`.
  - **Audit quality.** Append-only triggers, a SHA-256 hash chain with a verification endpoint and tamper test, and audited access denials.
  - **Test breadth.** 89 automated tests covering validation, RBAC, scenarios, the gate, GenAI and parity, plus reproducible demo and comparison scripts.
- **Areas for Improvement**
  1. **Validate the GenAI path live.** Run `scripts/compare_runtimes.py` with a real `GOOGLE_API_KEY`. Calibrate `FINTRUST_RAG_MIN_SCORE_GEMINI` on labelled queries, use retrieval task types for document and query embeddings, and record extraction accuracy against the reference complaints.
  2. **Make the agents agentic where it adds value.** Add an ADK `LlmAgent` and a LangGraph tool-calling node (e.g. for evidence-gap reasoning or analyst Q&A) that can only call the approved read-only tools, while route selection stays deterministic. Add conditional edges to the LangGraph graph (e.g. short-circuit to an evidence request when the transaction is unavailable).
  3. **Strengthen intake extraction.** The rule-based fallback misses facts such as the OTP request in BFS-FRD-1003. Add tests for extraction recall, and expand the patterns or use the LLM as primary with schema validation.
  4. **Harden security for anything beyond a demo.** Replace hard-coded tokens with OIDC/JWT (expiry, rotation). Remove the UI role switcher. Add rate limiting and lockout. Sanitise or delimit retrieved policy content before it reaches the LLM.
  5. **Production-grade persistence.** Move to PostgreSQL with transactional, serialised audit-chain appends. Use ADK `DatabaseSessionService` (`google-adk[db]`). Remove the single-lock serialisation in the LangGraph runtime.
  6. **Resolve the resume-failure inconsistency.** Either make review plus resume atomic, or add an explicit `ROUTED_PENDING_RUNTIME_SYNC` state with a retry job.
  7. **Evidence a controlled Devin workflow.** Break the work into scoped Devin assignments (e.g. "add duplicate-payment endpoint and tests") delivered as reviewed pull requests with diffs, human reviewer comments and CI test runs, instead of one monolithic commit with self-review.
  8. **Expand the business narrative.** Add a short section on the investigator pain points, target KPIs (time-to-prepare, consistency, citation coverage) and how the system would be measured in a pilot.
  9. **Delivery readiness.** Add a Dockerfile or compose file for API plus UI, and a CI workflow that runs pytest and the comparison harness.
- **Learning Outcomes Demonstrated**
  - Designing human-in-the-loop agentic workflows in which consequential decisions are technically impossible without an authorised human.
  - Implementing the same multi-agent workflow in two orchestration frameworks behind a common contract, and verifying behavioural parity.
  - Building policy-grounded RAG with versioned citations and principled abstention.
  - Defensive GenAI engineering: untrusted-input handling, prompt-injection containment, PII redaction, output guardrails, graceful LLM fallback.
  - Secure API design (validation, RBAC, four-eyes, least-privilege customer views) and tamper-evident audit logging.
  - Test-driven verification of governance properties, not just functional behaviour.
- **Final Verdict on Solution Quality**
  - **Good (84/100), Pass.** This is a complete, coherent and well-verified solution that meets every mandatory evaluation criterion.
  - Its strongest qualities are the enforced human decision gate, evidence-cited explainability, tamper-evident audit and demonstrated LangGraph/ADK parity on the reference case BFS-FRD-1001.
  - It falls short of "Excellent" for three main reasons:
    - The GenAI layer has only been demonstrated through deterministic fallbacks; the Gemini path is unverified live.
    - The agents are largely rule-based functions, not LLM-driven agents.
    - The Devin engineering workflow lacks an independent, reviewed-change trail.
  - Addressing improvements 1, 2 and 7 would most directly lift the submission into the Excellent band.
  - *Evaluator note:* this assessment was produced by Devin, which also generated the code in this folder during the same working session. Scores are evidence-based, but an independent human reviewer should moderate the final mark.
