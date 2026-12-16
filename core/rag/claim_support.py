"""Claim-level support assessment for generated answers.

The previous validator scored a whole answer by vocabulary overlap with all
retrieved text, which accepted answers that reused the right words with the
wrong number, date, person or polarity.  This module instead:

1. splits the answer into claims (sentences / bullet items);
2. resolves each claim's ``[S n]`` citations to retrieved chunks;
3. finds the best supporting *segment window* inside those chunks;
4. requires every critical token in the claim (numbers, dates, negations,
   names) to be present in that evidence, and enough content-word coverage;
5. optionally asks an NLI cross-encoder whether the evidence entails the claim.

Each claim is returned with its evidence (recording, version, segment ids,
speaker, start/end) or with an explicit ``UNSUPPORTED`` status.  Nothing here
invents a timestamp: when the source had none, the evidence says so.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from core.factcheck.critical import (
    extract_dates, extract_names, extract_negations, extract_numbers, normalize_unicode,
)
from core.rag.schemas import RetrievedChunk
from core.rag.segment_chunking import chunk_segments

ABSTAIN_PATTERNS = re.compile(
    r"insufficient[_ ]evidence|not (?:enough|sufficient) (?:evidence|information)|"
    r"(?:does|do|did) not (?:mention|say|specify|state|contain)|not (?:mentioned|stated|specified|discussed)|"
    r"no (?:information|evidence|mention)|cannot (?:be )?(?:determine|answer|find)|could not find|"
    r"unable to (?:determine|answer|find)|isn't (?:mentioned|specified)",
    re.I,
)
_CITATION = re.compile(r"\[(?:S(?:OURCE)?\s*)?(\d+)(?:\s*[,;]\s*(?:S(?:OURCE)?\s*)?(\d+))*\]", re.I)
_STOP = set("""a an the and or but if of to in on at by for with from as is are was were be been being it its this
that these those i we you he she they them our your their my me us do does did will would should could can may
might must shall have has had not no yes so than then there here what which who whom whose when where why how
about into over under again further once also just only very more most some any each other such own same too
said says say according mentioned meeting""".split())


@dataclass
class ClaimEvidence:
    chunk_id: str
    recording_id: Optional[str]
    transcript_version: Optional[str]
    segment_ids: list[str]
    speaker: Optional[str]
    start_time: Optional[float]
    end_time: Optional[float]
    quote: str
    source_index: int
    title: Optional[str] = None
    meeting_date: Optional[str] = None


@dataclass
class ClaimAssessment:
    text: str
    cited_sources: list[int]
    status: str                       # SUPPORTED | PARTIALLY_SUPPORTED | UNSUPPORTED
    coverage: float
    missing_critical: list[str] = field(default_factory=list)
    evidence: Optional[ClaimEvidence] = None
    nli_entailment: Optional[float] = None
    reasons: list[str] = field(default_factory=list)


def split_claims(answer: str) -> list[str]:
    text = answer.strip()
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\[\-*•])|\n+\s*(?:[-*•]|\d+[.)])?\s*", text)
    claims = []
    for part in parts:
        part = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", part or "").strip()
        if re.findall(r"[A-Za-z0-9]+", _CITATION.sub("", part)):
            claims.append(part)
    return claims


def cited_indices(claim: str) -> list[int]:
    out: list[int] = []
    for match in _CITATION.finditer(claim):
        for value in re.findall(r"\d+", match.group(0)):
            out.append(int(value))
    return sorted(set(out))


def content_words(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+(?:'[a-z]+)?", normalize_unicode(text).lower())
    return {w for w in words if w not in _STOP and len(w) > 1}


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def _coverage(claim_words: set[str], evidence_words: set[str]) -> float:
    if not claim_words:
        return 1.0
    stems = {_stem(w) for w in evidence_words}
    hit = sum(1 for w in claim_words if w in evidence_words or _stem(w) in stems)
    return hit / len(claim_words)


class ClaimSupportChecker:
    def __init__(self, nli_scorer=None, min_coverage: float = 0.5, window: int = 2) -> None:
        self.nli = nli_scorer
        self.min_coverage = min_coverage
        self.window = window

    def is_abstention(self, answer: str) -> bool:
        stripped = _CITATION.sub("", answer).strip()
        return bool(ABSTAIN_PATTERNS.search(stripped)) and len(stripped.split()) < 60

    def assess(self, answer: str, sources: list[RetrievedChunk], question: str = "") -> dict:
        if self.is_abstention(answer):
            return {"status": "ABSTAINED", "claims": [], "supported_ratio": None}
        claims = split_claims(_strip_preamble(answer))
        if not claims:
            return {"status": "UNSUPPORTED", "claims": [], "supported_ratio": 0.0}
        assessed = [self.assess_claim(c, sources, question) for c in claims]
        supported = sum(a.status == "SUPPORTED" for a in assessed)
        partial = sum(a.status == "PARTIALLY_SUPPORTED" for a in assessed)
        ratio = supported / len(assessed)
        if supported == len(assessed):
            status = "SUPPORTED"
        elif supported + partial > 0:
            status = "PARTIALLY_SUPPORTED"
        else:
            status = "UNSUPPORTED"
        return {"status": status, "claims": assessed, "supported_ratio": round(ratio, 4)}

    def assess_claim(self, claim: str, sources: list[RetrievedChunk], question: str = "") -> ClaimAssessment:
        cited = cited_indices(claim)
        reasons: list[str] = []
        candidates = [(i, sources[i - 1]) for i in cited if 1 <= i <= len(sources)]
        if cited and not candidates:
            reasons.append("citation points to a source that was not retrieved")
        if not cited:
            reasons.append("claim has no citation; checked against all retrieved sources")
            candidates = list(enumerate(sources, 1))
        body = re.sub(r"\s+([.,;:!?])", r"\1", _CITATION.sub("", claim)).strip()
        claim_words = content_words(body)
        # Names the user's question already supplies ("…the Snowflake cap?") are the premise of
        # the question, not new claims, so they need not reappear in the supporting window.
        # Numbers, dates and negations are never exempt.
        question_l = normalize_unicode(question or "").lower()
        critical = {
            "numbers": extract_numbers(body),
            "dates": extract_dates(body),
            "negations": extract_negations(body),
            "names": [n.lower() for n in extract_names(body)
                      if not re.search(rf"\b{re.escape(n.lower())}\b", question_l)],
        }

        def search(pool):
            found: tuple[float, int, Optional[ClaimEvidence], list[str]] = (-1.0, 99, None, [])
            for source_index, chunk in pool:
                for evidence, ev_text in self._windows(source_index, chunk):
                    missing = self._missing_critical(critical, ev_text, evidence)
                    cov = _coverage(claim_words, content_words(ev_text))
                    key = (-len(missing), cov)
                    if found[2] is None or key > (-len(found[3]), found[0]):
                        found = (cov, len(missing), evidence, missing)
            return found

        best = search(candidates)
        if cited and (best[3] or best[0] < self.min_coverage):
            # The model may cite the wrong source label; look for real support in the other
            # retrieved sources and report where it actually is.
            others = [(i, c) for i, c in enumerate(sources, 1) if i not in cited]
            alt = search(others)
            if alt[2] is not None and not alt[3] and alt[0] >= self.min_coverage:
                reasons.append(f"citation corrected: cited {', '.join(f'S{i}' for i in cited)}, "
                               f"support found in S{alt[2].source_index}")
                best = alt
        coverage, _, evidence, missing = best
        coverage = max(0.0, coverage)
        nli_score = None
        if evidence is not None and self.nli is not None:
            try:
                nli_score = float(self.nli.entailment(evidence.quote, body))
            except Exception as exc:  # NLI is an optional extra signal
                reasons.append(f"nli unavailable: {exc}")
        if evidence is None:
            status = "UNSUPPORTED"
            reasons.append("no evidence available")
        elif missing:
            # A wrong or unsupported number, date, name or negation is never "partially" right.
            status = "UNSUPPORTED"
            reasons.append("critical facts not found in evidence: " + ", ".join(missing))
        elif coverage >= self.min_coverage:
            status = "SUPPORTED"
        elif coverage >= self.min_coverage * 0.6:
            status = "PARTIALLY_SUPPORTED"
            reasons.append(f"low content overlap ({coverage:.2f})")
        else:
            status = "UNSUPPORTED"
            reasons.append(f"low content overlap ({coverage:.2f})")
        if status == "SUPPORTED" and nli_score is not None and nli_score < 0.2:
            status = "PARTIALLY_SUPPORTED"
            reasons.append(f"NLI entailment low ({nli_score:.2f})")
        return ClaimAssessment(body, cited, status, round(coverage, 3), missing, evidence, nli_score, reasons)

    def _windows(self, source_index: int, chunk: RetrievedChunk):
        segments = chunk_segments(chunk.metadata)
        meta = chunk.metadata
        if not segments:
            start = meta.get("start_time")
            end = meta.get("end_time")
            yield ClaimEvidence(
                chunk.chunk_id, meta.get("recording_id") or meta.get("meeting_id") or None,
                meta.get("transcript_version"), [], meta.get("speaker") or None,
                start if isinstance(start, (int, float)) and start >= 0 else None,
                end if isinstance(end, (int, float)) and end >= 0 else None,
                chunk.text[:400], source_index, meta.get("title"), meta.get("meeting_date") or None,
            ), chunk.text
            return
        size = len(segments)
        for i in range(size):
            for width in range(1, min(self.window, size - i) + 1):
                window = segments[i:i + width]
                timed = [s for s in window if s["start"] is not None and s["start"] >= 0]
                speakers = sorted({s["speaker"] for s in window})
                quote = " ".join(s["text"] for s in window)
                ev_text = " ".join(f'{s["speaker"]}: {s["text"]}' for s in window)
                yield ClaimEvidence(
                    chunk.chunk_id, meta.get("recording_id") or meta.get("meeting_id") or None,
                    meta.get("transcript_version"), [s["segment_id"] for s in window],
                    ", ".join(speakers), timed[0]["start"] if timed else None,
                    max(s["end"] for s in timed) if timed else None, quote, source_index,
                    meta.get("title"), meta.get("meeting_date") or None,
                ), ev_text

    @staticmethod
    def _missing_critical(critical: dict, evidence_text: str, evidence: ClaimEvidence) -> list[str]:
        missing = []
        # The recording's own metadata (title, meeting date) is evidence of *which* meeting.
        evidence_text = f"{evidence_text} {evidence.title or ''} {evidence.meeting_date or ''}"
        ev_numbers = extract_numbers(evidence_text)
        for n in critical["numbers"]:
            if n not in ev_numbers:
                missing.append(f"number {n}")
        ev_dates = extract_dates(evidence_text)
        for d in critical["dates"]:
            if d not in ev_dates:
                missing.append(f"date {d}")
        ev_neg = extract_negations(evidence_text)
        if critical["negations"] and not ev_neg:
            missing.append("negation")
        lowered = normalize_unicode(evidence_text).lower()
        for name in critical["names"]:
            if not re.search(rf"\b{re.escape(name)}\b", lowered):
                missing.append(f"name {name}")
        return missing


def _strip_preamble(answer: str) -> str:
    return re.sub(r"^\s*(?:answer|final answer)\s*:\s*", "", answer.strip(), flags=re.I)


class NLIScorer:
    """Optional entailment scorer using a local sentence-transformers cross-encoder."""

    def __init__(self, model_name: str = "cross-encoder/nli-deberta-v3-xsmall") -> None:
        from sentence_transformers import CrossEncoder
        self.model = CrossEncoder(model_name)
        labels = getattr(self.model.model.config, "id2label", {}) or {}
        self.entail_index = next((int(k) for k, v in labels.items() if "entail" in str(v).lower()), 1)

    def entailment(self, premise: str, hypothesis: str) -> float:
        import numpy as np
        logits = np.asarray(self.model.predict([(premise, hypothesis)]))[0]
        probs = np.exp(logits - logits.max())
        probs = probs / probs.sum()
        return float(probs[self.entail_index])
