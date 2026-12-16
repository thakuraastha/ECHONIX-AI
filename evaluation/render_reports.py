"""Render measured results from evaluation/reports/*.json into the research docs.

Each doc contains blocks like::

    <!-- BEGIN:transcription_table -->
    ...generated...
    <!-- END:transcription_table -->

Only the text between markers is replaced, so the narrative stays hand-written
while every number is copied mechanically from a measured report.  A missing
report renders as "not run" instead of a number.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "evaluation" / "reports"
DOCS = ROOT / "docs" / "research"


def load(rel: str):
    path = REPORTS / rel
    return json.loads(path.read_text()) if path.exists() else None


def pct(v) -> str:
    return "—" if v is None else f"{v * 100:.1f}%"


def table(headers: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" if i == 0 else "---:" for i in range(len(headers))) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def transcription_blocks(t) -> dict[str, str]:
    if not t:
        return {k: "_Not run._" for k in ("transcription_setup", "transcription_table", "transcription_per_recording",
                                          "correction_table", "correction_examples", "dictionary_entries", "asr_performance")}
    blocks = {}
    blocks["transcription_setup"] = (
        f"Generated {t['generated_at']} · STT `{t['stt']['engine']}` model `{t['stt']['model']}` "
        f"({t['stt']['device']}, {t['stt']['compute_type']}) · LLM "
        f"`{t['llm']['model'] if t['llm'] else 'not run'}` (temperature {t['llm']['temperature'] if t['llm'] else '—'}) · "
        f"diarization threshold {t['diarization']['selected_threshold']} (tuned on dev) · "
        f"dictionary: {t['dictionary']['entries']} entries learned from {', '.join(t['dictionary']['learned_from'])}.")
    for split in ("eval", "dev"):
        agg = t["aggregate"][split]
        rows = [[name, a["ref_words"], pct(a["wer"]), pct(a["cer_mean"]), pct(a["number_error_rate"]),
                 pct(a["date_error_rate"]), pct(a["name_error_rate"]), pct(a["negation_error_rate"]),
                 pct(a["critical_fact_error_rate"]), a["meaning_changing_substitutions"], pct(a["speaker_attribution_error"])]
                for name, a in agg.items()]
        blocks[f"transcription_table{'' if split == 'eval' else '_dev'}"] = table(
            ["Config", "Ref words", "WER", "CER", "Numbers err", "Dates err", "Names err", "Negations err",
             "Critical-fact err", "Meaning-changing subs", "Speaker attribution err"], rows)
    rows = []
    for rid, rec in t["per_recording"].items():
        s = rec["scores"]
        noise = f"{rec['noise']['type']} {rec['noise']['snr_db']} dB" if rec.get("noise") else "clean"
        rows.append([rid, rec["split"], noise, f"{rec['duration_seconds']:.0f}s",
                     *[pct(s[c]["wer"]) if c in s else "—" for c in ("raw", "dictionary", "llm", "llm_guarded")],
                     pct(s["raw"]["speaker"]["attribution_error_rate"]),
                     f"{s['raw']['speaker']['hyp_speakers']}/{s['raw']['speaker']['ref_speakers']}",
                     s["raw"]["timestamps"].get("median_abs_start_offset_s")])
    blocks["transcription_per_recording"] = table(
        ["Recording", "Split", "Noise", "Length", "WER raw", "WER dict", "WER llm", "WER llm_guarded",
         "Speaker err", "Speakers found/true", "Median start offset (s)"], rows)
    agg = t["aggregate"]["eval"]
    rows = [[name, a.get("corrected", "—"), a.get("introduced", "—"), a.get("corrected_critical", "—"),
             a.get("introduced_critical", "—"), a.get("introduced_insertions", "—"), a.get("changed_but_still_wrong", "—"),
             a.get("llm_edits_accepted", "—"), a.get("llm_edits_rejected", "—")] for name, a in agg.items() if name != "raw"]
    blocks["correction_table"] = table(
        ["Config (eval)", "Raw errors fixed", "New errors introduced", "Critical fixed", "Critical introduced",
         "Inserted words", "Changed but still wrong", "LLM edits accepted", "LLM edits rejected"], rows)
    lines = []
    for rid, rec in t["per_recording"].items():
        if rec["split"] != "eval":
            continue
        for name in ("llm", "llm_guarded"):
            s = rec["scores"].get(name)
            if not s:
                continue
            intro = s["delta_vs_raw"]["examples_introduced"][:5]
            fixed = s["delta_vs_raw"]["examples_corrected"][:5]
            if intro or fixed:
                lines.append(f"- **{rid} / {name}** fixed: {', '.join(f'`{x}`' for x in fixed) or 'none'}; "
                             f"introduced: {', '.join(f'`{x}`' for x in intro) or 'none'}")
            for r in s["llm_edits"]["rejected_examples"][:3]:
                lines.append(f"  - rejected `{r['segment']}`: “{r['before'][:90]}” → “{r['after'][:90]}” "
                             f"(`{r['reason'][:70]}`)")
    blocks["correction_examples"] = "\n".join(lines) or "_No edits._"
    blocks["dictionary_entries"] = table(["Wrong (as heard)", "Canonical", "Learned from"],
                                         [[f"`{e['wrong']}`", e["correct"], e["from"]] for e in t["dictionary"]["entries_list"]])
    rows = [[rid, v.get("stt_s"), v.get("stt_rtf"), v.get("dictionary_s"), v.get("llm_s", "—"), v.get("llm_guarded_s", "—")]
            for rid, v in t["timings"].items()]
    blocks["asr_performance"] = table(["Recording", "STT s", "STT real-time factor", "Dictionary s", "LLM s", "LLM guarded s"], rows)
    return blocks


def qa_blocks(qa, v1) -> dict[str, str]:
    if not qa:
        return {"qa_setup": "_Not run._", "qa_table": "_Not run._", "qa_categories": "_Not run._",
                "qa_validator": "_Not run._", "qa_per_question": "_Not run._", "qa_v1_vs_v2": "_Not run._",
                "qa_performance": "_Not run._"}
    b = {"qa_setup": f"Generated {qa['generated_at']} · answer model `{qa['model']}` · top-k {qa['top_k']} · "
                     f"embedding `{qa['embedding_model']}` · ASR transcript version `{qa['asr_config']}`."}
    keys = [("retrieval_recall_at_k", "Evidence recall@k"), ("retrieval_hit_at_k", "Evidence hit@k"),
            ("answer_correct", "Correct"), ("answer_partial", "Partial"), ("answer_incorrect", "Incorrect"),
            ("false_abstention", "False abstention"), ("draft_answer_correct", "Draft correct (before checker)"),
            ("unanswerable_abstention", "Abstained on unanswerable"), ("hallucinated_on_unanswerable", "Answered unanswerable"),
            ("evidence_accuracy", "Evidence accuracy"), ("unsupported_claim_rate", "Draft claims rejected"),
            ("speaker_named_when_required", "Required speaker named")]
    rows = [[label] + [pct(qa["sources"][s]["summary"][k]) for s in qa["sources"]] for k, label in keys]

    def split(src):
        qs = [q for q in qa["sources"][src]["questions"] if q["answerable"] and q["outcome"] == "false_abstention"]
        lost = sum(q["draft_outcome"] == "correct" for q in qs)
        blocked = sum(q["draft_outcome"] == "incorrect" for q in qs)
        return f"{lost} lost / {blocked} blocked / {len(qs) - lost - blocked} partial"
    rows.append(["Abstentions on answerable: correct draft lost / wrong draft blocked / partial draft"]
                + [split(src) for src in qa["sources"]])
    rows.append(["Questions (answerable / unanswerable)"] + [
        f"{qa['sources'][s]['summary']['answerable']} / {qa['sources'][s]['summary']['unanswerable']}" for s in qa["sources"]])
    b["qa_table"] = table(["Metric"] + list(qa["sources"]), rows)
    cats = sorted({c for s in qa["sources"].values() for c in s["summary"]["by_category"]})
    b["qa_categories"] = table(["Category"] + list(qa["sources"]), [
        [c] + [f"{s['summary']['by_category'].get(c, {}).get('correct', 0)}/{s['summary']['by_category'].get(c, {}).get('n', 0)}"
               for s in qa["sources"].values()] for c in cats])
    rows = []
    for name, s in qa["sources"].items():
        v = s["summary"]["validator_comparison"]
        rows.append([name, v["wrong_drafts"], pct(v["old_validator_flags_wrong"]), pct(v["new_checker_flags_wrong"]),
                     v["correct_drafts"], pct(v["old_validator_flags_correct"]), pct(v["new_checker_flags_correct"])])
    b["qa_validator"] = table(["Transcript", "Wrong drafts", "Old validator flags wrong", "Claim checker flags wrong",
                               "Correct drafts", "Old validator flags correct (false alarm)",
                               "Claim checker flags correct (false alarm)"], rows)
    rows = []
    for name, s in qa["sources"].items():
        for q in s["questions"]:
            ev = "; ".join(f"{g['recording_id']}/{g['utterance']} {g['start']:.1f}–{g['end']:.1f}s" for g in q["gold_evidence"]) or "—"
            rows.append([q["id"], name, q["category"], "yes" if q["answerable"] else "no", ev,
                         pct(q["retrieval"]["recall"]) if q["retrieval"]["recall"] is not None else "—",
                         q["outcome"], q["grounding_status"], q["latency_ms"],
                         q["answer"][:110].replace("|", "/").replace("\n", " ")])
    b["qa_per_question"] = table(["Q", "Transcript", "Category", "Answerable", "Gold evidence (time)", "Recall",
                                  "Outcome", "Grounding", "ms", "Answer (truncated)"], rows)
    if v1:
        rows = []
        for k, label in keys[:10]:
            rows.append([label] + [f"{pct(v1['sources'][s]['summary'][k])} → {pct(qa['sources'][s]['summary'][k])}"
                                   for s in qa["sources"] if s in v1["sources"]])
        b["qa_v1_vs_v2"] = table(["Metric (checker v1 → v2)"] + [s for s in qa["sources"] if s in v1["sources"]], rows)
    else:
        b["qa_v1_vs_v2"] = "_No v1 run stored._"
    b["qa_performance"] = table(["Transcript", "Index build s", "Mean latency ms", "Median ms", "p95 ms", "Retrieval mean ms"], [
        [n, s["index_seconds"], s["summary"]["latency_ms"]["mean"], s["summary"]["latency_ms"]["median"],
         s["summary"]["latency_ms"]["p95"], s["summary"]["latency_ms"]["retrieval_mean"]] for n, s in qa["sources"].items()])
    return b


def action_blocks(a, v1=None) -> dict[str, str]:
    if not a:
        return {"actions_table": "_Not run._", "actions_items": "_Not run._", "actions_cross": "_Not run._",
                "actions_v1_vs_v2": "_Not run._"}
    rows = []
    for name, r in a["runs"].items():
        m = r["summary"]
        rows.append([name, f"{m['matched']}/{m['gold_items']}", m["extracted"], pct(m["recall"]), pct(m["precision"]),
                     pct(m["owner_accuracy"]), pct(m["deadline_accuracy"]), pct(m["status_accuracy"]),
                     m["invented_owners"], m["invented_deadlines"], m["suggestions_promoted_to_agreed"],
                     pct(m["disagreement_preserved"]), pct(m["cross_meeting_status_correct"]), m["extraction_seconds_mean"]])
    b = {"actions_table": f"Generated {a['generated_at']} · LLM `{a['model']}` · ASR version `{a['asr_config']}`\n\n" + table(
        ["Run", "Gold matched", "Extracted", "Recall", "Precision", "Owner acc.", "Deadline acc.", "Status acc.",
         "Invented owners", "Invented deadlines", "Suggestions → agreed", "Disagreement kept", "Cross-meeting status",
         "s / meeting"], rows)}
    rows = []
    for name, r in a["runs"].items():
        for it in r["items"]:
            rows.append([name, it["recording_id"], it["gold"], "✓" if it["matched"] else "✗ missed",
                         (it.get("owner") or "—") if it["matched"] else "", (it.get("deadline") or "—") if it["matched"] else "",
                         it.get("status", "") if it["matched"] else "",
                         "" if not it["matched"] else ("ok" if it["owner_correct"] else "wrong") + "/" +
                         ("ok" if it["deadline_correct"] else "wrong") + "/" + ("ok" if it["status_correct"] else "wrong")])
    b["actions_items"] = table(["Run", "Recording", "Gold", "Matched", "Owner", "Deadline", "Status", "owner/deadline/status"], rows)
    rows = [[name, c["id"], c["found"], c["final_status"], c["status_correct"], c["history_entries"]]
            for name, r in a["runs"].items() for c in r["cross_meeting"]]
    b["actions_cross"] = table(["Run", "Case", "Found", "Final status", "Correct", "History entries"], rows)
    if v1:
        keys = [("recall", "Recall"), ("precision", "Precision"), ("owner_accuracy", "Owner acc."),
                ("status_accuracy", "Status acc."), ("invented_owners", "Invented owners"),
                ("suggestions_promoted_to_agreed", "Suggestions → agreed"), ("cross_meeting_status_correct", "Cross-meeting status")]
        rows = []
        for name in a["runs"]:
            if name not in v1["runs"]:
                continue
            old, new = v1["runs"][name]["summary"], a["runs"][name]["summary"]
            fmt = (lambda v: pct(v) if isinstance(v, float) else v)
            rows.append([name] + [f"{fmt(old[k])} → {fmt(new[k])}" for k, _ in keys])
        b["actions_v1_vs_v2"] = table(["Run (v1 → v2)"] + [label for _, label in keys], rows)
    else:
        b["actions_v1_vs_v2"] = "_No v1 run stored._"
    return b


def summary_blocks(s) -> dict[str, str]:
    if not s:
        return {"summary_table": "_Not run._", "summary_types": "_Not run._", "summary_examples": "_Not run._"}
    rows = []
    for name, r in s["runs"].items():
        m = r["summary"]
        rows.append([name, m["facts"], pct(m["preserved"]), pct(m["partial"]), pct(m["omitted"]), pct(m["contradicted"]),
                     m["unsupported_tokens_vs_input"], m["unsupported_tokens_vs_reference"], m["mean_words"], m["mean_seconds"]])
    b = {"summary_table": f"Generated {s['generated_at']} · LLM `{s['model']}` · ASR version `{s['asr_config']}`\n\n" + table(
        ["Run", "Facts", "Preserved", "Partial", "Omitted", "Contradicted", "Unsupported tokens (vs input)",
         "Unsupported tokens (vs reference)", "Words", "s / summary"], rows)}
    types = sorted({t for r in s["runs"].values() for t in r["summary"]["by_type"]})
    b["summary_types"] = table(["Fact type"] + list(s["runs"]), [
        [t] + [f"{r['summary']['by_type'].get(t, {}).get('preserved', 0)}/"
               f"{sum(r['summary']['by_type'].get(t, {}).values())}" for r in s["runs"].values()] for t in types])
    lines = []
    for name, r in s["runs"].items():
        for rec in r["recordings"]:
            bad = [f"{f['fact_id']} {f['type']} {f['outcome']}" for f in rec["facts"] if f["outcome"] != "preserved"]
            extra = rec["unsupported_vs_reference"]
            if bad or extra["count"]:
                lines.append(f"- **{name} / {rec['recording_id']}** — not preserved: {', '.join(bad) or 'none'}; "
                             f"unsupported vs reference: numbers {extra['numbers']}, dates {extra['dates']}, names {extra['names']}")
    b["summary_examples"] = "\n".join(lines) or "_None._"
    return b


def reliability_blocks(r) -> dict[str, str]:
    if not r:
        return {"reliability_table": "_Not run._"}
    rows = [[k.replace("_", " "), "pass" if v else "**FAIL**"] for k, v in r["checks"].items()]
    steps = r["steps"]
    detail = (f"Audio length {r['audio_seconds']} s ({r['stt_segments']} STT segments). Worker SIGKILLed "
              f"{steps[0]['killed_after_s']} s after start (during STT); job left `{steps[0]['job_status']}`. "
              f"Restart completed in {steps[1]['seconds']} s with {steps[1]['recoveries']} recovery, STT attempts "
              f"{steps[1]['stt_attempts']}. Duplicate submission returned the existing job in {steps[2]['seconds']} s "
              f"({steps[2]['submissions']} submissions → {steps[2]['jobs_in_db']} job). Scratch files left: {r['scratch_files_left']}.")
    return {"reliability_table": detail + "\n\n" + table(["Check", "Result"], rows)}


def render() -> list[str]:
    blocks: dict[str, str] = {}
    blocks.update(transcription_blocks(load("transcription/transcription_report.json")))
    blocks.update(qa_blocks(load("rag/qa_results.json"), load("rag/qa_results_checker_v1.json")))
    blocks.update(action_blocks(load("intelligence/action_items_report.json"),
                                load("intelligence/action_items_report_v1.json")))
    blocks.update(summary_blocks(load("intelligence/summary_factuality_report.json")))
    blocks.update(reliability_blocks(load("reliability/reliability_report.json")))
    changed = []
    for doc in sorted(DOCS.glob("*.md")):
        text = doc.read_text()
        new = text
        for name, body in blocks.items():
            new = re.sub(rf"(<!-- BEGIN:{name} -->).*?(<!-- END:{name} -->)",
                         lambda m, b=body: m.group(1) + "\n" + b + "\n" + m.group(2), new, flags=re.S)
        if new != text:
            doc.write_text(new)
            changed.append(doc.name)
    return changed


if __name__ == "__main__":
    print("updated:", ", ".join(render()) or "nothing")
