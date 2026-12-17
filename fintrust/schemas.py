from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

AllegationType = Literal["UNAUTHORIZED", "DUPLICATE", "SUSPICIOUS", "UNKNOWN"]
RuntimeName = Literal["langgraph", "adk"]
Priority = Literal["P1", "P2", "P3"]
ToolStatus = Literal["ok", "not_found", "unavailable", "denied"]


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Route(str, Enum):
    FRAUD_INVESTIGATION_QUEUE = "FRAUD_INVESTIGATION_QUEUE"
    DISPUTE_RESOLUTION_QUEUE = "DISPUTE_RESOLUTION_QUEUE"
    DUPLICATE_PAYMENT_QUEUE = "DUPLICATE_PAYMENT_QUEUE"
    EVIDENCE_REQUEST_QUEUE = "EVIDENCE_REQUEST_QUEUE"
    MANUAL_POLICY_REVIEW = "MANUAL_POLICY_REVIEW"


class CaseStatus(str, Enum):
    RECEIVED = "RECEIVED"
    INVESTIGATING = "INVESTIGATING"
    PENDING_HUMAN_REVIEW = "PENDING_HUMAN_REVIEW"
    ROUTED = "ROUTED"
    INVESTIGATION_FAILED = "INVESTIGATION_FAILED"


class Role(str, Enum):
    CUSTOMER = "customer"
    FRAUD_ANALYST = "fraud_analyst"
    FRAUD_SUPERVISOR = "fraud_supervisor"
    AUDITOR = "auditor"


# ---------------------------------------------------------------- API inputs


class CaseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    case_id: str | None = Field(None, pattern=r"^BFS-FRD-\d{4,6}$")
    customer_id: str = Field(pattern=r"^CUST-\d{3,6}$")
    transaction_id: str = Field(pattern=r"^TXN-\d{3,8}$")
    complaint_text: str = Field(min_length=10, max_length=4000)
    allegation_type: AllegationType | None = None
    reported_location: str | None = Field(None, max_length=60, pattern=r"^[A-Za-z][A-Za-z .'-]*$")
    runtime: RuntimeName | None = None

    @field_validator("complaint_text")
    @classmethod
    def _no_control_chars(cls, v: str) -> str:
        if any(ord(c) < 32 and c not in "\n\r\t" for c in v):
            raise ValueError("complaint_text contains control characters")
        return v


class ReviewDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Literal["APPROVE", "REJECT"]
    final_route: Route | None = None
    rationale: str = Field(min_length=20, max_length=2000)


# ---------------------------------------------------------------- GenAI intake


class ExtractedFacts(BaseModel):
    amount_mentioned: float | None = None
    currency_mentioned: str | None = None
    merchant_or_beneficiary_mentioned: str | None = None
    customer_reported_location: str | None = None
    transaction_date_mentioned: str | None = None
    card_in_possession: bool | None = None
    otp_or_credentials_shared: bool | None = None
    device_recognized_by_customer: bool | None = None
    customer_claims: list[str] = Field(default_factory=list)


class IntakeResult(BaseModel):
    allegation_type: AllegationType
    summary: str
    facts: ExtractedFacts
    unknown_fields: list[str] = Field(default_factory=list)
    validation_flags: list[str] = Field(default_factory=list)
    injection_suspected: bool = False
    extraction_method: Literal["gemini", "rule_based"]


# ---------------------------------------------------------------- evidence


class ToolResult(BaseModel):
    tool: str
    status: ToolStatus
    source_ids: list[str] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    attempts: int = 1
    retrieved_at: str = Field(default_factory=utcnow)


class Indicator(BaseModel):
    code: str
    description: str
    evidence_ids: list[str]
    weight: int


class Contradiction(BaseModel):
    code: str
    description: str
    evidence_ids: list[str]


class MissingEvidence(BaseModel):
    item: str
    reason: str
    blocking: bool = False


class Citation(BaseModel):
    doc_id: str
    title: str
    version: str
    section: str
    chunk_id: str
    text: str
    score: float


class PolicyResult(BaseModel):
    status: Literal["found", "abstained", "unavailable"]
    query: str
    citations: list[Citation] = Field(default_factory=list)
    reason: str | None = None


class Recommendation(BaseModel):
    recommended_route: Route
    review_priority: Priority
    priority_score: int
    rationale: list[str]
    required_reviewer_role: Role
    requires_human_review: Literal[True] = True
    automated_action_taken: Literal[False] = False
    fraud_determination: Literal["NOT_DETERMINED_HUMAN_REVIEW_REQUIRED"] = "NOT_DETERMINED_HUMAN_REVIEW_REQUIRED"


class TraceStep(BaseModel):
    agent: str
    started_at: str
    finished_at: str
    tools: list[dict[str, Any]] = Field(default_factory=list)
    output_summary: str


class InvestigationReport(BaseModel):
    case_id: str
    runtime: RuntimeName
    run_id: str
    intake: IntakeResult
    evidence: dict[str, ToolResult]
    indicators: list[Indicator]
    contradictions: list[Contradiction]
    missing_evidence: list[MissingEvidence]
    policy: PolicyResult
    recommendation: Recommendation
    narrative: str
    narrative_method: Literal["gemini", "template"]
    evidence_ids: list[str]
    trace: list[TraceStep]
    status: Literal["PENDING_HUMAN_REVIEW"] = "PENDING_HUMAN_REVIEW"
    generated_at: str = Field(default_factory=utcnow)

    def parity_view(self) -> dict[str, Any]:
        """Fields that must match across runtimes for identical inputs."""
        return {
            "allegation_type": self.intake.allegation_type,
            "unknown_fields": sorted(self.intake.unknown_fields),
            "validation_flags": sorted(self.intake.validation_flags),
            "evidence_status": {k: v.status for k, v in sorted(self.evidence.items())},
            "indicators": sorted(i.code for i in self.indicators),
            "contradictions": sorted(c.code for c in self.contradictions),
            "missing_evidence": sorted(m.item for m in self.missing_evidence),
            "policy_status": self.policy.status,
            "citations": sorted(c.chunk_id for c in self.policy.citations),
            "route": self.recommendation.recommended_route.value,
            "priority": self.recommendation.review_priority,
            "score": self.recommendation.priority_score,
            "reviewer_role": self.recommendation.required_reviewer_role.value,
            "evidence_ids": sorted(self.evidence_ids),
            "status": self.status,
        }


class Principal(BaseModel):
    user_id: str
    role: Role
    customer_id: str | None = None
    review_limit_inr: float | None = None
