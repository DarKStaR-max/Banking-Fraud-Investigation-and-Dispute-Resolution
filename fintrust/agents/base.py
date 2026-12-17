from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..schemas import InvestigationReport


class InvestigationRuntime(ABC):
    """Common interface implemented by the LangGraph and Google ADK runtimes."""

    name: str

    @abstractmethod
    def investigate(self, case: dict[str, Any], intake: dict[str, Any] | None, run_id: str) -> InvestigationReport:
        """Runs the investigation up to the mandatory human-review gate and pauses there."""

    @abstractmethod
    def resume(self, run_id: str, review: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
        """Continues a paused run after a recorded human decision. Returns {disposition, trace}."""


def get_runtime(name: str) -> InvestigationRuntime:
    if name == "langgraph":
        from .langgraph_runtime import LangGraphRuntime

        return LangGraphRuntime.shared()
    if name == "adk":
        from .adk_runtime import ADKRuntime

        return ADKRuntime.shared()
    raise ValueError(f"Unknown runtime: {name}")
