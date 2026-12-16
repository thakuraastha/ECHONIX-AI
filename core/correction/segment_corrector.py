"""Segment-level, traceable transcript correction.

Unlike :class:`TranscriptCorrector` (which rewrites one big string and loses
all alignment), this corrector:

* works segment by segment, so every corrected sentence keeps its audio
  start/end time and speaker label;
* produces a new :class:`TranscriptVersion` and leaves the previous one intact;
* records every change as an :class:`Edit` (before, after, rule);
* optionally *guards* LLM edits: an edit that alters numbers, dates,
  negations or names (other than glossary terms), or rewrites too much of a
  segment, is rejected and the original text is kept.  Readability is never
  traded for factual drift.
"""
from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Optional

from core.correction.dictionary import CorrectionDictionary
from core.exceptions import CorrectionError
from core.factcheck.critical import profile_changes
from core.llm.base import BaseLLM
from core.transcript.schema import STAGE_DICTIONARY, STAGE_LLM, Edit, TranscriptVersion

LLM_SEGMENT_SYSTEM_PROMPT = """You fix speech-recognition errors in meeting transcript segments.

Rules:
1. Fix only misrecognised words, spelling and punctuation.
2. Never change numbers, amounts, dates, days, deadlines, names or negations unless the glossary says so.
3. Never add information, merge segments, split segments or drop segments.
4. If a segment is already correct, return it unchanged.
5. Reply with one JSON object mapping each segment id to its corrected text, and nothing else.
{glossary}"""

LLM_SEGMENT_USER_PROMPT = """Segments (JSON, id -> text):
{payload}"""


def _word_tokens(text: str) -> list[str]:
    return re.findall(r"[\w'$%.-]+", text.lower())


def _token_edit_ratio(before: str, after: str) -> float:
    a, b = _word_tokens(before), _word_tokens(after)
    if not a and not b:
        return 0.0
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, y in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y))
        prev = cur
    return prev[-1] / max(1, len(a))


def parse_segment_json(raw: str) -> dict[str, str]:
    """Extract an ``{id: text}`` mapping from an LLM reply; tolerate code fences."""
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise CorrectionError("LLM correction reply contained no JSON object")
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise CorrectionError(f"LLM correction reply was not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise CorrectionError("LLM correction reply was not a JSON object")
    return {str(k): str(v) for k, v in data.items() if isinstance(v, (str, int, float))}


class SegmentCorrector:
    def __init__(
        self,
        dictionary: Optional[CorrectionDictionary] = None,
        llm: Optional[BaseLLM] = None,
        guard: bool = True,
        batch_size: int = 12,
        max_edit_ratio: float = 0.5,
    ) -> None:
        self.dictionary = dictionary or CorrectionDictionary()
        self.llm = llm
        self.guard = guard
        self.batch_size = batch_size
        self.max_edit_ratio = max_edit_ratio

    # ── Stage 1: dictionary ────────────────────────────────────────────────
    def apply_dictionary(self, version: TranscriptVersion) -> TranscriptVersion:
        segments, edits = [], []
        for seg in version.segments:
            new_text, rules = self.dictionary.apply_with_trace(seg.text)
            if new_text != seg.text:
                edits.append(Edit(seg.id, STAGE_DICTIONARY, seg.text, new_text, "; ".join(rules)))
            segments.append(replace(seg, text=new_text, flags=list(seg.flags)))
        return version.derive(STAGE_DICTIONARY, segments, edits,
                              producer={"dictionary_entries": len(self.dictionary)})

    # ── Stage 2: LLM ───────────────────────────────────────────────────────
    def apply_llm(self, version: TranscriptVersion, progress=None) -> TranscriptVersion:
        if self.llm is None:
            raise CorrectionError("No LLM configured for LLM correction")
        glossary_terms = self.dictionary.canonical_terms()
        glossary = ""
        if len(self.dictionary):
            glossary = "\nGlossary (wrong -> canonical):\n" + self.dictionary.to_prompt_hint()
        system_prompt = LLM_SEGMENT_SYSTEM_PROMPT.format(glossary=glossary).strip()
        corrected: dict[str, str] = {}
        failures: list[str] = []
        batches = [version.segments[i:i + self.batch_size]
                   for i in range(0, len(version.segments), self.batch_size)]
        for index, batch in enumerate(batches):
            payload = json.dumps({s.id: s.text for s in batch}, ensure_ascii=False, indent=0)
            try:
                reply = self.llm.chat(system_prompt=system_prompt,
                                      user_message=LLM_SEGMENT_USER_PROMPT.format(payload=payload),
                                      temperature=0.0)
                corrected.update(parse_segment_json(reply))
            except Exception as exc:  # keep originals for this batch, record failure
                failures.append(f"batch {index}: {exc}")
            if progress:
                progress(index + 1, len(batches))

        segments, edits = [], []
        for seg in version.segments:
            proposal = corrected.get(seg.id)
            if proposal is None or proposal.strip() == seg.text.strip():
                segments.append(replace(seg, flags=list(seg.flags)))
                continue
            proposal = proposal.strip()
            reason = self._reject_reason(seg.text, proposal, glossary_terms) if self.guard else None
            if reason:
                edits.append(Edit(seg.id, STAGE_LLM, seg.text, proposal, "llm", False, reason))
                segments.append(replace(seg, flags=list(seg.flags) + ["llm_edit_rejected"]))
            else:
                edits.append(Edit(seg.id, STAGE_LLM, seg.text, proposal, "llm"))
                segments.append(replace(seg, text=proposal, flags=list(seg.flags)))
        derived = version.derive(STAGE_LLM, segments, edits, producer={
            "model": getattr(self.llm, "model", type(self.llm).__name__),
            "guard": self.guard,
            "batch_size": self.batch_size,
            "failed_batches": failures,
        })
        derived.partial = bool(failures)
        return derived

    def _reject_reason(self, before: str, after: str, glossary_terms: set[str]) -> Optional[str]:
        changes = profile_changes(before, after)
        for kind in ("numbers", "dates", "negations"):
            if kind in changes:
                return f"meaning_change:{kind}:{json.dumps(changes[kind])}"
        if "names" in changes:
            before_words = set(re.findall(r"[a-z']+", before.lower()))
            after_words = set(re.findall(r"[a-z']+", after.lower()))
            # A capitalisation-only change ("snowflake" -> "Snowflake") is not a new name.
            added = [n for n in changes["names"]["added"] if n not in glossary_terms and n not in before_words]
            removed = [n for n in changes["names"]["removed"] if n not in after_words]
            if added or (removed and not added and not any(n in glossary_terms for n in changes["names"]["added"])):
                return f"meaning_change:names:{json.dumps(changes['names'])}"
        ratio = _token_edit_ratio(before, after)
        if ratio > self.max_edit_ratio:
            return f"excessive_rewrite:{ratio:.2f}"
        return None
