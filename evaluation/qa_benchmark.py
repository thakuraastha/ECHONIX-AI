"""Timestamp-grounded RAG benchmark.

Runs every question in datasets/qa_benchmark.json against an index of the five
eval recordings, for one or more transcript sources:

* ``reference`` – the reference transcripts (isolates retrieval + generation from ASR errors)
* ``asr``       – the pipeline's own transcript version (realistic end-to-end)

Retrieval and answering are scored independently:

* retrieval: evidence recall@k / hit@k by time overlap with the gold utterances;
* answering: rubric correctness, abstention on unanswerable questions, false
  abstention, evidence accuracy (does the supporting segment overlap gold
  evidence), claim-level unsupported rate, required speaker named, latency.

The old vocabulary-overlap validator is run on the *same* draft answers so the
two grounding checks can be compared directly.  Per-question results, including
failures, are written to evaluation/reports/rag/.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.factcheck.critical import normalize_unicode  # noqa: E402
from core.rag.embeddings import EmbeddingService  # noqa: E402
from core.rag.grounding_validator import GroundingValidator  # noqa: E402
from core.rag.llm_service import OllamaAdapter  # noqa: E402
from core.rag.rag_pipeline import RAGPipeline  # noqa: E402
from core.rag.segment_chunking import chunk_segments  # noqa: E402
from core.rag.vector_store import ChromaVectorStore  # noqa: E402
from core.transcript.schema import Segment, TranscriptVersion  # noqa: E402

DATA = ROOT / "evaluation" / "datasets"
OUT = ROOT / "evaluation" / "reports" / "rag"


class FixedRouter:
    def __init__(self, model: str) -> None:
        self.model = model

    def select(self, requested: str, complexity: str) -> str:
        return self.model


def load_ref(rid: str) -> dict:
    return json.loads((DATA / "references" / f"{rid}.json").read_text())


def reference_version(ref: dict) -> TranscriptVersion:
    segs = [Segment(id=f"s{i:04d}", start=u["start"], end=u["end"], text=u["text"], speaker=u["speaker"],
                    speaker_name=u["speaker"], speaker_source="reference") for i, u in enumerate(ref["utterances"])]
    return TranscriptVersion(ref["recording_id"], 1, "reference", segs, duration_seconds=ref["duration_seconds"])


def asr_version(rid: str, config: str) -> TranscriptVersion:
    path = ROOT / "evaluation" / "reports" / "transcription" / "versions" / rid / f"{config}.json"
    return TranscriptVersion.from_json(path.read_text())


def matches(text: str, term: str) -> bool:
    t = normalize_unicode(text).lower().replace(",", "")
    term = normalize_unicode(term).lower().replace(",", "")
    return re.search(rf"(?<![\w.]){re.escape(term)}(?![\w])", t) is not None


def rubric_score(answer: str, rubric: dict) -> tuple[str, int, int]:
    groups = rubric.get("required", [])
    hits = sum(any(matches(answer, alt) for alt in group) for group in groups)
    if any(matches(answer, f) for f in rubric.get("forbidden", [])):
        return "incorrect", hits, len(groups)
    if groups and hits == len(groups):
        return "correct", hits, len(groups)
    return ("partial" if hits else "incorrect"), hits, len(groups)


def overlap(a0, a1, b0, b1) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def evidence_spans(q: dict, refs: dict) -> list[tuple[str, float, float, str]]:
    spans = []
    for rid, uid in q["evidence"]:
        utt = next(u for u in refs[rid]["utterances"] if u["id"] == uid)
        spans.append((rid, utt["start"], utt["end"], uid))
    return spans


def span_hit(rid: str, start, end, spans) -> set[str]:
    hit = set()
    if start is None or end is None:
        return hit
    for srid, s0, s1, uid in spans:
        if srid == rid and overlap(start, end, s0, s1) >= 0.3 * max(0.1, s1 - s0):
            hit.add(f"{srid}:{uid}")
    return hit


def retrieved_hits(sources, spans) -> set[str]:
    hit = set()
    for src in sources:
        rid = src.metadata.get("recording_id") or src.metadata.get("meeting_id")
        segs = chunk_segments(src.metadata)
        if segs:
            for seg in segs:
                hit |= span_hit(rid, seg["start"], seg["end"], spans)
        else:
            hit |= span_hit(rid, src.metadata.get("start_time"), src.metadata.get("end_time"), spans)
    return hit


def run_source(name: str, versions: dict, questions: list, refs: dict, model: str, top_k: int) -> dict:
    tmp = tempfile.mkdtemp(prefix=f"echonix-qa-{name}-")
    try:
        pipeline = RAGPipeline(vector_store=ChromaVectorStore(tmp, f"qa_{name}"), embeddings=EmbeddingService(),
                               llm=OllamaAdapter())
        pipeline.router = FixedRouter(model)
        index_started = time.perf_counter()
        for rid, version in versions.items():
            pipeline.index_transcript_version(version, transcript_id=f"t-{rid}", meeting_id=rid,
                                              title=refs[rid]["title"], meeting_date=refs[rid]["date"])
        index_s = time.perf_counter() - index_started
        pipeline.embeddings.embed_query("warm-up")   # exclude model loading from latency
        old_validator = GroundingValidator()
        rows = []
        for q in questions:
            spans = evidence_spans(q, refs)
            scope = list(versions)
            r_started = time.perf_counter()
            sources = pipeline.retriever.search(q["question"], "default", scope, top_k)
            retrieval_ms = (time.perf_counter() - r_started) * 1000
            hits = retrieved_hits(sources, spans)
            gold = {f"{rid}:{uid}" for rid, _, _, uid in spans}
            result = pipeline.ask(q["question"], scope, model, top_k)
            final, draft = result["answer"], result.get("raw_answer") or ""
            abstained = result["abstained"]
            if q["answerable"]:
                outcome = "false_abstention" if abstained else rubric_score(final, q["rubric"])[0]
                draft_outcome = rubric_score(draft, q["rubric"])[0] if draft else "no_draft"
            else:
                outcome = "correct_abstention" if abstained else "hallucinated_answer"
                draft_outcome = "n/a"
            claims = result.get("claims", [])
            ev_hit = None
            if claims and q["answerable"]:
                ev_hit = any(
                    c.get("evidence") and span_hit(c["evidence"]["recording_id"], c["evidence"]["start_time"],
                                                   c["evidence"]["end_time"], spans)
                    for c in claims if c["status"] != "UNSUPPORTED")
            speaker_ok = None
            if q.get("speaker") and not abstained:
                speaker_ok = matches(final, q["speaker"].split()[0])
            old_status = old_validator.validate(draft, sources) if draft else "INSUFFICIENT_EVIDENCE"
            rows.append({
                "id": q["id"], "category": q["category"], "question": q["question"], "answerable": q["answerable"],
                "gold_evidence": [{"recording_id": rid, "utterance": uid, "start": s0, "end": s1}
                                  for rid, s0, s1, uid in spans],
                "temporal": q.get("temporal"), "required_speaker": q.get("speaker"),
                "retrieval": {"recall": round(len(hits & gold) / len(gold), 4) if gold else None,
                              "hit": bool(hits & gold) if gold else None, "retrieved": [
                                  {"chunk": s.chunk_id.split(":", 2)[-1][:40], "recording_id": s.metadata.get("recording_id"),
                                   "start": s.metadata.get("start_time"), "end": s.metadata.get("end_time")} for s in sources],
                              "latency_ms": round(retrieval_ms, 1)},
                "answer": final, "draft_answer": draft, "outcome": outcome, "draft_outcome": draft_outcome,
                "abstained": abstained, "abstention_reason": result.get("abstention_reason"),
                "grounding_status": result["grounding_status"], "old_validator_status": old_status,
                "claims": [{"text": c["text"], "status": c["status"], "coverage": c["coverage"],
                            "missing_critical": c["missing_critical"],
                            "evidence": None if not c.get("evidence") else {
                                k: c["evidence"][k] for k in ("recording_id", "segment_ids", "speaker", "start_time", "end_time", "quote")}}
                           for c in claims],
                "removed_claims": len(result.get("removed_claims", [])),
                "uncertainty": result.get("uncertainty", []),
                "evidence_correct": ev_hit, "speaker_named": speaker_ok,
                "latency_ms": result["latency_ms"],
            })
            print(f"[{name}] {q['id']} {outcome:20s} draft={draft_outcome:10s} grounding={result['grounding_status']}", flush=True)
        return {"index_seconds": round(index_s, 2), "rows": rows}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def summarize(rows: list[dict]) -> dict:
    ans = [r for r in rows if r["answerable"]]
    una = [r for r in rows if not r["answerable"]]
    rec = [r["retrieval"]["recall"] for r in ans if r["retrieval"]["recall"] is not None]
    claims = [c for r in rows for c in r["claims"]]

    def rate(items, pred):
        return round(sum(1 for i in items if pred(i)) / len(items), 4) if items else None
    # Validator comparison on answerable drafts: does the validator flag drafts that are wrong?
    drafts = [r for r in ans if r["draft_outcome"] in ("correct", "partial", "incorrect")]
    wrong = [r for r in drafts if r["draft_outcome"] == "incorrect"]
    right = [r for r in drafts if r["draft_outcome"] == "correct"]
    by_cat: dict[str, dict] = {}
    for r in rows:
        c = by_cat.setdefault(r["category"], {"n": 0, "correct": 0})
        c["n"] += 1
        c["correct"] += r["outcome"] in ("correct", "correct_abstention")
    return {
        "questions": len(rows), "answerable": len(ans), "unanswerable": len(una),
        "retrieval_recall_at_k": round(statistics.mean(rec), 4) if rec else None,
        "retrieval_hit_at_k": rate(ans, lambda r: r["retrieval"]["hit"]),
        "answer_correct": rate(ans, lambda r: r["outcome"] == "correct"),
        "answer_partial": rate(ans, lambda r: r["outcome"] == "partial"),
        "answer_incorrect": rate(ans, lambda r: r["outcome"] == "incorrect"),
        "false_abstention": rate(ans, lambda r: r["outcome"] == "false_abstention"),
        "draft_answer_correct": rate(ans, lambda r: r["draft_outcome"] == "correct"),
        "unanswerable_abstention": rate(una, lambda r: r["outcome"] == "correct_abstention"),
        "hallucinated_on_unanswerable": rate(una, lambda r: r["outcome"] == "hallucinated_answer"),
        "evidence_accuracy": rate([r for r in ans if r["evidence_correct"] is not None], lambda r: r["evidence_correct"]),
        "claims_total": len(claims),
        "unsupported_claim_rate": rate(claims, lambda c: c["status"] == "UNSUPPORTED"),
        "speaker_named_when_required": rate([r for r in rows if r["speaker_named"] is not None], lambda r: r["speaker_named"]),
        "validator_comparison": {
            "wrong_drafts": len(wrong), "correct_drafts": len(right),
            "old_validator_flags_wrong": rate(wrong, lambda r: r["old_validator_status"] != "SUPPORTED"),
            "new_checker_flags_wrong": rate(wrong, lambda r: r["grounding_status"] != "SUPPORTED"),
            "old_validator_flags_correct": rate(right, lambda r: r["old_validator_status"] != "SUPPORTED"),
            "new_checker_flags_correct": rate(right, lambda r: r["grounding_status"] != "SUPPORTED"),
        },
        "latency_ms": {"mean": round(statistics.mean(r["latency_ms"] for r in rows), 1),
                       "median": round(statistics.median(r["latency_ms"] for r in rows), 1),
                       "p95": round(sorted(r["latency_ms"] for r in rows)[int(0.95 * (len(rows) - 1))], 1),
                       "retrieval_mean": round(statistics.mean(r["retrieval"]["latency_ms"] for r in rows), 1)},
        "by_category": by_cat,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sources", nargs="+", default=["reference", "asr"])
    parser.add_argument("--asr-config", default=None, help="transcript version to index (default: lowest eval WER)")
    parser.add_argument("--model", default="qwen2.5-coder:7b")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()

    bench = json.loads((DATA / "qa_benchmark.json").read_text())
    questions = bench["questions"][: args.limit] if args.limit else bench["questions"]
    refs = {rid: load_ref(rid) for rid in bench["scope"]}
    asr_config = args.asr_config
    if not asr_config:
        report = json.loads((ROOT / "evaluation" / "reports" / "transcription" / "transcription_report.json").read_text())
        agg = report["aggregate"]["eval"]
        asr_config = min(agg, key=lambda k: agg[k]["wer"])
    OUT.mkdir(parents=True, exist_ok=True)
    results = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "model": args.model, "top_k": args.top_k,
               "embedding_model": EmbeddingService().model_name, "asr_config": asr_config, "sources": {}}
    for source in args.sources:
        versions = {rid: reference_version(refs[rid]) if source == "reference" else asr_version(rid, asr_config)
                    for rid in bench["scope"]}
        run = run_source(source, versions, questions, refs, args.model, args.top_k)
        results["sources"][source] = {"summary": summarize(run["rows"]), "index_seconds": run["index_seconds"],
                                      "questions": run["rows"]}
        print(json.dumps({source: results["sources"][source]["summary"]}, indent=1))
    (OUT / "qa_results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
