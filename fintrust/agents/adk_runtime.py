"""Google ADK implementation: a root coordinator agent delegating to a SequentialAgent of
specialised custom agents that share session state, ending at an application-level approval
gate. The disposition pipeline runs only after the application supplies a recorded human review."""

from __future__ import annotations

import asyncio
import threading
from typing import Any, AsyncGenerator, Callable, ClassVar

from google.adk.agents import BaseAgent, SequentialAgent
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from ..schemas import InvestigationReport
from . import specialists as sp
from .base import InvestigationRuntime

APP_NAME = "fintrust_investigation"
SYSTEM_USER = "fintrust-system"
STATE_KEY = "investigation"


def _event(agent: BaseAgent, ctx, text: str, state: dict[str, Any]) -> Event:
    return Event(
        author=agent.name,
        invocation_id=ctx.invocation_id,
        content=types.Content(role="model", parts=[types.Part(text=text)]),
        actions=EventActions(state_delta=state),
    )


class SpecialistAgent(BaseAgent):
    """Wraps a shared specialist function as an ADK agent operating on session state."""

    specialist: str
    REGISTRY: ClassVar[dict[str, Callable[[dict], dict]]] = {
        "intake": sp.intake_agent,
        "transaction_device": sp.transaction_device_agent,
        "risk_history": sp.risk_history_agent,
        "policy": sp.policy_agent,
        "reporting": sp.reporting_agent,
    }

    async def _run_async_impl(self, ctx) -> AsyncGenerator[Event, None]:
        state = dict(ctx.session.state.get(STATE_KEY, {}))
        update = await asyncio.to_thread(self.REGISTRY[self.specialist], state)
        merged = sp.merge_update(state, update)
        yield _event(self, ctx, update["trace"][-1]["output_summary"], {STATE_KEY: merged})


class ApprovalGateAgent(BaseAgent):
    """Application-level approval gate: marks the run as paused for human review. Nothing in
    the investigation pipeline can route the case or take action past this point."""

    async def _run_async_impl(self, ctx) -> AsyncGenerator[Event, None]:
        state = ctx.session.state.get(STATE_KEY, {})
        rec = state["recommendation"]
        yield _event(
            self, ctx,
            f"HUMAN_REVIEW_REQUIRED: {rec['recommended_route']} ({rec['review_priority']}) awaiting authorized analyst",
            {"awaiting_human_review": True, "human_review": None},
        )


class DispositionAgent(BaseAgent):
    """Runs only when the application has injected a recorded human review into session state."""

    async def _run_async_impl(self, ctx) -> AsyncGenerator[Event, None]:
        state = dict(ctx.session.state.get(STATE_KEY, {}))
        if not ctx.session.state.get("awaiting_human_review"):
            raise sp.HumanReviewRequired("Session is not awaiting human review")
        update = sp.disposition_agent(state, ctx.session.state.get("human_review"))
        merged = sp.merge_update(state, update)
        yield _event(self, ctx, update["trace"][-1]["output_summary"], {STATE_KEY: merged, "awaiting_human_review": False})


class CoordinatorAgent(BaseAgent):
    """Root coordinator. Delegates to the investigation pipeline for new runs, and to the
    disposition pipeline only once the application has injected a recorded human review."""

    async def _run_async_impl(self, ctx) -> AsyncGenerator[Event, None]:
        investigation, disposition = self.sub_agents
        state = ctx.session.state
        target = disposition if state.get("awaiting_human_review") and state.get("human_review") else investigation
        if target is investigation and state.get("awaiting_human_review"):
            raise sp.HumanReviewRequired("Run is paused at the approval gate; a human review is required")
        async for event in target.run_async(ctx):
            yield event


def build_coordinator() -> CoordinatorAgent:
    investigation = SequentialAgent(
        name="investigation_pipeline",
        description="Specialist agents assemble evidence and a recommendation, then stop at the approval gate.",
        sub_agents=[
            SpecialistAgent(name="complaint_intake_agent", specialist="intake"),
            SpecialistAgent(name="transaction_device_evidence_agent", specialist="transaction_device"),
            SpecialistAgent(name="risk_indicator_history_agent", specialist="risk_history"),
            SpecialistAgent(name="policy_retrieval_agent", specialist="policy"),
            SpecialistAgent(name="reporting_recommendation_agent", specialist="reporting"),
            ApprovalGateAgent(name="human_approval_gate"),
        ],
    )
    disposition = SequentialAgent(
        name="disposition_pipeline",
        description="Records the analyst-approved routing after the human decision gate.",
        sub_agents=[DispositionAgent(name="human_review_compliance_control")],
    )
    return CoordinatorAgent(
        name="fintrust_investigation_coordinator",
        description="Coordinates FinTrust fraud/dispute investigation agents with a mandatory human gate.",
        sub_agents=[investigation, disposition],
    )


class ADKRuntime(InvestigationRuntime):
    name = "adk"
    _instance: "ADKRuntime | None" = None
    _lock = threading.Lock()

    def __init__(self):
        self.sessions = InMemorySessionService()
        self.runner = Runner(app_name=APP_NAME, agent=build_coordinator(), session_service=self.sessions)
        self.events: dict[str, list[dict[str, Any]]] = {}

    @classmethod
    def shared(cls) -> "ADKRuntime":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    async def _run(self, run_id: str, message: str, state_delta: dict | None = None) -> dict:
        log = self.events.setdefault(run_id, [])
        async for event in self.runner.run_async(
            user_id=SYSTEM_USER,
            session_id=run_id,
            new_message=types.Content(role="user", parts=[types.Part(text=message)]),
            state_delta=state_delta,
        ):
            text = event.content.parts[0].text if event.content and event.content.parts else None
            log.append({"author": event.author, "text": text, "timestamp": event.timestamp})
        session = await self.sessions.get_session(app_name=APP_NAME, user_id=SYSTEM_USER, session_id=run_id)
        return dict(session.state)

    async def _investigate(self, case: dict, intake: dict | None, run_id: str) -> dict:
        initial = {"run_id": run_id, "case": case, "trace": []}
        if intake:
            initial["intake"] = intake
        await self.sessions.create_session(
            app_name=APP_NAME, user_id=SYSTEM_USER, session_id=run_id, state={STATE_KEY: initial}
        )
        return await self._run(run_id, f"Investigate case {case['case_id']}")

    def investigate(self, case: dict[str, Any], intake: dict[str, Any] | None, run_id: str) -> InvestigationReport:
        state = asyncio.run(self._investigate(case, intake, run_id))
        if not state.get("awaiting_human_review"):
            raise RuntimeError("ADK pipeline did not reach the approval gate")
        return InvestigationReport(runtime=self.name, run_id=run_id, **sp.assemble_report_fields(state[STATE_KEY]))

    async def _resume(self, run_id: str, review: dict, report: dict) -> dict:
        session = await self.sessions.get_session(app_name=APP_NAME, user_id=SYSTEM_USER, session_id=run_id)
        if session is None:  # process restarted: rehydrate from the application-persisted report
            restored = {**report, "case": {"case_id": report["case_id"], **report.get("case", {})}}
            await self.sessions.create_session(
                app_name=APP_NAME, user_id=SYSTEM_USER, session_id=run_id,
                state={STATE_KEY: restored, "awaiting_human_review": True},
            )
        return await self._run(run_id, "Human review recorded; finalize routing", {"human_review": review})

    def resume(self, run_id: str, review: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
        state = asyncio.run(self._resume(run_id, review, report))
        inv = state[STATE_KEY]
        return {"disposition": inv["disposition"], "trace": inv["trace"][-1:]}
