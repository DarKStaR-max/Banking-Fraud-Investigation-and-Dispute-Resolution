"""Approved, read-only evidence tools.

These simulate connectors to the core-banking, device-intelligence, authentication, CRM and
policy systems using the synthetic fixtures. Every tool:
  * is read-only (returns deep copies, exposes no write operations),
  * returns a ToolResult with a status (ok / not_found / unavailable / denied) and source IDs,
  * retries transient outages and reports `unavailable` instead of fabricating data."""

from __future__ import annotations

import copy
import json
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any, Callable, Iterator

from ..config import get_settings
from ..genai.rag import get_policy_index
from ..schemas import ToolResult

MAX_ATTEMPTS = 2
_fault_lock = threading.Lock()
_simulated_outages: set[str] = set()


class ToolOutage(RuntimeError):
    pass


@lru_cache(maxsize=4)
def _load_fixtures(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def fixtures() -> dict[str, Any]:
    return _load_fixtures(get_settings().fixtures_path)


@contextmanager
def simulate_outage(*tools: str) -> Iterator[None]:
    with _fault_lock:
        _simulated_outages.update(tools)
    try:
        yield
    finally:
        with _fault_lock:
            _simulated_outages.difference_update(tools)


def _check_available(tool: str) -> None:
    if tool in _simulated_outages or tool in get_settings().unavailable_tools:
        raise ToolOutage(f"{tool} upstream service unavailable")


def _run(tool: str, fn: Callable[[], ToolResult]) -> ToolResult:
    last_error = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            _check_available(tool)
            result = fn()
            result.attempts = attempt
            return result
        except ToolOutage as exc:
            last_error = str(exc)
    return ToolResult(tool=tool, status="unavailable", error=last_error, attempts=MAX_ATTEMPTS)


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


# ---------------------------------------------------------------- tools


def get_transaction(transaction_id: str, customer_id: str) -> ToolResult:
    """Core banking: fetch a transaction. Denies access if it belongs to another customer."""

    def _do() -> ToolResult:
        txn = fixtures()["transactions"].get(transaction_id)
        if txn is None:
            return ToolResult(tool="get_transaction", status="not_found", error=f"{transaction_id} not found")
        if txn["customer_id"] != customer_id:
            return ToolResult(
                tool="get_transaction", status="denied", error="Transaction does not belong to the case customer"
            )
        return ToolResult(tool="get_transaction", status="ok", source_ids=[txn["source_id"]], data=copy.deepcopy(txn))

    return _run("get_transaction", _do)


def get_device_and_auth(transaction_id: str, customer_id: str) -> ToolResult:
    """Device intelligence + authentication service: device recognition, auth event and
    login events in the two hours before the transaction."""

    def _do() -> ToolResult:
        fx = fixtures()
        txn = fx["transactions"].get(transaction_id)
        if txn is None or txn["customer_id"] != customer_id:
            return ToolResult(tool="get_device_and_auth", status="not_found", error="No device/auth context")
        device = fx["devices"].get(txn.get("device_id") or "")
        auth = fx["auth_events"].get(txn.get("auth_event_id") or "")
        t0 = _ts(txn["timestamp"])
        logins = [
            e for e in fx["login_events"].get(customer_id, [])
            if t0 - timedelta(hours=2) <= _ts(e["timestamp"]) <= t0
        ]
        sources = [x["source_id"] for x in [device, auth, *logins] if x]
        return ToolResult(
            tool="get_device_and_auth",
            status="ok",
            source_ids=sources,
            data=copy.deepcopy({"device": device, "authentication": auth, "recent_logins": logins}),
        )

    return _run("get_device_and_auth", _do)


def get_customer_history(customer_id: str, transaction_id: str) -> ToolResult:
    """CRM + disputes: profile, prior disputes, verified confirmations and related transactions
    (same merchant/beneficiary and amount within 24 hours)."""

    def _do() -> ToolResult:
        fx = fixtures()
        profile = fx["customers"].get(customer_id)
        if profile is None:
            return ToolResult(tool="get_customer_history", status="not_found", error=f"{customer_id} not found")
        disputes = fx["dispute_history"].get(customer_id, [])
        confirmations = fx["customer_confirmations"].get(customer_id, [])
        related = []
        txn = fx["transactions"].get(transaction_id)
        if txn and txn["customer_id"] == customer_id:
            t0 = _ts(txn["timestamp"])
            for other in fx["transactions"].values():
                if (
                    other["transaction_id"] != transaction_id
                    and other["customer_id"] == customer_id
                    and other.get("merchant_id")
                    and other.get("merchant_id") == txn.get("merchant_id")
                    and other["amount"] == txn["amount"]
                    and abs(_ts(other["timestamp"]) - t0) <= timedelta(hours=24)
                ):
                    related.append(
                        {
                            "transaction_id": other["transaction_id"],
                            "timestamp": other["timestamp"],
                            "amount": other["amount"],
                            "merchant": other["merchant"],
                            "status": other["status"],
                            "minutes_apart": round(abs((_ts(other["timestamp"]) - t0).total_seconds()) / 60, 1),
                            "source_id": other["source_id"],
                        }
                    )
        sources = [profile["source_id"], *(d["source_id"] for d in disputes), *(c["source_id"] for c in confirmations)]
        sources += [r["source_id"] for r in related]
        return ToolResult(
            tool="get_customer_history",
            status="ok",
            source_ids=sources,
            data=copy.deepcopy(
                {
                    "profile": profile,
                    "prior_disputes": disputes,
                    "verified_confirmations": [c for c in confirmations if c.get("verified")],
                    "related_transactions": related,
                }
            ),
        )

    return _run("get_customer_history", _do)


def search_policy(query: str, allegation_type: str | None = None) -> ToolResult:
    """Policy knowledge base: RAG retrieval with document/version/section citations or abstention."""

    def _do() -> ToolResult:
        result = get_policy_index().search(query, allegation_type)
        return ToolResult(
            tool="search_policy",
            status="ok" if result.status == "found" else "not_found",
            source_ids=[c.chunk_id for c in result.citations],
            data=result.model_dump(),
            error=result.reason,
        )

    return _run("search_policy", _do)


APPROVED_TOOLS: dict[str, Callable[..., ToolResult]] = {
    "get_transaction": get_transaction,
    "get_device_and_auth": get_device_and_auth,
    "get_customer_history": get_customer_history,
    "search_policy": search_policy,
}
