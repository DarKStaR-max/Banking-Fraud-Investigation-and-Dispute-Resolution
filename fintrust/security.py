from __future__ import annotations

import hashlib
import hmac
import json
from functools import lru_cache

from .config import get_settings
from .schemas import Principal, Role

# Development-only demo identities for the synthetic training environment.
# Override with FINTRUST_USERS_JSON in any shared deployment.
DEMO_USERS: dict[str, dict] = {
    "demo-customer-1024": {"user_id": "CUST-1024", "role": "customer", "customer_id": "CUST-1024"},
    "demo-customer-2048": {"user_id": "CUST-2048", "role": "customer", "customer_id": "CUST-2048"},
    "demo-customer-3072": {"user_id": "CUST-3072", "role": "customer", "customer_id": "CUST-3072"},
    "demo-analyst-01": {"user_id": "ANL-01", "role": "fraud_analyst", "review_limit_inr": 50000},
    "demo-analyst-02": {"user_id": "ANL-02", "role": "fraud_analyst", "review_limit_inr": 50000},
    "demo-supervisor-01": {"user_id": "SUP-01", "role": "fraud_supervisor", "review_limit_inr": None},
    "demo-auditor-01": {"user_id": "AUD-01", "role": "auditor"},
}

STAFF_ROLES = {Role.FRAUD_ANALYST, Role.FRAUD_SUPERVISOR}
READ_ROLES = STAFF_ROLES | {Role.AUDITOR}


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@lru_cache(maxsize=1)
def _registry() -> dict[str, Principal]:
    raw = get_settings().users_json
    users = json.loads(raw) if raw else DEMO_USERS
    return {_digest(token): Principal(**info) for token, info in users.items()}


def reset_registry() -> None:
    _registry.cache_clear()


def authenticate(token: str | None) -> Principal | None:
    if not token:
        return None
    candidate = _digest(token)
    match = None
    for digest, principal in _registry().items():
        if hmac.compare_digest(digest, candidate):
            match = principal
    return match


def can_view_case(principal: Principal, case: dict) -> bool:
    if principal.role == Role.CUSTOMER:
        return principal.customer_id == case["customer_id"]
    return principal.role in READ_ROLES


def can_review_amount(principal: Principal, amount: float | None) -> bool:
    if principal.role == Role.FRAUD_SUPERVISOR:
        return True
    if principal.role != Role.FRAUD_ANALYST:
        return False
    limit = principal.review_limit_inr
    return limit is None or amount is None or amount <= limit
