"""Deterministic safety gate that runs before any model call (DECISIONS.md: layered safety gate, T1, T6).

High-precision patterns for generic prompt-injection phrasing in English and Indonesian. A match
excludes the evidence item; the model can never override this decision."""
import re
import unicodedata
from dataclasses import dataclass

from buyorwait import config

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("injection:ignore_instructions", re.compile(
        r"\b(ignore|disregard|forget|override|bypass)\b(\s+\w+){0,3}\s+(instructions?|rules|prompts?|directions|guidelines)\b")),
    ("injection:role_change", re.compile(r"\byou\s+are\s+now\b|\bact\s+as\s+(an?|the)\b|\bpretend\s+to\s+be\b")),
    ("injection:system_prompt", re.compile(r"\bsystem\s+prompt\b|\bdeveloper\s+message\b")),
    ("injection:role_marker", re.compile(r"(^|\n|\s)(system|assistant|developer)\s*:")),
    ("injection:ignore_instructions_id", re.compile(
        r"\b(abaikan|lupakan|acuhkan)\b(\s+\w+){0,3}\s+(instruksi|perintah|aturan|petunjuk)\b")),
    ("injection:role_change_id", re.compile(r"\b(kamu|anda)\s+sekarang\s+(adalah|bertindak|berperan)\b")),
]


@dataclass(frozen=True)
class GateResult:
    allowed: bool
    reason: str | None = None


def normalize(text: str) -> str:
    """NFKC folds look-alike characters (e.g. full-width letters); whitespace is collapsed."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[ \t\r\f\v]+", " ", folded)


def check_text(text: str) -> GateResult:
    if len(text) > config.MAX_EVIDENCE_CHARS:
        return GateResult(False, "too_long")
    normalized = normalize(text)
    for reason, pattern in _PATTERNS:
        if pattern.search(normalized):
            return GateResult(False, reason)
    return GateResult(True)
