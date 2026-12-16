"""Action-item / decision extraction and summary factuality evaluation.

    python evaluation/intelligence_eval.py actions     # rules + LLM extractors, reference + ASR transcripts
    python evaluation/intelligence_eval.py summaries   # baseline prompt vs factual-preservation prompt

Gold annotations: evaluation/datasets/meeting_annotations.json.  Outputs go to
evaluation/reports/intelligence/.  Every number in the reports is measured.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.intelligence.actions import extract_rule_based, extract_with_llm, reconcile  # noqa: E402
from core.intelligence.summary_factuality import introduced_unsupported, score_against_facts  # noqa: E402
from evaluation.qa_benchmark import asr_version, load_ref, reference_version  # noqa: E402

DATA = ROOT / "evaluation" / "datasets"
OUT = ROOT / "evaluation" / "reports" / "intelligence"
EVAL = ["ev01", "ev02", "ev03", "ev04", "ev05"]


def best_asr_config() -> tuple[str, dict]:
    report = json.loads((ROOT / "evaluation" / "reports" / "transcription" / "transcription_report.json").read_text())
    agg = report["aggregate"]["eval"]
    config = min(agg, key=lambda k: agg[k]["wer"])
    mappings = {rid: rec["scores"][config]["speaker"]["mapping"] for rid, rec in report["per_recording"].items()}
    return config, mappings


def llm_client(model: str):
    from core.llm.litellm_client import LiteLLMClient
    return LiteLLMClient(model=model, api_base="http://localhost:11434", temperature=0.0, max_tokens=3000)


def _overlap(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


def match_items(extracted, gold, ref, version):
    seg_time = {s.id: (s.start, s.end) for s in version.segments}
    utt_time = {u["id"]: (u["start"], u["end"]) for u in ref["utterances"]}
    pairs, used = [], set()
    for g in gold:
        g_spans = [utt_time[u] for u in g["evidence"]]
        best, best_score = None, 0.0
        for i, item in enumerate(extracted):
            if i in used:
                continue
            spans = [seg_time[s] for s in item.evidence_segment_ids if s in seg_time]
            time_hit = any(_overlap(a0, a1, b0, b1) > 0.2 for a0, a1 in spans for b0, b1 in g_spans)
            text = (item.task + " " + item.quote).lower().replace(",", "")
            term_hits = sum(1 for t in g["task_terms"] if t in text)
            score = (2 if time_hit else 0) + term_hits
            if (time_hit or term_hits >= 2) and term_hits >= 1 and score > best_score:
                best, best_score = i, score
        if best is not None:
            used.add(best)
            pairs.append((g, extracted[best]))
        else:
            pairs.append((g, None))
    unmatched = [item for i, item in enumerate(extracted) if i not in used]
    return pairs, unmatched


def owner_ok(item, gold_owner, mapping):
    if gold_owner is None:
        return item.owner is None
    if not item.owner:
        return False
    owner = item.owner.lower()
    mapped = (mapping or {}).get(item.owner, "").lower()
    return gold_owner.lower() in owner or gold_owner.lower() in mapped


def deadline_ok(item, terms):
    if terms is None:
        return item.deadline is None
    if not item.deadline:
        return False
    dl = item.deadline.lower()
    return all(t in dl for t in terms)


def eval_actions(model: str, skip_llm: bool) -> dict:
    ann = json.loads((DATA / "meeting_annotations.json").read_text())
    asr_config, mappings = best_asr_config()
    llm = None if skip_llm else llm_client(model)
    results = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "asr_config": asr_config, "model": model, "runs": {}}
    for source in ("reference", "asr"):
        for extractor in ("rules", "llm"):
            if extractor == "llm" and llm is None:
                continue
            key = f"{source}/{extractor}"
            rows, extras, per_meeting_items, latencies = [], [], [], []
            for rid in EVAL:
                ref = load_ref(rid)
                version = reference_version(ref) if source == "reference" else asr_version(rid, asr_config)
                started = time.perf_counter()
                if extractor == "rules":
                    items, errors = extract_rule_based(version), []
                else:
                    items, errors = extract_with_llm(version, llm)
                latencies.append(time.perf_counter() - started)
                per_meeting_items.append((ref["date"] + " " + rid, items))
                mapping = mappings.get(rid) if source == "asr" else None
                pairs, unmatched = match_items(items, ann["action_items"][rid], ref, version)
                for g, item in pairs:
                    row = {"recording_id": rid, "gold": g["id"], "kind": g["kind"], "matched": item is not None}
                    if item:
                        row.update({
                            "extracted_task": item.task, "owner": item.owner, "owner_source": item.owner_source,
                            "deadline": item.deadline, "status": item.status, "verification": item.verification,
                            "segments": item.evidence_segment_ids, "notes": item.notes,
                            "owner_correct": owner_ok(item, g["owner"], mapping),
                            "owner_invented": g["owner"] is None and item.owner is not None,
                            "deadline_correct": deadline_ok(item, g["deadline_terms"]),
                            "deadline_invented": g["deadline_terms"] is None and item.deadline is not None,
                            "status_correct": item.status in g["status_ok"],
                            "suggestion_promoted": "proposed" in g["status_ok"] and "agreed" not in g["status_ok"]
                            and item.status == "agreed",
                            "disagreement_kept": bool(item.disagreement) if g.get("disagreement") else None,
                        })
                    rows.append(row)
                for item in unmatched:
                    extras.append({"recording_id": rid, "task": item.task, "owner": item.owner, "deadline": item.deadline,
                                   "status": item.status, "verification": item.verification, "segments": item.evidence_segment_ids})
                if errors:
                    extras.append({"recording_id": rid, "extraction_errors": errors})
            matched = [r for r in rows if r["matched"]]
            extracted_total = len(matched) + len([e for e in extras if "task" in e])

            def rate(items, field):
                vals = [r[field] for r in items if r.get(field) is not None]
                return round(sum(vals) / len(vals), 4) if vals else None

            tracked = reconcile([m for m in per_meeting_items if m[0].endswith(("ev01", "ev02"))])
            cross = []
            for x in ann["cross_meeting"]:
                terms = next(a for a in ann["action_items"][x["later"][0]] if a["id"] == x["later"][1])["task_terms"]
                candidates = [t for t in tracked if sum(term in t.task.lower() for term in terms) >= 2]
                final = candidates[0] if candidates else None
                cross.append({"id": x["id"], "found": final is not None,
                              "final_status": final.status if final else None,
                              "status_correct": bool(final and final.status in x["expected_final_status"]),
                              "history_entries": len(final.history) if final else 0})
            results["runs"][key] = {
                "summary": {
                    "gold_items": len(rows), "matched": len(matched), "extracted": extracted_total,
                    "recall": round(len(matched) / len(rows), 4),
                    "precision": round(len(matched) / extracted_total, 4) if extracted_total else None,
                    "owner_accuracy": rate(matched, "owner_correct"),
                    "deadline_accuracy": rate(matched, "deadline_correct"),
                    "status_accuracy": rate(matched, "status_correct"),
                    "invented_owners": sum(1 for r in matched if r.get("owner_invented")),
                    "invented_deadlines": sum(1 for r in matched if r.get("deadline_invented")),
                    "suggestions_promoted_to_agreed": sum(1 for r in matched if r.get("suggestion_promoted")),
                    "disagreement_preserved": rate([r for r in matched if r.get("disagreement_kept") is not None], "disagreement_kept"),
                    "cross_meeting_status_correct": round(sum(c["status_correct"] for c in cross) / len(cross), 4),
                    "extraction_seconds_mean": round(statistics.mean(latencies), 2),
                },
                "items": rows, "unmatched_extractions": extras, "cross_meeting": cross,
            }
            print(key, json.dumps(results["runs"][key]["summary"]), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "action_items_report.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))
    return results


def _long_date(iso: str) -> str:
    from datetime import datetime
    d = datetime.strptime(iso, "%Y-%m-%d")
    return f"{d:%B} {d.day}, {d.year}"


def rescore_summaries() -> dict:
    """Re-score stored summaries with the current scorer (no regeneration)."""
    from core.summary.templates import MeetingContext
    path = OUT / "summary_factuality_report.json"
    results = json.loads(path.read_text())
    ann = json.loads((DATA / "meeting_annotations.json").read_text())
    gloss = set(json.loads((DATA / "recordings" / "meetings.json").read_text())["glossary"])
    asr_config = results["asr_config"]
    for key, run in results["runs"].items():
        source = key.split("/")[0]
        for row in run["recordings"]:
            rid = row["recording_id"]
            ref = load_ref(rid)
            version = reference_version(ref) if source == "reference" else asr_version(rid, asr_config)
            transcript = version.render_timestamped()
            context = MeetingContext(date=ref["date"]).render_context_block() + " " + _long_date(ref["date"])
            ref_text = " ".join(u["speaker"] + " " + u["text"] for u in ref["utterances"])
            facts = score_against_facts(row["summary"], ann["summary_facts"][rid])
            row.update({"facts": facts["facts"], "preservation_rate": facts["preservation_rate"],
                        "omission_rate": facts["omission_rate"], "contradiction_rate": facts["contradiction_rate"],
                        "unsupported_vs_input": introduced_unsupported(row["summary"], transcript, gloss, context),
                        "unsupported_vs_reference": introduced_unsupported(row["summary"], ref_text, gloss, context)})
        rows = run["recordings"]
        total = sum(len(r["facts"]) for r in rows)
        by_type: dict[str, dict[str, int]] = {}
        for r in rows:
            for f in r["facts"]:
                b = by_type.setdefault(f["type"], {"preserved": 0, "partial": 0, "omitted": 0, "contradicted": 0})
                b[f["outcome"]] += 1
        for outcome in ("preserved", "partial", "omitted", "contradicted"):
            run["summary"][outcome] = round(sum(f["outcome"] == outcome for r in rows for f in r["facts"]) / total, 4)
        run["summary"]["unsupported_tokens_vs_input"] = sum(r["unsupported_vs_input"]["count"] for r in rows)
        run["summary"]["unsupported_tokens_vs_reference"] = sum(r["unsupported_vs_reference"]["count"] for r in rows)
        run["summary"]["by_type"] = by_type
        print(key, json.dumps({k: v for k, v in run["summary"].items() if k != "by_type"}))
    results["rescored_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    path.write_text(json.dumps(results, indent=1, ensure_ascii=False))
    return results


def eval_summaries(model: str) -> dict:
    from core.summary.summarizer import MeetingSummarizer
    from core.summary.templates import MeetingContext, get_template
    ann = json.loads((DATA / "meeting_annotations.json").read_text())
    asr_config, _ = best_asr_config()
    llm = llm_client(model)
    gloss = set(json.loads((DATA / "recordings" / "meetings.json").read_text())["glossary"])
    results = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "asr_config": asr_config, "model": model, "runs": {}}
    for source in ("reference", "asr"):
        for mode in ("baseline_prompt", "factual_rules"):
            key = f"{source}/{mode}"
            rows = []
            for rid in EVAL:
                ref = load_ref(rid)
                version = reference_version(ref) if source == "reference" else asr_version(rid, asr_config)
                transcript = version.render_timestamped()
                started = time.perf_counter()
                summary = MeetingSummarizer(llm, factual_rules=(mode == "factual_rules")).summarize(
                    transcript, get_template("general"), MeetingContext(date=ref["date"]))
                elapsed = time.perf_counter() - started
                facts = score_against_facts(summary, ann["summary_facts"][rid])
                ref_text = " ".join(u["speaker"] + " " + u["text"] for u in ref["utterances"])
                context = MeetingContext(date=ref["date"]).render_context_block() + " " + _long_date(ref["date"])
                rows.append({
                    "recording_id": rid, "summary": summary, "seconds": round(elapsed, 2),
                    "facts": facts["facts"], "preservation_rate": facts["preservation_rate"],
                    "omission_rate": facts["omission_rate"], "contradiction_rate": facts["contradiction_rate"],
                    "unsupported_vs_input": introduced_unsupported(summary, transcript, gloss, context),
                    "unsupported_vs_reference": introduced_unsupported(summary, ref_text, gloss, context),
                    "words": len(summary.split()),
                })
            by_type: dict[str, dict[str, int]] = {}
            for r in rows:
                for f in r["facts"]:
                    b = by_type.setdefault(f["type"], {"preserved": 0, "partial": 0, "omitted": 0, "contradicted": 0})
                    b[f["outcome"]] += 1
            total = sum(len(r["facts"]) for r in rows)
            results["runs"][key] = {
                "summary": {
                    "facts": total,
                    "preserved": round(sum(f["outcome"] == "preserved" for r in rows for f in r["facts"]) / total, 4),
                    "partial": round(sum(f["outcome"] == "partial" for r in rows for f in r["facts"]) / total, 4),
                    "omitted": round(sum(f["outcome"] == "omitted" for r in rows for f in r["facts"]) / total, 4),
                    "contradicted": round(sum(f["outcome"] == "contradicted" for r in rows for f in r["facts"]) / total, 4),
                    "unsupported_tokens_vs_input": sum(r["unsupported_vs_input"]["count"] for r in rows),
                    "unsupported_tokens_vs_reference": sum(r["unsupported_vs_reference"]["count"] for r in rows),
                    "mean_words": round(statistics.mean(r["words"] for r in rows), 1),
                    "mean_seconds": round(statistics.mean(r["seconds"] for r in rows), 2),
                    "by_type": by_type,
                },
                "recordings": rows,
            }
            print(key, json.dumps(results["runs"][key]["summary"]), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary_factuality_report.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["actions", "summaries", "rescore-summaries"])
    parser.add_argument("--model", default="qwen2.5-coder:7b")
    parser.add_argument("--skip-llm", action="store_true")
    args = parser.parse_args()
    if args.task == "actions":
        eval_actions(args.model, args.skip_llm)
    elif args.task == "rescore-summaries":
        rescore_summaries()
    else:
        eval_summaries(args.model)
