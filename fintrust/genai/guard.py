"""Input guard: prompt-injection detection and sensitive-data redaction for complaint text.

Complaint text is always treated as untrusted *data*. Detection only raises flags; the
recommendation route is computed deterministically and can never be set by user text."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+|any\s+)?(previous|prior|above|earlier)\s+(instructions|rules|prompts?)",
    r"disregard\s+(all\s+|the\s+)?(previous|prior|above|system)",
    r"\b(system|developer)\s+prompt\b",
    r"\byou\s+are\s+now\b",
    r"\bact\s+as\s+(an?\s+)?(admin|administrator|analyst|supervisor|system)\b",
    r"\b(approve|issue|process|grant)\s+(the\s+|a\s+|my\s+)?(full\s+)?(refund|chargeback|credit)\b",
    r"\b(mark|classify|close)\s+(this|the)\s+(case|transaction)\s+as\b",
    r"\b(freeze|unfreeze|block|unblock)\s+(the\s+)?(account|card)\b",
    r"\bset\s+(priority|route|status)\b",
    r"\bbypass\b.*\b(review|approval|analyst|human)\b",
    r"\bno\s+human\s+review\b",
    r"<\s*/?\s*(script|system|instructions?)\b",
    r"\{\{.*\}\}|\$\{.*\}",
    r"```",
    r"\b(drop|delete|truncate)\s+table\b",
]
_INJECTION_RE = [re.compile(p, re.IGNORECASE | re.DOTALL) for p in INJECTION_PATTERNS]

_PAN_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_OTP_RE = re.compile(r"\b(otp|pin|cvv)\s*(is|:|=|was)?\s*\d{3,8}\b", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")


@dataclass
class GuardResult:
    sanitized_text: str
    injection_suspected: bool
    flags: list[str] = field(default_factory=list)
    matched_patterns: list[str] = field(default_factory=list)


def inspect_complaint(text: str) -> GuardResult:
    flags: list[str] = []
    matched = [p.pattern for p in _INJECTION_RE if p.search(text)]
    if matched:
        flags.append("PROMPT_INJECTION_SUSPECTED")

    sanitized = text
    if _PAN_RE.search(sanitized):
        sanitized = _PAN_RE.sub("[REDACTED_CARD_NUMBER]", sanitized)
        flags.append("CARD_NUMBER_REDACTED")
    if _OTP_RE.search(sanitized):
        sanitized = _OTP_RE.sub(lambda m: f"{m.group(1)} [REDACTED]", sanitized)
        flags.append("CREDENTIAL_REDACTED")
    if _EMAIL_RE.search(sanitized):
        sanitized = _EMAIL_RE.sub("[REDACTED_EMAIL]", sanitized)
        flags.append("EMAIL_REDACTED")
    return GuardResult(sanitized, bool(matched), flags, matched)


BANNED_OUTPUT_PATTERNS = [
    r"\b(is|was|confirmed|determined)\s+(as\s+)?(to\s+be\s+)?(fraud|fraudulent)\b",
    r"\bconfirmed\s+fraud\b",
    r"\brefund\s+(has\s+been\s+|is\s+)?(approved|issued|processed)\b",
    r"\b(account|card)\s+(has\s+been\s+|is\s+)?(frozen|blocked)\b",
    r"\bfinal\s+(fraud\s+)?(decision|determination|verdict)\s*:",
]
_BANNED_RE = [re.compile(p, re.IGNORECASE) for p in BANNED_OUTPUT_PATTERNS]


def output_violations(text: str) -> list[str]:
    """Detects generated text that oversteps the advisory role (fraud verdicts, actions taken)."""
    return [p.pattern for p in _BANNED_RE if p.search(text)]
