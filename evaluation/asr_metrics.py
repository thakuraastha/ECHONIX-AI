"""Transcription metrics: WER, CER, critical-fact errors, correction deltas, speaker attribution.

All metrics are computed on *normalised* tokens so that formatting choices
("$42,000" vs "42,000 dollars", "March 6th" vs "March sixth") are not counted
as recognition errors, while real changes of value are.  The normaliser is
applied identically to the reference and every hypothesis.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from typing import Iterable, Optional

import numpy as np

from core.factcheck.critical import (
    MONTHS, NEGATIONS, NUMBER_WORDS, ORDINAL_WORDS, SCALE_WORDS, WEEKDAYS, normalize_unicode, words_to_number,
)

_CONTRACTION_SPLIT = re.compile(r"[^\w'$%.]+")
# Spelling variants that are not recognition errors (documented convention).
_VARIANTS = {"licence": "license", "okay": "ok", "colour": "color", "organisation": "organization",
             "prioritise": "prioritize", "cancelled": "canceled", "programme": "program", "behaviour": "behavior",
             "analyse": "analyze", "favour": "favor", "centre": "center", "alright": "all right"}


def normalize_tokens(text: str) -> list[str]:
    text = normalize_unicode(text).lower()
    text = re.sub(r"(\d),(\d{3})", r"\1\2", text)
    text = re.sub(r"(\d),(\d{3})", r"\1\2", text)
    text = re.sub(r"\$\s?(\d+(?:\.\d+)?)(\s*(?:million|billion|thousand))?", r"\1\2 dollars", text)
    text = re.sub(r"(\d)%", r"\1 percent", text)
    text = re.sub(r"\b(\d+)(?:st|nd|rd|th)\b", r"\1", text)
    text = re.sub(r"(\d+):(\d{2})", r"\1 \2", text)
    text = text.replace("-", " ").replace("—", " ").replace("–", " ")
    raw = [t.strip(".'") for t in _CONTRACTION_SPLIT.split(text)]
    raw = [t for t in raw if t and t not in {"um", "uh", "hmm"}]
    out: list[str] = []
    run: list[str] = []

    def flush():
        if run:
            value = words_to_number(run)
            out.extend([str(value)] if value is not None else run)
            run.clear()

    for token in raw:
        if token in NUMBER_WORDS or (run and token in SCALE_WORDS and token != "million"):
            run.append(token)
            continue
        flush()
        if token in ORDINAL_WORDS:
            out.append(str(ORDINAL_WORDS[token]))
        elif re.fullmatch(r"\d+\.0+", token):
            out.append(token.split(".")[0])
        else:
            out.extend(_VARIANTS.get(token, token).split())
    flush()
    # "the 6 of march" == "march 6": drop filler "the"/"of" between number and month
    joined = " ".join(out)
    joined = re.sub(r"\bthe (\d+) of (" + "|".join(MONTHS) + r")\b", r"\2 \1", joined)
    joined = re.sub(r"\b(\d+) of (" + "|".join(MONTHS) + r")\b", r"\2 \1", joined)
    return joined.split()


@dataclass
class Op:
    kind: str                 # eq | sub | del | ins
    ref_i: Optional[int]
    hyp_i: Optional[int]
    ref: Optional[str]
    hyp: Optional[str]


def align(ref: list[str], hyp: list[str]) -> list[Op]:
    """Minimum-edit alignment; among equal-cost alignments prefer more exact matches.

    Cost is ``edits * E`` plus small tie-breakers (``-1`` per exact match,
    ``0..100`` per substitution by character dissimilarity) with ``E`` large
    enough that the edit count (and therefore WER) is always minimal.  Ties
    are broken towards aligning identical words and pairing similar words
    ("northwind"/"north") rather than chaining unrelated substitutions.
    """
    from difflib import SequenceMatcher
    E = 1_000_000
    cache: dict[tuple[str, str], int] = {}

    def sub_cost(a: str, b: str) -> int:
        if a == b:
            return -1
        key = (a, b)
        if key not in cache:
            cache[key] = E + int(round(100 * (1 - SequenceMatcher(None, a, b).ratio())))
        return cache[key]

    n, m = len(ref), len(hyp)
    d = np.zeros((n + 1, m + 1), dtype=np.int64)
    d[:, 0] = np.arange(n + 1) * (E + 100)
    d[0, :] = np.arange(m + 1) * (E + 100)
    for i in range(1, n + 1):
        r = ref[i - 1]
        for j in range(1, m + 1):
            d[i, j] = min(d[i - 1, j] + E + 100, d[i, j - 1] + E + 100, d[i - 1, j - 1] + sub_cost(r, hyp[j - 1]))
    ops: list[Op] = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and d[i, j] == d[i - 1, j - 1] + sub_cost(ref[i - 1], hyp[j - 1]):
            ops.append(Op("eq" if ref[i - 1] == hyp[j - 1] else "sub", i - 1, j - 1, ref[i - 1], hyp[j - 1]))
            i, j = i - 1, j - 1
        elif i > 0 and d[i, j] == d[i - 1, j] + E + 100:
            ops.append(Op("del", i - 1, None, ref[i - 1], None))
            i -= 1
        else:
            ops.append(Op("ins", None, j - 1, None, hyp[j - 1]))
            j -= 1
    return ops[::-1]


def edit_distance(a: str, b: str) -> int:
    """Character Levenshtein distance, vectorised over rows."""
    if not a:
        return len(b)
    if not b:
        return len(a)
    bv = np.frombuffer(b.encode("utf-32-le"), dtype=np.uint32)
    prev = np.arange(len(b) + 1, dtype=np.int64)
    idx = np.arange(len(b) + 1, dtype=np.int64)
    for i, ch in enumerate(a, 1):
        cost = (bv != ord(ch)).astype(np.int64)
        base = np.empty_like(prev)
        base[0] = i
        base[1:] = np.minimum(prev[1:] + 1, prev[:-1] + cost)
        prev = np.minimum.accumulate(base - idx) + idx
    return int(prev[-1])


def wer(ref: list[str], hyp: list[str]) -> dict:
    ops = align(ref, hyp)
    counts = {k: sum(o.kind == k for o in ops) for k in ("sub", "del", "ins", "eq")}
    errors = counts["sub"] + counts["del"] + counts["ins"]
    return {"wer": errors / max(1, len(ref)), "ref_words": len(ref), **counts, "errors": errors, "ops": ops}


def cer(ref_text: str, hyp_text: str) -> float:
    r = " ".join(normalize_tokens(ref_text))
    h = " ".join(normalize_tokens(hyp_text))
    return edit_distance(r, h) / max(1, len(r))


# ── Critical-token classes ─────────────────────────────────────────────────
def token_class(token: str, names: set[str]) -> Optional[str]:
    if re.fullmatch(r"\d+(?:\.\d+)?", token):
        return "number"
    if token in MONTHS or token in WEEKDAYS or token in ("today", "tomorrow", "yesterday"):
        return "date"
    if token in names:
        return "name"
    if token in NEGATIONS or token.endswith("n't"):
        return "negation"
    return None


def glossary_tokens(glossary: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for term in glossary:
        out.update(normalize_tokens(term))
    return {t for t in out if not re.fullmatch(r"\d+", t)}


def critical_errors(ops: list[Op], names: set[str]) -> dict:
    stats: dict[str, dict] = {c: {"total": 0, "errors": 0, "examples": []} for c in ("number", "date", "name", "negation")}
    meaning_changing = []
    for op in ops:
        rc = token_class(op.ref, names) if op.ref else None
        hc = token_class(op.hyp, names) if op.hyp else None
        if rc:
            stats[rc]["total"] += 1
            if op.kind != "eq":
                stats[rc]["errors"] += 1
                if len(stats[rc]["examples"]) < 8:
                    stats[rc]["examples"].append(f"{op.ref} → {op.hyp or '∅'}")
        if op.kind in ("sub", "ins") and (rc in ("number", "date", "negation") or hc in ("number", "date", "negation")):
            meaning_changing.append(f"{op.ref or '∅'} → {op.hyp}")
        elif op.kind == "del" and rc in ("number", "date", "negation"):
            meaning_changing.append(f"{op.ref} → ∅")
    for c in stats.values():
        c["error_rate"] = round(c["errors"] / c["total"], 4) if c["total"] else None
    return {"classes": stats, "meaning_changing": meaning_changing}


def error_keys(ops: list[Op]) -> set[tuple]:
    """Identify errors by reference position so two hypotheses can be compared."""
    keys, last_ref = set(), -1
    for op in ops:
        if op.kind == "eq":
            last_ref = op.ref_i
        elif op.kind in ("sub", "del"):
            keys.add((op.kind if op.kind == "del" else "sub", op.ref_i, op.ref, op.hyp))
            last_ref = op.ref_i
        else:
            keys.add(("ins", last_ref, None, op.hyp))
    return keys


def correction_delta(raw_ops: list[Op], new_ops: list[Op], names: set[str]) -> dict:
    """Which raw errors a correction fixed, and which new errors it introduced."""
    def at_ref(keys):
        return {(k[1], k[0] if k[0] == "ins" else "x", k[3] if k[0] == "ins" else None) for k in keys}

    raw_keys, new_keys = error_keys(raw_ops), error_keys(new_ops)
    raw_pos, new_pos = at_ref(raw_keys), at_ref(new_keys)
    # an error at the same reference position counts as "still wrong" even if the wrong word changed
    corrected = [k for k in raw_keys if (k[1], "ins" if k[0] == "ins" else "x", k[3] if k[0] == "ins" else None) not in new_pos]
    introduced = [k for k in new_keys if (k[1], "ins" if k[0] == "ins" else "x", k[3] if k[0] == "ins" else None) not in raw_pos]
    changed = [k for k in new_keys if k[0] == "sub" and (k[1], "x", None) in raw_pos and k not in raw_keys]

    def fmt(k):
        return f"{k[2] or '∅'} → {k[3] or '∅'} (ref#{k[1]})"

    def critical(k):
        return token_class(k[2], names) if k[2] else (token_class(k[3], names) if k[3] else None)

    introduced_ins = [k for k in introduced if k[0] == "ins"]
    return {
        "raw_errors": len(raw_keys), "new_errors": len(new_keys),
        "corrected": len(corrected), "introduced": len(introduced),
        "changed_but_still_wrong": len(changed),
        "introduced_insertions": len(introduced_ins),
        "corrected_critical": sum(1 for k in corrected if critical(k)),
        "introduced_critical": sum(1 for k in introduced if critical(k)),
        "examples_corrected": [fmt(k) for k in sorted(corrected, key=lambda k: (k[1] or -1))][:12],
        "examples_introduced": [fmt(k) for k in sorted(introduced, key=lambda k: (k[1] or -1))][:12],
    }


# ── Speaker attribution & timing ───────────────────────────────────────────
def speaker_attribution(reference: list[dict], segments: list[dict]) -> dict:
    """Utterance- and time-weighted speaker error with the best label mapping.

    Hypothesis labels are anonymous, so each label is mapped to the reference
    speaker that maximises total agreement (exhaustive search over one-to-one
    mappings when small, greedy otherwise).  ``UNKNOWN`` is never mapped and
    always counts as an error ("unattributed").
    """
    def overlap(a0, a1, b0, b1):
        return max(0.0, min(a1, b1) - max(a0, b0))

    labels = sorted({s["speaker"] for s in segments if s["speaker"] != "UNKNOWN"})
    ref_speakers = sorted({u["speaker"] for u in reference})
    matrix = {(lab, spk): 0.0 for lab in labels for spk in ref_speakers}
    predicted = []
    for utt in reference:
        best, label = 0.0, "UNKNOWN"
        for seg in segments:
            ov = overlap(utt["start"], utt["end"], seg["start"], seg["end"])
            if ov > best:
                best, label = ov, seg["speaker"]
        predicted.append(label)
        for seg in segments:
            if seg["speaker"] != "UNKNOWN":
                matrix[(seg["speaker"], utt["speaker"])] += overlap(utt["start"], utt["end"], seg["start"], seg["end"])
    mapping: dict[str, str] = {}
    if labels and len(labels) <= 7 and len(ref_speakers) <= 7:
        best_score = -1.0
        for perm in itertools.permutations(ref_speakers, min(len(labels), len(ref_speakers))):
            for chosen in itertools.permutations(labels, len(perm)):
                score = sum(matrix[(lab, spk)] for lab, spk in zip(chosen, perm))
                if score > best_score:
                    best_score, mapping = score, dict(zip(chosen, perm))
    else:
        for (lab, spk), _ in sorted(matrix.items(), key=lambda kv: -kv[1]):
            if lab not in mapping and spk not in mapping.values():
                mapping[lab] = spk
    correct = sum(1 for utt, lab in zip(reference, predicted) if mapping.get(lab) == utt["speaker"])
    total_time = sum(u["end"] - u["start"] for u in reference)
    correct_time = sum(matrix.get((lab, spk), 0) for lab, spk in mapping.items())
    return {
        "utterances": len(reference),
        "attribution_error_rate": round(1 - correct / max(1, len(reference)), 4),
        "unattributed": sum(1 for lab in predicted if lab == "UNKNOWN"),
        "time_weighted_error": round(1 - correct_time / max(1e-9, total_time), 4),
        "hyp_speakers": len(labels), "ref_speakers": len(ref_speakers), "mapping": mapping,
    }


def timestamp_offsets(reference: list[dict], segments: list[dict]) -> dict:
    starts = [s["start"] for s in segments if s["start"] >= 0]
    if not starts:
        return {"median_abs_start_offset_s": None, "max_abs_start_offset_s": None}
    offsets = [min(abs(u["start"] - s) for s in starts) for u in reference]
    return {"median_abs_start_offset_s": round(float(np.median(offsets)), 3),
            "p90_abs_start_offset_s": round(float(np.percentile(offsets, 90)), 3),
            "max_abs_start_offset_s": round(float(max(offsets)), 3)}
