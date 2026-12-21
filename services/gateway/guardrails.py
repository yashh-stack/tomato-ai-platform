from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import jsonschema
import orjson

# Devanagari digits ०-९ -> ASCII 0-9
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# Verhoeff multiplication, permutation, and inverse tables for Aadhaar validation
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def normalize_devanagari_digits(text: str) -> str:
    return text.translate(_DEVANAGARI_DIGITS)


def verhoeff_valid(digits: str) -> bool:
    if len(digits) != 12 or not digits.isdigit() or digits[0] not in "23456789":
        return False
    c = 0
    for i, item in enumerate(reversed(digits)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(item)]]
    return c == 0


# Regex patterns
_AADHAAR_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9\-])([2-9०-९](?:[\s\-]?[0-9०-९]){11})(?![A-Za-z0-9\-])")
_PAN_RE = re.compile(r"\b([A-Z]{5}[0-9]{4}[A-Z])\b")
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b")
_UPI_RE = re.compile(
    r"\b([A-Za-z0-9._\-]{2,}@(?:okicici|oksbi|okaxis|okhdfcbank|ybl|paytm|ibl|upi|axl|pingpay))\b",
    re.IGNORECASE,
)
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[\-\s]?)?([6-9०-९][0-9०-९]{9})(?!\d)")


@dataclass
class RedactionResult:
    text: str
    count: int
    mapping: dict[str, str] = field(default_factory=dict)


def redact_pii(text: str) -> RedactionResult:
    """Redact English + Hindi/Hinglish PII (Aadhaar [2-9]+Verhoeff, PAN, Phone, Email, UPI)."""
    if not text:
        return RedactionResult(text=text, count=0)

    # Normalize Devanagari digits for detection while preserving reversible mapping
    normalized = normalize_devanagari_digits(text)
    mapping: dict[str, str] = {}
    count = 0

    def _sub_aadhaar(match: re.Match[str]) -> str:
        nonlocal count
        raw = match.group(1)
        digits = re.sub(r"[\s\-]", "", normalize_devanagari_digits(raw))
        if verhoeff_valid(digits):
            count += 1
            token = f"[REDACTED_AADHAAR_{count}]"
            mapping[token] = raw
            return token
        return match.group(0)

    out = _AADHAAR_CANDIDATE_RE.sub(_sub_aadhaar, normalized)

    def _sub_pan(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        token = f"[REDACTED_PAN_{count}]"
        mapping[token] = match.group(1)
        return token

    out = _PAN_RE.sub(_sub_pan, out)

    def _sub_upi(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        token = f"[REDACTED_UPI_{count}]"
        mapping[token] = match.group(1)
        return token

    out = _UPI_RE.sub(_sub_upi, out)

    def _sub_email(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        token = f"[REDACTED_EMAIL_{count}]"
        mapping[token] = match.group(1)
        return token

    out = _EMAIL_RE.sub(_sub_email, out)

    def _sub_phone(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        token = f"[REDACTED_PHONE_{count}]"
        mapping[token] = match.group(0)
        return token

    out = _PHONE_RE.sub(_sub_phone, out)
    return RedactionResult(text=out, count=count, mapping=mapping)


def redact_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int, dict[str, str]]:
    total_count = 0
    combined_map: dict[str, str] = {}
    cleaned: list[dict[str, Any]] = []
    for msg in messages:
        new_msg = dict(msg)
        content = new_msg.get("content")
        if isinstance(content, str):
            res = redact_pii(content)
            new_msg["content"] = res.text
            total_count += res.count
            combined_map.update(res.mapping)
        cleaned.append(new_msg)
    return cleaned, total_count, combined_map


def check_blocked_topics(messages: list[dict[str, Any]], blocked_topics: list[str]) -> str | None:
    if not blocked_topics:
        return None
    joined = " ".join(
        str(m.get("content") or "").lower() for m in messages if isinstance(m.get("content"), str)
    )
    for topic in blocked_topics:
        t = topic.strip().lower()
        if t and re.search(rf"\b{re.escape(t)}\b", joined):
            return topic
    return None


def validate_json_schema_output(content: str, response_format: dict[str, Any] | None) -> tuple[bool, str | None]:
    """Validate model output against response_format json_schema if requested."""
    if not response_format or response_format.get("type") != "json_schema":
        return True, None
    schema_obj = (response_format.get("json_schema") or {}).get("schema")
    if not schema_obj:
        return True, None
    try:
        parsed = orjson.loads(content)
    except Exception as exc:
        return False, f"Invalid JSON: {exc}"
    try:
        jsonschema.validate(instance=parsed, schema=schema_obj)
        return True, None
    except jsonschema.ValidationError as exc:
        return False, f"Schema validation error at {list(exc.path)}: {exc.message}"
