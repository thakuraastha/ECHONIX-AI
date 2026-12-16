"""Summary factuality checks that do not reward fluency.

Two independent measurements:

* :func:`introduced_unsupported` — numbers, dates and names that appear in the
  summary but nowhere in the source transcript (newly introduced content);
* :func:`score_against_facts` — whether each annotated reference fact
  (decision, action owner, deadline, number, disagreement, later correction,
  uncertainty, speaker attribution) is preserved, omitted, or contradicted.

A reference fact lists ``required`` term groups (each group is a list of
acceptable alternatives; every group must match) and optional ``forbidden``
terms that indicate the fact was contradicted (e.g. a superseded deadline
reported as the current one).
"""
from __future__ import annotations

import re

from core.factcheck.critical import extract_dates, extract_names, extract_numbers, normalize_unicode

FACTUALITY_RULES = """

Factual-preservation rules (these override style instructions):
- Copy every number, amount, date, deadline and name exactly as said in the transcript.
- Attribute statements and commitments only to the speaker label or name shown in the transcript.
- An action item has an owner or deadline only if one was explicitly stated; otherwise write "owner not stated" / "no deadline stated".
- Distinguish proposals from agreed decisions. Report disagreements as disagreements, not consensus.
- When something was corrected or revised later, report the final value and mention that it changed.
- If something is unclear in the transcript, say it is unclear instead of guessing."""


def _contains(text: str, term: str) -> bool:
    term = normalize_unicode(term).lower().strip()
    if not term:
        return False
    if re.fullmatch(r"[\d.,$%k]+", term):
        return any(_num_eq(term, n) for n in extract_numbers(text))
    return re.search(rf"(?<![\w]){re.escape(term)}(?![\w])", normalize_unicode(text).lower()) is not None


def _num_eq(term: str, value: str) -> bool:
    numbers = extract_numbers(term)
    return bool(numbers) and numbers[0] == value


# Words that come from summary *structure* (section headings, labels), not from meeting content.
_TEMPLATE_WORDS = {
    "action", "actions", "items", "item", "decision", "decisions", "discussion", "highlights", "questions", "open",
    "none", "owner", "owners", "request", "keep", "consider", "consideration", "agreement", "impact", "incident",
    "reduce", "summary", "meeting", "progress", "next", "steps", "risks", "notes", "key", "points", "status",
    "deadline", "deadlines", "follow", "topics", "participants", "date", "overview", "weekly", "updates",
}


def _strip_structure(summary: str) -> str:
    """Remove markdown headings, bold labels and list markers before looking for names."""
    lines = [line for line in summary.splitlines() if not line.lstrip().startswith("#")]
    text = "\n".join(lines)
    text = re.sub(r"\*\*[^*]{1,40}?:?\*\*:?", " ", text)          # **Owner:** labels
    return re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*(?:\[[ x]\])?", " ", text, flags=re.M)


def introduced_unsupported(summary: str, transcript: str, ignore_names: set[str] | None = None,
                           context: str = "") -> dict:
    """Numbers, dates and names in the summary that occur neither in the transcript nor in the
    context the summarizer was given (e.g. the meeting date)."""
    ignore = {n.lower() for n in (ignore_names or set())} | _TEMPLATE_WORDS
    transcript = f"{transcript}\n{context}"
    summary_body = _strip_structure(summary)
    src_numbers = set(extract_numbers(transcript))
    src_dates = set(extract_dates(transcript))
    src_lower = normalize_unicode(transcript).lower()
    numbers = sorted({n for n in extract_numbers(summary) if n not in src_numbers})
    dates = sorted({d for d in extract_dates(summary) if d not in src_dates})
    # A capitalised word that only ever appears at the start of a sentence ("Held on …") is
    # usually not a name; names normally also occur mid-sentence somewhere in the summary.
    mid_sentence = {m.group(1) for m in re.finditer(r"(?<![.!?:\n])\s+([A-Z][a-zA-Z]+)", summary_body)}
    names = sorted({n for n in extract_names(summary_body)
                    if n in mid_sentence
                    if n.lower() not in ignore and not re.search(rf"\b{re.escape(n.lower())}\b", src_lower)})
    return {"numbers": numbers, "dates": dates, "names": names,
            "count": len(numbers) + len(dates) + len(names)}


def score_against_facts(summary: str, facts: list[dict]) -> dict:
    rows = []
    for fact in facts:
        groups = fact.get("required", [])
        hits = [any(_contains(summary, alt) for alt in group) for group in groups]
        forbidden_hit = [t for t in fact.get("forbidden", []) if _contains(summary, t)]
        if forbidden_hit:
            outcome = "contradicted"
        elif hits and all(hits):
            outcome = "preserved"
        elif any(hits):
            outcome = "partial"
        else:
            outcome = "omitted"
        rows.append({"fact_id": fact["id"], "type": fact["type"], "outcome": outcome,
                     "matched_groups": sum(hits), "groups": len(groups), "forbidden_hit": forbidden_hit,
                     "importance": fact.get("importance", "high")})
    by_type: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = by_type.setdefault(row["type"], {"preserved": 0, "partial": 0, "omitted": 0, "contradicted": 0})
        bucket[row["outcome"]] += 1
    total = len(rows) or 1
    return {
        "facts": rows,
        "by_type": by_type,
        "preservation_rate": round(sum(r["outcome"] == "preserved" for r in rows) / total, 4),
        "omission_rate": round(sum(r["outcome"] == "omitted" for r in rows) / total, 4),
        "contradiction_rate": round(sum(r["outcome"] == "contradicted" for r in rows) / total, 4),
    }
