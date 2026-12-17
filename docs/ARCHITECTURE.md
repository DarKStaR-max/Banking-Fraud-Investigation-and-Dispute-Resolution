# Architecture

## Layers

| Layer | Implementation |
|---|---|
| Presentation | `ui/streamlit_app.py`. Customers submit complaints and see a status-only view. Analysts and supervisors work the review queue, briefings, citations, evidence and agent traces, and record decisions. Auditors view the audit trail and verify the hash chain. |
| Microservice | `fintrust/api/main.py` (FastAPI). Pydantic validation (`extra="forbid"`, ID regexes, length limits, control-character rejection), bearer auth, security headers, uniform error bodies. |
| Service | `fintrust/service.py`. Ownership checks, role checks, supervisor routing, review authority limits, four-eyes control, single immutable review per case, audit writes. |
| GenAI knowledge | `genai/intake.py` (Gemini structured output with `response_schema`, or rule-based fallback), `genai/guard.py` (prompt-injection flags, card/OTP/email redaction, output guard against verdicts/actions), `genai/rag.py` (section-level chunking, Gemini or TF-IDF embeddings, relevance threshold, allegation applicability filter, abstention). |
| Orchestration | `agents/langgraph_runtime.py`, `agents/adk_runtime.py`, both implementing `agents/base.InvestigationRuntime`. |
| Agents & evidence | `agents/specialists.py` (shared specialist logic), `tools/evidence.py` (read-only tools), `tools/mcp_server.py` (MCP adapter). |
| Review, audit & engineering | `reviews` table (immutable via triggers), `audit_events` (append-only triggers + SHA-256 hash chain, `/audit/verify`). Devin record in `DEVIN_ENGINEERING_ASSIGNMENT.md`. |

## Workflow

1. The customer (or an analyst on their behalf) calls `POST /cases`.
2. FastAPI validates the payload. The service checks ownership and role, rejects duplicate case IDs and creates the case (`CASE_CREATED`).
3. Intake extracts facts and unknowns into `IntakeResult`. Injection attempts are flagged (`PROMPT_INJECTION_FLAGGED`) and PII is redacted before storage.
4. The selected runtime runs: intake → transaction/device evidence → risk/history → policy RAG → reporting.
5. Specialists reconcile indicators, contradictions and missing evidence. Policy RAG attaches `doc_id/version/section/chunk_id` citations or abstains.
6. Reporting produces a normalized `InvestigationReport`: route, priority, score, evidence IDs and a rationale with citations. `requires_human_review` is `Literal[True]`, `automated_action_taken` is `Literal[False]` and `fraud_determination` is `NOT_DETERMINED_HUMAN_REVIEW_REQUIRED`.
7. The run pauses (`HUMAN_REVIEW_REQUIRED`). An authorized analyst records APPROVE or REJECT with a rationale (`HUMAN_REVIEW_RECORDED`), and the runtime resumes to the disposition step.
8. The case is set to `ROUTED` (`CASE_ROUTED`). Every tool call, retrieval and recommendation is an audit event.

## Routing rules (deterministic, explainable)

The LLM never chooses the route. It only extracts facts and writes the narrative, so injected text cannot change routing.

| Condition (in order) | Route |
|---|---|
| Transaction evidence not `ok` (outage / not found / denied) | EVIDENCE_REQUEST_QUEUE |
| Policy retrieval abstained or unavailable | MANUAL_POLICY_REVIEW |
| DUPLICATE + duplicate pattern + no fraud signals | DUPLICATE_PAYMENT_QUEUE |
| UNAUTHORIZED/SUSPICIOUS and indicator score ≥ 40 | FRAUD_INVESTIGATION_QUEUE |
| Blocking evidence missing | EVIDENCE_REQUEST_QUEUE |
| Otherwise | DISPUTE_RESOLUTION_QUEUE |

Priority: score ≥ 60 → P1, ≥ 30 → P2, else P3 (evidence/policy routes are at least P2). Supervisor review is required for
amounts ≥ ₹100,000 or social-engineering indicators (POL-CARD-DISPUTE §4, POL-DIGITAL-TRANSFER §4).

| Indicator | Weight | Source |
|---|---|---|
| LOCATION_MISMATCH | 20 | reported location vs transaction location |
| UNRECOGNIZED_DEVICE | 25 | device intelligence |
| NEW_DEVICE_LOGIN | 10 | login events ≤ 2h before transaction |
| AUTH_NOT_CONFIRMED | 15 | authentication service |
| HIGH_VALUE / VERY_HIGH_VALUE | 20 / 35 | ≥ ₹25,000 / ≥ ₹100,000 |
| NEW_BENEFICIARY | 20 | beneficiary added ≤ 60 min before |
| SOCIAL_ENGINEERING_REPORTED | 15 | verified customer confirmation |
| DUPLICATE_PATTERN | 30 | same merchant/amount ≤ 10 min |
| PRIOR_DISPUTES | 10 | dispute history |

Contradictions: AUTH_VERIFIED_ON_RECOGNIZED_DEVICE, AMOUNT_MISMATCH, CARD_PRESENT_WHILE_IN_POSSESSION, NO_DUPLICATE_FOUND.

## Safe handling of unavailable information

- Tools retry (2 attempts) and then return `status="unavailable"` with empty `data`. Nothing is inferred from a missing tool.
- `not_found` and `denied` (transaction belongs to someone else) return no data, so nothing leaks into the report.
- Missing evidence is listed explicitly, and blocking items force EVIDENCE_REQUEST_QUEUE.
- RAG abstains below the relevance threshold or when no applicable policy exists. The route becomes MANUAL_POLICY_REVIEW.
- If a runtime crashes, the case is marked `INVESTIGATION_FAILED` for manual handling and an audit event is written.
- If Gemini fails or is not configured, the deterministic fallback is used and the method is recorded (`extraction_method`, `narrative_method`).

## Security controls

Bearer tokens are stored as SHA-256 digests and compared in constant time. Roles: customer, fraud_analyst, fraud_supervisor, auditor.
Customers only see their own cases, through a status-only view (POL-CARD-DISPUTE §6). Requests for other customers' cases return 404, and every
denial is audited. Other controls: four-eyes (the creator cannot review), per-analyst review limits, supervisor-only cases, one immutable review per case, strict
schemas (unknown fields rejected), PII redaction before persistence, prompt-injection flagging, output guardrails on generated text,
read-only tools with MCP `readOnlyHint`, append-only and tamper-evident audit.
