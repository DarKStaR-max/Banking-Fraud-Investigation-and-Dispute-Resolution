"""Framework-agnostic specialist agents.

Each agent takes the shared investigation state (a plain dict) and returns a partial state
update. LangGraph wraps them as graph nodes; Google ADK wraps them as BaseAgent subclasses.
Sharing this logic is what makes cross-runtime parity testable: the frameworks differ in
orchestration, state handling, checkpointing and the human gate, not in evidence rules.

None of these agents decide fraud, move money or change account state."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from ..genai.guard import output_violations
from ..genai.intake import extract_complaint
from ..genai.llm import LLMUnavailable, generate_text
from ..schemas import (
    CaseCreate,
    Contradiction,
    Indicator,
    IntakeResult,
    MissingEvidence,
    PolicyResult,
    Recommendation,
    Role,
    Route,
    ToolResult,
    TraceStep,
    utcnow,
)
from ..tools import evidence as tools

HIGH_VALUE_INR = 25_000
SUPERVISOR_VALUE_INR = 100_000
DUPLICATE_WINDOW_MIN = 10
NEW_BENEFICIARY_WINDOW_MIN = 60
FRAUD_ROUTE_MIN_SCORE = 40
FRAUD_SIGNALS = {"UNRECOGNIZED_DEVICE", "LOCATION_MISMATCH", "SOCIAL_ENGINEERING_REPORTED", "NEW_DEVICE_LOGIN"}


def _step(agent: str, started: str, tool_results: list[ToolResult], summary: str) -> dict[str, Any]:
    return TraceStep(
        agent=agent,
        started_at=started,
        finished_at=utcnow(),
        tools=[
            {"tool": r.tool, "status": r.status, "source_ids": r.source_ids, "attempts": r.attempts, "error": r.error}
            for r in tool_results
        ],
        output_summary=summary,
    ).model_dump()


def _ev(state: dict, tool: str) -> dict | None:
    result = state.get("evidence", {}).get(tool)
    return result["data"] if result and result["status"] == "ok" else None


# ---------------------------------------------------------------- 1. intake


def intake_agent(state: dict) -> dict:
    started = utcnow()
    if state.get("intake"):
        intake = IntakeResult.model_validate(state["intake"])
        note = "validated pre-extracted intake"
    else:
        case = state["case"]
        intake = extract_complaint(
            CaseCreate(
                customer_id=case["customer_id"],
                transaction_id=case["transaction_id"],
                complaint_text=case["complaint_text"],
                allegation_type=case.get("allegation_type"),
                reported_location=case.get("reported_location"),
            )
        )
        note = f"extracted via {intake.extraction_method}"
    summary = f"{note}; allegation={intake.allegation_type}; unknowns={len(intake.unknown_fields)}; flags={intake.validation_flags}"
    return {"intake": intake.model_dump(), "trace": [_step("complaint_intake_agent", started, [], summary)]}


# ---------------------------------------------------------------- 2. transaction + device


def transaction_device_agent(state: dict) -> dict:
    started = utcnow()
    case = state["case"]
    txn = tools.get_transaction(case["transaction_id"], case["customer_id"])
    results = [txn]
    if txn.status == "ok":
        results.append(tools.get_device_and_auth(case["transaction_id"], case["customer_id"]))
    evidence = {r.tool: r.model_dump() for r in results}
    summary = "; ".join(f"{r.tool}={r.status}" for r in results)
    return {"evidence": evidence, "trace": [_step("transaction_device_evidence_agent", started, results, summary)]}


# ---------------------------------------------------------------- 3. risk + history


def risk_history_agent(state: dict) -> dict:
    started = utcnow()
    case = state["case"]
    hist_result = tools.get_customer_history(case["customer_id"], case["transaction_id"])
    evidence = {**state.get("evidence", {}), hist_result.tool: hist_result.model_dump()}
    view = {**state, "evidence": evidence}

    intake = IntakeResult.model_validate(state["intake"])
    facts = intake.facts
    txn, dev, hist = _ev(view, "get_transaction"), _ev(view, "get_device_and_auth"), _ev(view, "get_customer_history")
    indicators: list[Indicator] = []
    contradictions: list[Contradiction] = []
    missing: list[MissingEvidence] = []

    for tool_name in ("get_transaction", "get_device_and_auth", "get_customer_history"):
        r = evidence.get(tool_name)
        if r is None:
            if tool_name == "get_device_and_auth":
                missing.append(MissingEvidence(item=tool_name, reason="Not queried: transaction evidence unavailable"))
            continue
        if r["status"] != "ok":
            missing.append(
                MissingEvidence(item=tool_name, reason=f"{r['status']}: {r.get('error')}", blocking=tool_name == "get_transaction")
            )

    if txn:
        txn_src = txn["source_id"]
        amount = txn["amount"]
        reported = facts.customer_reported_location
        if reported and txn.get("location_city") and reported.lower() != txn["location_city"].lower():
            indicators.append(Indicator(
                code="LOCATION_MISMATCH",
                description=f"Customer reports being in {reported}; transaction is associated with {txn['location_city']}.",
                evidence_ids=[txn_src], weight=20,
            ))
        elif not reported and intake.allegation_type in ("UNAUTHORIZED",):
            missing.append(MissingEvidence(item="customer_reported_location", reason="Customer location not provided"))

        if amount >= SUPERVISOR_VALUE_INR:
            indicators.append(Indicator(
                code="VERY_HIGH_VALUE", description=f"Amount INR {amount:,.0f} is at or above INR {SUPERVISOR_VALUE_INR:,}.",
                evidence_ids=[txn_src], weight=35,
            ))
        elif amount >= HIGH_VALUE_INR:
            indicators.append(Indicator(
                code="HIGH_VALUE", description=f"Amount INR {amount:,.0f} is at or above INR {HIGH_VALUE_INR:,}.",
                evidence_ids=[txn_src], weight=20,
            ))

        ben = txn.get("beneficiary")
        if ben and ben.get("is_new") and ben.get("added_at"):
            mins = (datetime.fromisoformat(txn["timestamp"]) - datetime.fromisoformat(ben["added_at"])).total_seconds() / 60
            if 0 <= mins <= NEW_BENEFICIARY_WINDOW_MIN:
                indicators.append(Indicator(
                    code="NEW_BENEFICIARY",
                    description=f"Beneficiary {ben['beneficiary_id']} was added {mins:.0f} minutes before the transfer.",
                    evidence_ids=[txn_src], weight=20,
                ))

        if facts.amount_mentioned and abs(facts.amount_mentioned - amount) > 1:
            contradictions.append(Contradiction(
                code="AMOUNT_MISMATCH",
                description=f"Complaint mentions INR {facts.amount_mentioned:,.0f}; transaction amount is INR {amount:,.0f}.",
                evidence_ids=[txn_src],
            ))
        if facts.card_in_possession and txn.get("card_present"):
            contradictions.append(Contradiction(
                code="CARD_PRESENT_WHILE_IN_POSSESSION",
                description="Customer reports holding the card, and the transaction was card-present.",
                evidence_ids=[txn_src],
            ))

    if dev:
        device, auth, logins = dev.get("device"), dev.get("authentication"), dev.get("recent_logins", [])
        if device and not device.get("recognized"):
            indicators.append(Indicator(
                code="UNRECOGNIZED_DEVICE",
                description=f"Device {device['device_id']} is not recognized for this customer (first seen {device['first_seen']}).",
                evidence_ids=[device["source_id"]], weight=25,
            ))
        unrecognized_logins = [l for l in logins if device and l["device_id"] == device["device_id"] and not device.get("recognized")]
        if unrecognized_logins:
            indicators.append(Indicator(
                code="NEW_DEVICE_LOGIN",
                description=f"Login from the unrecognized device in {unrecognized_logins[0]['city']} shortly before the payment "
                            f"({unrecognized_logins[0]['result']}).",
                evidence_ids=[l["source_id"] for l in unrecognized_logins], weight=10,
            ))
        if auth is None:
            missing.append(MissingEvidence(item="authentication_event", reason="No authentication event linked to transaction"))
        elif auth.get("confirmed") is not True:
            indicators.append(Indicator(
                code="AUTH_NOT_CONFIRMED",
                description=f"{auth['method']} authentication status is {auth['status']}; not confirmed by issuer.",
                evidence_ids=[auth["source_id"]], weight=15,
            ))
            missing.append(MissingEvidence(
                item="issuer_authentication_confirmation",
                reason=f"Authentication {auth['auth_event_id']} is {auth['status']}; issuer logs must be requested.",
            ))
        elif intake.allegation_type in ("UNAUTHORIZED", "SUSPICIOUS") and device and device.get("recognized"):
            contradictions.append(Contradiction(
                code="AUTH_VERIFIED_ON_RECOGNIZED_DEVICE",
                description=f"{auth['method']} was verified on recognized device {device['device_id']}, which contrasts with the claim.",
                evidence_ids=[auth["source_id"], device["source_id"]],
            ))

    if hist:
        disputes = hist.get("prior_disputes", [])
        if disputes:
            indicators.append(Indicator(
                code="PRIOR_DISPUTES",
                description=f"{len(disputes)} prior dispute(s) on record.",
                evidence_ids=[d["source_id"] for d in disputes], weight=10,
            ))
        dupes = [r for r in hist.get("related_transactions", []) if r["minutes_apart"] <= DUPLICATE_WINDOW_MIN]
        if dupes and txn:
            indicators.append(Indicator(
                code="DUPLICATE_PATTERN",
                description="Same merchant, amount and card charged "
                            + ", ".join(f"{d['transaction_id']} ({d['minutes_apart']} min apart)" for d in dupes) + ".",
                evidence_ids=[txn["source_id"], *(d["source_id"] for d in dupes)], weight=30,
            ))
        elif intake.allegation_type == "DUPLICATE":
            contradictions.append(Contradiction(
                code="NO_DUPLICATE_FOUND",
                description=f"No matching charge within {DUPLICATE_WINDOW_MIN} minutes was found.",
                evidence_ids=[hist["profile"]["source_id"]],
            ))
        se_conf = [c for c in hist.get("verified_confirmations", []) if any(k in c["statement"].lower() for k in ("caller", "otp", "remote access"))]
        if se_conf:
            indicators.append(Indicator(
                code="SOCIAL_ENGINEERING_REPORTED",
                description="Verified customer confirmation reports an unsolicited request for credentials.",
                evidence_ids=[c["source_id"] for c in se_conf], weight=15,
            ))

    for field in intake.unknown_fields:
        missing.append(MissingEvidence(item=f"complaint:{field}", reason="Not stated in complaint"))

    summary = (
        f"indicators={[i.code for i in indicators]}; contradictions={[c.code for c in contradictions]}; "
        f"missing={len(missing)} (no fraud verdict produced)"
    )
    return {
        "evidence": {hist_result.tool: hist_result.model_dump()},
        "indicators": [i.model_dump() for i in indicators],
        "contradictions": [c.model_dump() for c in contradictions],
        "missing_evidence": [m.model_dump() for m in missing],
        "trace": [_step("risk_indicator_history_agent", started, [hist_result], summary)],
    }


# ---------------------------------------------------------------- 4. policy


def build_policy_query(state: dict) -> str:
    intake = state["intake"]
    txn = _ev(state, "get_transaction") or {}
    channel = {"CARD_ONLINE": "card-not-present online card payment", "CARD_POS": "card-present payment",
               "DIGITAL_TRANSFER": "digital transfer UPI IMPS beneficiary"}.get(txn.get("channel", ""), "")
    terms = {
        "LOCATION_MISMATCH": "location mismatch", "UNRECOGNIZED_DEVICE": "unrecognized device",
        "NEW_DEVICE_LOGIN": "login new device", "AUTH_NOT_CONFIRMED": "authentication OTP not confirmed",
        "HIGH_VALUE": "high-value threshold priority", "VERY_HIGH_VALUE": "supervisor review high-value",
        "NEW_BENEFICIARY": "new beneficiary added", "SOCIAL_ENGINEERING_REPORTED": "social engineering caller OTP",
        "DUPLICATE_PATTERN": "duplicate charge same merchant same amount", "PRIOR_DISPUTES": "prior disputes",
    }
    parts = [intake["allegation_type"].lower(), channel, *(terms.get(i["code"], "") for i in state.get("indicators", []))]
    return " ".join(p for p in parts if p).strip()


def policy_agent(state: dict) -> dict:
    started = utcnow()
    query = build_policy_query(state)
    result = tools.search_policy(query, state["intake"]["allegation_type"])
    if result.status == "unavailable":
        policy = PolicyResult(status="unavailable", query=query, reason=result.error)
    else:
        policy = PolicyResult.model_validate(result.data)
    summary = f"policy={policy.status}; citations={[c.chunk_id for c in policy.citations]}"
    return {"policy": policy.model_dump(), "trace": [_step("policy_retrieval_agent", started, [result], summary)]}


# ---------------------------------------------------------------- 5. reporting


def _recommend(state: dict) -> Recommendation:
    intake = state["intake"]
    allegation = intake["allegation_type"]
    indicators = [Indicator.model_validate(i) for i in state.get("indicators", [])]
    missing = [MissingEvidence.model_validate(m) for m in state.get("missing_evidence", [])]
    policy = PolicyResult.model_validate(state["policy"])
    txn_status = state.get("evidence", {}).get("get_transaction", {}).get("status", "unavailable")
    txn = _ev(state, "get_transaction") or {}
    codes = {i.code for i in indicators}
    score = min(100, sum(i.weight for i in indicators))
    citations = [c.chunk_id for c in policy.citations]
    cite = f" [policy: {', '.join(citations)}]" if citations else ""
    rationale: list[str] = []

    if txn_status != "ok":
        route = Route.EVIDENCE_REQUEST_QUEUE
        rationale.append(f"Transaction evidence is {txn_status}; core facts cannot be verified, so evidence must be requested.")
    elif policy.status != "found":
        route = Route.MANUAL_POLICY_REVIEW
        rationale.append(f"Policy retrieval {policy.status}: {policy.reason} The system abstains from a policy-based route.")
    elif allegation == "DUPLICATE" and "DUPLICATE_PATTERN" in codes and not (codes & FRAUD_SIGNALS):
        route = Route.DUPLICATE_PAYMENT_QUEUE
        rationale.append(f"Duplicate-charge pattern found with no fraud signals; merchant reconciliation route.{cite}")
    elif allegation in ("UNAUTHORIZED", "SUSPICIOUS") and score >= FRAUD_ROUTE_MIN_SCORE:
        route = Route.FRAUD_INVESTIGATION_QUEUE
        rationale.append(f"Risk indicators total {score} (threshold {FRAUD_ROUTE_MIN_SCORE}); policy requires fraud investigation routing.{cite}")
    elif any(m.blocking for m in missing):
        route = Route.EVIDENCE_REQUEST_QUEUE
        rationale.append("Blocking evidence is missing; additional evidence must be requested before routing.")
    else:
        route = Route.DISPUTE_RESOLUTION_QUEUE
        rationale.append(f"Indicators total {score}, below the fraud routing threshold; standard dispute review.{cite}")

    for i in indicators:
        rationale.append(f"{i.code} (+{i.weight}): {i.description} [evidence: {', '.join(i.evidence_ids)}]")
    for c in state.get("contradictions", []):
        rationale.append(f"CONTRADICTION {c['code']}: {c['description']} [evidence: {', '.join(c['evidence_ids'])}]")
    if intake.get("injection_suspected"):
        rationale.append("Complaint text contained instruction-like content; it was treated as data and flagged for the analyst.")

    priority = "P1" if score >= 60 else "P2" if score >= 30 else "P3"
    if route in (Route.EVIDENCE_REQUEST_QUEUE, Route.MANUAL_POLICY_REVIEW) and priority == "P3":
        priority = "P2"
    needs_supervisor = (txn.get("amount") or 0) >= SUPERVISOR_VALUE_INR or "SOCIAL_ENGINEERING_REPORTED" in codes
    return Recommendation(
        recommended_route=route,
        review_priority=priority,
        priority_score=score,
        rationale=rationale,
        required_reviewer_role=Role.FRAUD_SUPERVISOR if needs_supervisor else Role.FRAUD_ANALYST,
    )


NARRATIVE_SYSTEM_PROMPT = """You write concise investigator briefing notes for FinTrust Bank (synthetic training system).
Use ONLY the facts in the JSON provided. Cite evidence IDs and policy chunk IDs in square brackets.
You must NOT state or imply that fraud occurred or did not occur, and must NOT claim any refund, reversal,
freeze or block has been or will be performed. State that a human analyst must decide. Max 150 words."""


def _template_narrative(state: dict, rec: Recommendation) -> str:
    intake = state["intake"]
    lines = [
        f"Case {state['case']['case_id']}: {intake['summary']}",
        f"Recommended route: {rec.recommended_route.value} (priority {rec.review_priority}, score {rec.priority_score}).",
    ]
    if state.get("indicators"):
        lines.append("Observed indicators: " + "; ".join(
            f"{i['code']} [{', '.join(i['evidence_ids'])}]" for i in state["indicators"]))
    if state.get("contradictions"):
        lines.append("Contradictions: " + "; ".join(c["code"] for c in state["contradictions"]))
    blocking = [m["item"] for m in state.get("missing_evidence", []) if not m["item"].startswith("complaint:")]
    if blocking:
        lines.append("Missing evidence: " + ", ".join(blocking) + ".")
    policy = state["policy"]
    if policy["status"] == "found":
        lines.append("Policy basis: " + "; ".join(f"{c['doc_id']} v{c['version']} §{c['section']}" for c in policy["citations"]) + ".")
    else:
        lines.append(f"Policy: abstained - {policy.get('reason')}")
    lines.append("No fraud determination has been made and no account action has been taken; an authorized analyst must decide.")
    return "\n".join(lines)


def reporting_agent(state: dict) -> dict:
    started = utcnow()
    rec = _recommend(state)
    narrative, method = _template_narrative(state, rec), "template"
    if not state["intake"].get("injection_suspected"):
        try:
            payload = {k: state.get(k) for k in ("intake", "indicators", "contradictions", "missing_evidence")}
            payload["policy_citations"] = [
                {k: c[k] for k in ("chunk_id", "section", "text")} for c in state["policy"].get("citations", [])
            ]
            payload["recommendation"] = rec.model_dump(mode="json")
            generated = generate_text(NARRATIVE_SYSTEM_PROMPT, json.dumps(payload, default=str))
            if not output_violations(generated):
                narrative, method = generated, "gemini"
        except LLMUnavailable:
            pass

    evidence_ids = sorted(
        {sid for r in state.get("evidence", {}).values() for sid in r.get("source_ids", []) if r.get("tool") != "search_policy"}
        | {c["chunk_id"] for c in state["policy"].get("citations", [])}
    )
    summary = f"route={rec.recommended_route.value}; priority={rec.review_priority}; human_review=required; narrative={method}"
    return {
        "recommendation": rec.model_dump(mode="json"),
        "narrative": narrative,
        "narrative_method": method,
        "evidence_ids": evidence_ids,
        "trace": [_step("reporting_recommendation_agent", started, [], summary)],
    }


# ---------------------------------------------------------------- 6. post-review disposition


class HumanReviewRequired(PermissionError):
    pass


def disposition_agent(state: dict, review: dict | None) -> dict:
    """Runs only after an authorized human decision. Refuses to proceed without one."""
    started = utcnow()
    required = {"reviewer_id", "reviewer_role", "decision", "final_route", "rationale", "review_id"}
    if not review or not required <= review.keys():
        raise HumanReviewRequired("A recorded human review decision is required before routing")
    if review["reviewer_role"] not in (Role.FRAUD_ANALYST.value, Role.FRAUD_SUPERVISOR.value):
        raise HumanReviewRequired("Reviewer is not authorized")
    Route(review["final_route"])
    summary = (
        f"human decision {review['decision']} by {review['reviewer_id']} ({review['reviewer_role']}); "
        f"final_route={review['final_route']}; no automated financial action taken"
    )
    return {
        "disposition": {
            "final_route": review["final_route"],
            "decision": review["decision"],
            "reviewer_id": review["reviewer_id"],
            "review_id": review["review_id"],
            "automated_action_taken": False,
            "finalized_at": utcnow(),
        },
        "trace": [_step("human_review_compliance_control", started, [], summary)],
    }


def assemble_report_fields(state: dict) -> dict:
    """Extracts the normalized report fields from a completed pre-review state."""
    return {
        "case_id": state["case"]["case_id"],
        "intake": state["intake"],
        "evidence": state.get("evidence", {}),
        "indicators": state.get("indicators", []),
        "contradictions": state.get("contradictions", []),
        "missing_evidence": state.get("missing_evidence", []),
        "policy": state["policy"],
        "recommendation": state["recommendation"],
        "narrative": state["narrative"],
        "narrative_method": state["narrative_method"],
        "evidence_ids": state.get("evidence_ids", []),
        "trace": state.get("trace", []),
    }


def merge_update(state: dict, update: dict) -> dict:
    """Applies an agent update with the same semantics as the LangGraph reducers:
    `evidence` is merged by tool name and `trace` is appended; other keys overwrite."""
    merged = dict(state)
    for key, value in update.items():
        if key == "evidence":
            merged["evidence"] = {**state.get("evidence", {}), **value}
        elif key == "trace":
            merged["trace"] = [*state.get("trace", []), *value]
        else:
            merged[key] = value
    return merged
