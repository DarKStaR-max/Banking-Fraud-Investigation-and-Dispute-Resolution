"""Case service: orchestrates intake, runtimes, the human decision gate and audit logging.
All authorization rules beyond authentication live here so they apply to every entry point."""

from __future__ import annotations

import json
import logging
import uuid
from functools import lru_cache
from typing import Any

from .agents.base import get_runtime
from .config import get_settings
from .db import Store
from .genai.guard import inspect_complaint
from .genai.intake import extract_complaint
from .schemas import (
    CaseCreate,
    CaseStatus,
    InvestigationReport,
    Principal,
    ReviewDecisionIn,
    Role,
    Route,
    utcnow,
)
from .security import READ_ROLES, STAFF_ROLES, can_review_amount, can_view_case

log = logging.getLogger(__name__)
SYSTEM_ACTOR = ("fintrust-runtime", "system")


class ServiceError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@lru_cache(maxsize=4)
def _store(path: str) -> Store:
    return Store(path)


def get_store() -> Store:
    return _store(get_settings().db_path)


class CaseService:
    def __init__(self, store: Store | None = None):
        self.store = store or get_store()

    # ------------------------------------------------------------ helpers

    def _audit(self, event_type: str, case_id: str | None, actor: Principal | tuple[str, str], **payload: Any) -> str:
        actor_id, role = (actor.user_id, actor.role.value) if isinstance(actor, Principal) else actor
        return self.store.append_audit(event_type, actor_id, role, case_id, payload)

    def _require_case(self, case_id: str, principal: Principal) -> dict:
        case = self.store.get_case(case_id)
        if case is None:
            raise ServiceError(404, "Case not found")
        if not can_view_case(principal, case):
            self._audit("ACCESS_DENIED", case_id, principal, action="view_case")
            raise ServiceError(404 if principal.role == Role.CUSTOMER else 403, "Case not found" if principal.role == Role.CUSTOMER else "Forbidden")
        return case

    @staticmethod
    def _require_role(principal: Principal, roles: set[Role], action: str) -> None:
        if principal.role not in roles:
            raise ServiceError(403, f"Role '{principal.role.value}' is not permitted to {action}")

    def latest_report(self, case: dict) -> InvestigationReport | None:
        if not case.get("latest_run_id"):
            return None
        run = self.store.get_investigation(case["latest_run_id"])
        return InvestigationReport.model_validate_json(run["report_json"]) if run and run["report_json"] else None

    # ------------------------------------------------------------ create + investigate

    def create_case(self, payload: CaseCreate, principal: Principal) -> dict:
        if principal.role == Role.CUSTOMER:
            if payload.customer_id != principal.customer_id:
                self._audit("ACCESS_DENIED", None, principal, action="create_case_for_other_customer",
                            target_customer=payload.customer_id)
                raise ServiceError(403, "Customers may only open cases for their own account")
        elif principal.role not in STAFF_ROLES:
            raise ServiceError(403, f"Role '{principal.role.value}' is not permitted to create cases")

        case_id = payload.case_id or self.store.next_case_id()
        if self.store.get_case(case_id):
            raise ServiceError(409, f"Case {case_id} already exists")

        intake = extract_complaint(payload)
        self.store.insert_case(
            {
                "case_id": case_id,
                "customer_id": payload.customer_id,
                "transaction_id": payload.transaction_id,
                "complaint_text": inspect_complaint(payload.complaint_text).sanitized_text,
                "allegation_type": intake.allegation_type,
                "reported_location": payload.reported_location,
                "intake_json": intake.model_dump_json(),
                "status": CaseStatus.RECEIVED.value,
                "created_by": principal.user_id,
                "created_by_role": principal.role.value,
            }
        )
        self._audit("CASE_CREATED", case_id, principal, customer_id=payload.customer_id,
                    transaction_id=payload.transaction_id, allegation_type=intake.allegation_type)
        self._audit("INTAKE_COMPLETED", case_id, SYSTEM_ACTOR, method=intake.extraction_method,
                    unknown_fields=intake.unknown_fields, validation_flags=intake.validation_flags)
        if intake.injection_suspected:
            self._audit("PROMPT_INJECTION_FLAGGED", case_id, SYSTEM_ACTOR, flags=intake.validation_flags)

        try:
            self.investigate(case_id, payload.runtime or get_settings().default_runtime, principal, _internal=True)
        except ServiceError as exc:
            if exc.status_code != 502:
                raise
        return self.store.get_case(case_id)

    def investigate(self, case_id: str, runtime: str, principal: Principal, _internal: bool = False) -> InvestigationReport:
        if not _internal:
            self._require_role(principal, STAFF_ROLES, "run investigations")
        case = self._require_case(case_id, principal) if not _internal else self.store.get_case(case_id)
        if case["status"] == CaseStatus.ROUTED.value:
            raise ServiceError(409, "Case already routed by a human reviewer; investigations are closed")
        if runtime not in ("langgraph", "adk"):
            raise ServiceError(422, "runtime must be 'langgraph' or 'adk'")

        previous_run = case.get("latest_run_id")
        run_id = f"RUN-{uuid.uuid4().hex[:12].upper()}"
        self.store.insert_investigation(run_id, case_id, runtime)
        self.store.update_case(case_id, status=CaseStatus.INVESTIGATING.value)
        self._audit("INVESTIGATION_STARTED", case_id, principal, run_id=run_id, runtime=runtime)

        case_input = {k: case[k] for k in ("case_id", "customer_id", "transaction_id", "complaint_text",
                                            "allegation_type", "reported_location")}
        try:
            report = get_runtime(runtime).investigate(case_input, json.loads(case["intake_json"]), run_id)
        except Exception as exc:
            log.exception("Investigation %s failed", run_id)
            self.store.update_investigation(run_id, status="FAILED", error=type(exc).__name__)
            self.store.update_case(case_id, status=CaseStatus.INVESTIGATION_FAILED.value)
            self._audit("INVESTIGATION_FAILED", case_id, SYSTEM_ACTOR, run_id=run_id, error=type(exc).__name__)
            raise ServiceError(502, "Investigation runtime failed; case flagged for manual handling") from exc

        for step in report.trace:
            for tool in step.tools:
                self._audit("EVIDENCE_TOOL_CALLED", case_id, SYSTEM_ACTOR, run_id=run_id, agent=step.agent, **tool)
        self._audit(
            "POLICY_RETRIEVED" if report.policy.status == "found" else "POLICY_ABSTAINED", case_id, SYSTEM_ACTOR,
            run_id=run_id, citations=[c.chunk_id for c in report.policy.citations], reason=report.policy.reason,
        )
        rec = report.recommendation
        self._audit("RECOMMENDATION_GENERATED", case_id, SYSTEM_ACTOR, run_id=run_id, runtime=runtime,
                    route=rec.recommended_route.value, priority=rec.review_priority, score=rec.priority_score,
                    evidence_ids=report.evidence_ids, fraud_determination=rec.fraud_determination,
                    automated_action_taken=rec.automated_action_taken)
        self.store.update_investigation(run_id, status=CaseStatus.PENDING_HUMAN_REVIEW.value,
                                        report_json=report.model_dump_json())
        if previous_run:
            self.store.update_investigation(previous_run, status="SUPERSEDED")
        self.store.update_case(case_id, status=CaseStatus.PENDING_HUMAN_REVIEW.value, latest_run_id=run_id,
                               review_priority=rec.review_priority)
        self._audit("HUMAN_REVIEW_REQUIRED", case_id, SYSTEM_ACTOR, run_id=run_id,
                    required_reviewer_role=rec.required_reviewer_role.value)
        return report

    # ------------------------------------------------------------ human decision gate

    def review(self, case_id: str, decision: ReviewDecisionIn, principal: Principal) -> dict:
        self._require_role(principal, STAFF_ROLES, "record review decisions")
        case = self._require_case(case_id, principal)
        if case["status"] != CaseStatus.PENDING_HUMAN_REVIEW.value:
            raise ServiceError(409, f"Case is not awaiting human review (status={case['status']})")
        if principal.user_id == case["created_by"]:
            self._audit("ACCESS_DENIED", case_id, principal, action="review_own_case")
            raise ServiceError(403, "Four-eyes control: the case creator cannot review the same case")

        report = self.latest_report(case)
        rec = report.recommendation
        amount = (report.evidence.get("get_transaction").data.get("amount")
                  if report.evidence.get("get_transaction") and report.evidence["get_transaction"].status == "ok" else None)
        if rec.required_reviewer_role == Role.FRAUD_SUPERVISOR and principal.role != Role.FRAUD_SUPERVISOR:
            self._audit("ACCESS_DENIED", case_id, principal, action="review_requires_supervisor")
            raise ServiceError(403, "This case requires review by a fraud supervisor")
        if not can_review_amount(principal, amount):
            self._audit("ACCESS_DENIED", case_id, principal, action="review_amount_above_limit")
            raise ServiceError(403, "Transaction amount exceeds your review authority")

        recommended = rec.recommended_route
        if decision.decision == "APPROVE":
            if decision.final_route and decision.final_route != recommended:
                raise ServiceError(422, "APPROVE must keep the recommended route; use REJECT to re-route")
            final_route = recommended
        else:
            if not decision.final_route:
                raise ServiceError(422, "REJECT requires final_route")
            if decision.final_route == recommended:
                raise ServiceError(422, "REJECT must select a different route than recommended")
            final_route = decision.final_route

        review_id = f"REV-{uuid.uuid4().hex[:12].upper()}"
        record = {
            "review_id": review_id,
            "case_id": case_id,
            "run_id": report.run_id,
            "reviewer_id": principal.user_id,
            "reviewer_role": principal.role.value,
            "decision": decision.decision,
            "recommended_route": recommended.value,
            "final_route": Route(final_route).value,
            "rationale": decision.rationale,
            "created_at": utcnow(),
        }
        try:
            self.store.insert_review(record)
        except Exception as exc:
            raise ServiceError(409, "A review has already been recorded for this case") from exc
        review_event = self._audit("HUMAN_REVIEW_RECORDED", case_id, principal, **{k: v for k, v in record.items() if k != "case_id"})

        disposition, runtime_ok = None, True
        try:
            result = get_runtime(report.runtime).resume(report.run_id, record, report.model_dump(mode="json"))
            disposition = result["disposition"]
        except Exception as exc:
            runtime_ok = False
            log.exception("Runtime resume failed for %s", report.run_id)
            self._audit("RUNTIME_RESUME_FAILED", case_id, SYSTEM_ACTOR, run_id=report.run_id, error=type(exc).__name__)

        self.store.update_investigation(report.run_id, status="FINALIZED", finalized_at=utcnow())
        self.store.update_case(case_id, status=CaseStatus.ROUTED.value, final_route=record["final_route"])
        routed_event = self._audit("CASE_ROUTED", case_id, principal, review_id=review_id,
                                   final_route=record["final_route"], automated_action_taken=False,
                                   runtime_disposition_recorded=runtime_ok)
        return {**record, "audit_event_ids": [review_event, routed_event], "disposition": disposition}

    # ------------------------------------------------------------ views

    def list_cases(self, principal: Principal, status: str | None = None) -> list[dict]:
        if principal.role == Role.CUSTOMER:
            return [self.customer_view(c) for c in self.store.list_cases(customer_id=principal.customer_id, status=status)]
        self._require_role(principal, READ_ROLES, "list cases")
        return [self.staff_summary(c) for c in self.store.list_cases(status=status)]

    def get_case(self, case_id: str, principal: Principal) -> dict:
        case = self._require_case(case_id, principal)
        if principal.role == Role.CUSTOMER:
            return self.customer_view(case)
        report = self.latest_report(case)
        return {
            **self.staff_summary(case),
            "complaint_text": case["complaint_text"],
            "intake": json.loads(case["intake_json"]) if case["intake_json"] else None,
            "report": report.model_dump(mode="json") if report else None,
            "review": self.store.get_review(case_id),
            "investigations": [
                {k: r[k] for k in ("run_id", "runtime", "status", "created_at", "finalized_at")}
                for r in self.store.list_investigations(case_id)
            ],
        }

    def review_queue(self, principal: Principal) -> list[dict]:
        self._require_role(principal, STAFF_ROLES, "view the review queue")
        order = {"P1": 0, "P2": 1, "P3": 2}
        cases = self.store.list_cases(status=CaseStatus.PENDING_HUMAN_REVIEW.value)
        items = []
        for c in cases:
            rep = self.latest_report(c)
            items.append({
                **self.staff_summary(c),
                "recommended_route": rep.recommendation.recommended_route.value if rep else None,
                "required_reviewer_role": rep.recommendation.required_reviewer_role.value if rep else None,
                "runtime": rep.runtime if rep else None,
            })
        return sorted(items, key=lambda x: (order.get(x["review_priority"] or "P3", 3), x["created_at"]))

    def audit_trail(self, case_id: str, principal: Principal) -> list[dict]:
        self._require_role(principal, READ_ROLES, "view audit trails")
        self._require_case(case_id, principal)
        return self.store.audit_events(case_id)

    def verify_audit(self, principal: Principal) -> dict:
        self._require_role(principal, {Role.AUDITOR, Role.FRAUD_SUPERVISOR}, "verify the audit chain")
        return self.store.verify_audit_chain()

    @staticmethod
    def staff_summary(case: dict) -> dict:
        return {k: case[k] for k in ("case_id", "customer_id", "transaction_id", "allegation_type", "status",
                                     "review_priority", "final_route", "created_by", "created_at", "updated_at",
                                     "latest_run_id")}

    @staticmethod
    def customer_view(case: dict) -> dict:
        messages = {
            CaseStatus.RECEIVED.value: "We have received your complaint.",
            CaseStatus.INVESTIGATING.value: "Your case is being prepared for review.",
            CaseStatus.PENDING_HUMAN_REVIEW.value: "Your case is awaiting review by a FinTrust investigator.",
            CaseStatus.ROUTED.value: "An investigator has reviewed your case and assigned it to the appropriate team.",
            CaseStatus.INVESTIGATION_FAILED.value: "Your case has been passed to an investigator for manual handling.",
        }
        return {
            "case_id": case["case_id"],
            "transaction_id": case["transaction_id"],
            "status": case["status"],
            "message": messages.get(case["status"], "Your case is in progress."),
            "created_at": case["created_at"],
            "updated_at": case["updated_at"],
        }
