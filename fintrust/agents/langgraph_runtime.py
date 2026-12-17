"""LangGraph implementation: explicit typed state, SQLite checkpoints per run (thread_id = run_id)
and a native `interrupt()` human-review gate that the graph cannot pass without a resume value."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from ..config import get_settings
from ..schemas import InvestigationReport
from . import specialists as sp
from .base import InvestigationRuntime


def _merge_dict(left: dict | None, right: dict | None) -> dict:
    return {**(left or {}), **(right or {})}


def _append(left: list | None, right: list | None) -> list:
    return [*(left or []), *(right or [])]


class InvestigationState(TypedDict, total=False):
    run_id: str
    case: dict
    intake: dict
    evidence: Annotated[dict, _merge_dict]
    indicators: list
    contradictions: list
    missing_evidence: list
    policy: dict
    recommendation: dict
    narrative: str
    narrative_method: str
    evidence_ids: list
    review: dict
    disposition: dict
    trace: Annotated[list, _append]


def human_review_gate(state: InvestigationState) -> dict:
    rec = state["recommendation"]
    review = interrupt(
        {
            "type": "HUMAN_REVIEW_REQUIRED",
            "case_id": state["case"]["case_id"],
            "recommended_route": rec["recommended_route"],
            "review_priority": rec["review_priority"],
            "required_reviewer_role": rec["required_reviewer_role"],
        }
    )
    return {"review": review}


def finalize(state: InvestigationState) -> dict:
    return sp.disposition_agent(state, state.get("review"))


def build_graph() -> StateGraph:
    g = StateGraph(InvestigationState)
    g.add_node("complaint_intake", sp.intake_agent)
    g.add_node("transaction_device_evidence", sp.transaction_device_agent)
    g.add_node("risk_indicator_history", sp.risk_history_agent)
    g.add_node("policy_retrieval", sp.policy_agent)
    g.add_node("reporting_recommendation", sp.reporting_agent)
    g.add_node("human_review", human_review_gate)
    g.add_node("finalize_disposition", finalize)
    g.add_edge(START, "complaint_intake")
    g.add_edge("complaint_intake", "transaction_device_evidence")
    g.add_edge("transaction_device_evidence", "risk_indicator_history")
    g.add_edge("risk_indicator_history", "policy_retrieval")
    g.add_edge("policy_retrieval", "reporting_recommendation")
    g.add_edge("reporting_recommendation", "human_review")
    g.add_edge("human_review", "finalize_disposition")
    g.add_edge("finalize_disposition", END)
    return g


class LangGraphRuntime(InvestigationRuntime):
    name = "langgraph"
    _instances: dict[str, "LangGraphRuntime"] = {}
    _lock = threading.Lock()

    def __init__(self, checkpoint_db: str):
        Path(checkpoint_db).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(checkpoint_db, check_same_thread=False)
        self.checkpointer = SqliteSaver(self._conn)
        self.graph = build_graph().compile(checkpointer=self.checkpointer)
        self._run_lock = threading.Lock()

    @classmethod
    def shared(cls) -> "LangGraphRuntime":
        path = get_settings().checkpoint_db
        with cls._lock:
            if path not in cls._instances:
                cls._instances[path] = cls(path)
            return cls._instances[path]

    @staticmethod
    def _cfg(run_id: str) -> dict:
        return {"configurable": {"thread_id": run_id}}

    def investigate(self, case: dict[str, Any], intake: dict[str, Any] | None, run_id: str) -> InvestigationReport:
        initial: InvestigationState = {"run_id": run_id, "case": case, "trace": []}
        if intake:
            initial["intake"] = intake
        with self._run_lock:
            self.graph.invoke(initial, self._cfg(run_id))
            snapshot = self.graph.get_state(self._cfg(run_id))
        if snapshot.next != ("human_review",):
            raise RuntimeError(f"Graph did not pause at the human-review gate (next={snapshot.next})")
        return InvestigationReport(runtime=self.name, run_id=run_id, **sp.assemble_report_fields(snapshot.values))

    def resume(self, run_id: str, review: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(review, dict) or not review:
            raise sp.HumanReviewRequired("A recorded human review decision is required before routing")
        with self._run_lock:
            snapshot = self.graph.get_state(self._cfg(run_id))
            if snapshot.next != ("human_review",):
                raise RuntimeError(f"Run {run_id} is not awaiting human review (next={snapshot.next})")
            final = self.graph.invoke(Command(resume=review), self._cfg(run_id))
        if "disposition" not in final:
            raise sp.HumanReviewRequired("Graph did not complete the disposition step")
        return {"disposition": final["disposition"], "trace": final["trace"][-1:]}

    def checkpoint_history(self, run_id: str) -> list[dict[str, Any]]:
        return [
            {"checkpoint_id": s.config["configurable"].get("checkpoint_id"), "next": list(s.next),
             "step": s.metadata.get("step"), "created_at": s.created_at}
            for s in self.graph.get_state_history(self._cfg(run_id))
        ]
