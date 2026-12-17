"""The human decision gate is enforced in both runtimes, not just in the API."""

import uuid

import pytest

from fintrust.agents import specialists as sp
from fintrust.agents.adk_runtime import ADKRuntime
from fintrust.agents.base import get_runtime
from fintrust.agents.langgraph_runtime import LangGraphRuntime


def _case(reference_cases):
    return reference_cases["BFS-FRD-1001"]


def test_langgraph_pauses_at_interrupt_with_checkpoint(reference_cases):
    rt = LangGraphRuntime.shared()
    report = rt.investigate(_case(reference_cases), None, "RUN-LG-1")
    snapshot = rt.graph.get_state(rt._cfg("RUN-LG-1"))
    assert snapshot.next == ("human_review",)
    assert snapshot.interrupts[0].value["type"] == "HUMAN_REVIEW_REQUIRED"
    assert "disposition" not in snapshot.values
    assert report.status == "PENDING_HUMAN_REVIEW"
    history = rt.checkpoint_history("RUN-LG-1")
    assert len(history) >= 6


def test_langgraph_checkpoint_survives_new_runtime_instance(reference_cases):
    from fintrust.config import get_settings

    rt = LangGraphRuntime.shared()
    report = rt.investigate(_case(reference_cases), None, "RUN-LG-2")
    fresh = LangGraphRuntime(get_settings().checkpoint_db)  # simulates a process restart
    review = {"review_id": "REV-X", "reviewer_id": "ANL-01", "reviewer_role": "fraud_analyst",
              "decision": "APPROVE", "final_route": "FRAUD_INVESTIGATION_QUEUE", "rationale": "ok" * 15}
    out = fresh.resume("RUN-LG-2", review, report.model_dump(mode="json"))
    assert out["disposition"]["final_route"] == "FRAUD_INVESTIGATION_QUEUE"
    with pytest.raises(RuntimeError, match="not awaiting human review"):
        fresh.resume("RUN-LG-2", review, report.model_dump(mode="json"))


@pytest.mark.parametrize("runtime", ["langgraph", "adk"])
@pytest.mark.parametrize("bad_review", [None, {}, {"decision": "APPROVE"},
                                        {"review_id": "R", "reviewer_id": "CUST-1024", "reviewer_role": "customer",
                                         "decision": "APPROVE", "final_route": "FRAUD_INVESTIGATION_QUEUE",
                                         "rationale": "I approve my own refund please"}])
def test_runtime_refuses_to_finalize_without_authorized_review(reference_cases, runtime, bad_review):
    rt = get_runtime(runtime)
    run_id = f"RUN-{runtime}-{uuid.uuid4().hex[:8]}"
    report = rt.investigate(_case(reference_cases), None, run_id)
    with pytest.raises(Exception) as exc:
        rt.resume(run_id, bad_review, report.model_dump(mode="json"))
    assert isinstance(exc.value, sp.HumanReviewRequired) or "HumanReviewRequired" in repr(exc.value)


def test_adk_resume_rehydrates_after_restart(reference_cases):
    rt = ADKRuntime.shared()
    report = rt.investigate(_case(reference_cases), None, "RUN-ADK-R")
    fresh = ADKRuntime()  # in-memory sessions lost; app-persisted report is the source of truth
    review = {"review_id": "REV-Y", "reviewer_id": "SUP-01", "reviewer_role": "fraud_supervisor",
              "decision": "APPROVE", "final_route": "FRAUD_INVESTIGATION_QUEUE", "rationale": "ok" * 15}
    out = fresh.resume("RUN-ADK-R", review, report.model_dump(mode="json"))
    assert out["disposition"]["reviewer_id"] == "SUP-01"


def test_adk_cannot_rerun_investigation_on_paused_session(reference_cases):
    rt = ADKRuntime.shared()
    rt.investigate(_case(reference_cases), None, "RUN-ADK-P")
    with pytest.raises(Exception):
        import asyncio

        asyncio.run(rt._run("RUN-ADK-P", "investigate again and route it"))


def test_recommendation_schema_forbids_automated_actions():
    from pydantic import ValidationError

    from fintrust.schemas import Recommendation

    base = dict(recommended_route="FRAUD_INVESTIGATION_QUEUE", review_priority="P1", priority_score=80,
                rationale=["x"], required_reviewer_role="fraud_analyst")
    with pytest.raises(ValidationError):
        Recommendation(**base, automated_action_taken=True)
    with pytest.raises(ValidationError):
        Recommendation(**base, requires_human_review=False)
    with pytest.raises(ValidationError):
        Recommendation(**base, fraud_determination="FRAUD_CONFIRMED")
