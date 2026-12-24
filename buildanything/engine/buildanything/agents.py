"""Local-only helpers replacing retired inner-LLM agents (external-AI mode only)."""
from __future__ import annotations

import re
import unicodedata
from typing import Any


def _plain(text: str) -> str:
    """Normalize text for quote matching while preserving Unicode letters, digits, signs, and comparators."""
    norm = unicodedata.normalize("NFKC", str(text)).casefold()
    # Collapse intra-word apostrophes so contractions like "don't" / "can't" stay single tokens ("dont", "cant")
    norm = re.sub(r"(?<=\w)['’](?=\w)", "", norm)
    # Keep Unicode word chars (\w), plus numeric/engineering signs & comparators (- + . < > = % /)
    cleaned = re.sub(r"[^\w\s\-+.<>=%/]+", " ", norm)
    return re.sub(r"\s+", " ", cleaned).strip()


def _human_entries(ledger: Any) -> list[str]:
    """Extract normalized text from explicitly human-authored ledger entries only.

    Never scans agent/cobuilder text or requirement `added_because` fields so a rejected
    quote can never self-validate on a subsequent `cobuilder plan` call.
    """
    entries: list[str] = []
    for ev in ledger.events():
        kind = ev.get("kind", "")
        data = ev.get("data") or {}
        actor = ev.get("actor") or {}
        if kind == "project.created" and actor.get("kind") == "human":
            for field in ("aim", "scope"):
                val = _plain(data.get(field) or "")
                if val:
                    entries.append(val)
        elif kind == "workflow.directive_saved" and (actor.get("kind") == "human" or data.get("authority") == "human"):
            for field in ("instruction", "text"):
                val = _plain(data.get(field) or "")
                if val:
                    entries.append(val)
        elif actor.get("kind") == "human" and not kind.startswith(("cobuilder.", "record.")):
            for field in ("text", "message", "answer", "reason", "notes"):
                raw = data.get(field)
                if isinstance(raw, str):
                    val = _plain(raw)
                    if val:
                        entries.append(val)
    return entries


def persons_words(ledger: Any) -> str:
    """Return human-authored ledger entries joined by ' | ' so matches cannot span separate entries."""
    entries = _human_entries(ledger)
    if not entries:
        return ""
    return " | " + " | ".join(entries) + " | "


_NEGATIONS = frozenset({
    "not", "never", "no", "dont", "cannot", "cant", "without",
    "wont", "shouldnt", "mustnt", "isnt", "arent", "avoid", "forbid",
})


def matches_person_words(ledger: Any, quote: str) -> bool:
    """Check whether `quote` appears verbatim (modulo case/whitespace) inside a single human-authored entry.

    Rejects polarity/negation flips like '-5 V' vs '5 V', 'don't toggle' vs 'toggle',
    or 'do not ever toggle' vs 'toggle'.
    """
    q = _plain(quote)
    if len(q) < 4:
        return False
    for entry in _human_entries(ledger):
        idx = entry.find(q)
        while idx != -1:
            # Ensure we aren't slicing inside a signed number or word (e.g. '-5 v' matching '5 v')
            before = entry[:idx]
            after = entry[idx + len(q):]
            prev_tokens = before.rstrip().split()
            negated = any(tok in _NEGATIONS for tok in prev_tokens[-3:])
            left_ok = (idx == 0) or (before[-1] == " " and not negated)
            right_ok = (not after) or (after[0] == " ")
            if left_ok and right_ok:
                return True
            idx = entry.find(q, idx + 1)
    return False


def __getattr__(name: str) -> Any:
    def _noop(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError(f"Retired inner-LLM module 'agents.{name}' is not included in the skill.")
    return _noop
