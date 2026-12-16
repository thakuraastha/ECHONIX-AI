"""Transcription + correction audit: raw STT vs dictionary vs LLM (unguarded / guarded).

Protocol (see docs/research/TRANSCRIPTION_EVALUATION.md):
1. Run speech-to-text (faster-whisper, local) and local diarization on every recording.
2. Tune the diarization threshold and learn dictionary entries on the *dev* split only.
3. Produce four transcript versions per recording, each stored as an immutable
   TranscriptVersion with its edit history:
     raw         – STT output
     dictionary  – raw + dev-learned dictionary (word-boundary safe)
     llm         – dictionary + LLM correction with no guard (what the old pipeline did, but per segment)
     llm_guarded – dictionary + LLM correction where meaning-changing edits are rejected
4. Score every version against the same reference with identical normalisation.

Writes evaluation/reports/transcription/*. Nothing is written unless it was measured.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.correction.dictionary import CorrectionDictionary  # noqa: E402
from core.correction.segment_corrector import SegmentCorrector  # noqa: E402
from core.stt.diarization import diarize_segments, load_audio  # noqa: E402
from core.transcript.schema import TranscriptVersion, segments_from_stt  # noqa: E402
from evaluation import asr_metrics as M  # noqa: E402

DATA = ROOT / "evaluation" / "datasets"
OUT = ROOT / "evaluation" / "reports" / "transcription"
CONFIGS = ("raw", "dictionary", "llm", "llm_guarded")
COMMON = set("the a an and or to of in on for with is are was were be it this that we i you he she they not no".split())


def load_refs(ids=None) -> list[dict]:
    spec = json.loads((DATA / "recordings" / "meetings.json").read_text())
    refs = []
    for rec in spec["recordings"]:
        if ids and rec["id"] not in ids:
            continue
        refs.append(json.loads((DATA / "references" / f"{rec['id']}.json").read_text()))
    return refs


def glossary() -> list[str]:
    return json.loads((DATA / "recordings" / "meetings.json").read_text())["glossary"]


def run_stt(refs: list[dict], model: str, device: str) -> dict:
    from core.stt.faster_whisper_client import FasterWhisperSTT
    stt = FasterWhisperSTT(model, device, "int8")
    stt._load_model()
    results = {}
    for ref in refs:
        started = time.perf_counter()
        result = stt.transcribe(str(ROOT / ref["audio_path"]), language="en")
        elapsed = time.perf_counter() - started
        results[ref["recording_id"]] = {"result": result, "seconds": elapsed,
                                        "rtf": elapsed / max(1e-9, ref["duration_seconds"])}
    return results


def diarize(ref: dict, segments, threshold: float) -> list[str]:
    audio = load_audio(str(ROOT / ref["audio_path"]))
    return diarize_segments(audio, [(s.start, s.end) for s in segments], threshold=threshold).labels


def tune_threshold(dev_refs, stt_results) -> tuple[float, list]:
    grid = [0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.6]
    scores = []
    for t in grid:
        errs = []
        for ref in dev_refs:
            segs = stt_results[ref["recording_id"]]["result"].segments
            labels = diarize(ref, segs, t)
            hyp = [{"start": s.start, "end": s.end, "speaker": lab} for s, lab in zip(segs, labels)]
            errs.append(M.speaker_attribution(ref["utterances"], hyp)["attribution_error_rate"])
        scores.append({"threshold": t, "dev_attribution_error": round(statistics.mean(errs), 4)})
    best = min(scores, key=lambda s: (s["dev_attribution_error"], abs(s["threshold"] - 0.35)))
    return best["threshold"], scores


def learn_dictionary(dev_refs, versions: dict, gloss: list[str]) -> tuple[CorrectionDictionary, list[dict]]:
    """Learn wrong→canonical entries for glossary terms from dev-set alignments only."""
    gloss_tokens = M.glossary_tokens(gloss)
    canonical = {}
    for term in gloss:
        canonical[" ".join(M.normalize_tokens(term))] = term
        for tok in M.normalize_tokens(term):
            canonical.setdefault(tok, next((w for w in re.findall(r"[A-Za-z0-9]+", term) if w.lower() == tok), tok))
    dev_vocab = set()
    for ref in dev_refs:
        dev_vocab.update(M.normalize_tokens(" ".join(u["text"] for u in ref["utterances"])))
    dictionary, learned = CorrectionDictionary(), []
    for ref in dev_refs:
        version = versions[ref["recording_id"]]
        raw_text = " ".join(s.text for s in version.segments)
        ops = M.align(M.normalize_tokens(" ".join(u["text"] for u in ref["utterances"])), M.normalize_tokens(raw_text))
        block: list = []
        for op in ops + [M.Op("eq", None, None, None, None)]:
            if op.kind != "eq":
                block.append(op)
                continue
            if block:
                ref_toks = [o.ref for o in block if o.ref]
                hyp_toks = [o.hyp for o in block if o.hyp]
                if hyp_toks and any(t in gloss_tokens for t in ref_toks):
                    target_key = " ".join(ref_toks)
                    target = canonical.get(target_key) or " ".join(canonical.get(t, t) for t in ref_toks)
                    wrong_norm = " ".join(hyp_toks)
                    safe = (len(hyp_toks) > 1 or (len(hyp_toks[0]) >= 4 and hyp_toks[0] not in dev_vocab)) \
                        and not set(hyp_toks) <= COMMON
                    if safe:
                        pattern = r"[\s\-]*".join(re.escape(t) for t in hyp_toks)
                        for match in re.finditer(rf"(?<![\w]){pattern}(?![\w])", raw_text, flags=re.I):
                            surface = match.group(0)
                            for variant in {surface, surface.lower(), surface.title()}:
                                if variant not in dictionary:
                                    dictionary.add(variant, target)
                                    learned.append({"wrong": variant, "correct": target, "from": ref["recording_id"],
                                                    "normalised": wrong_norm})
                block = []
    return dictionary, learned


def score(ref: dict, version: TranscriptVersion, names: set[str]) -> dict:
    ref_text = " ".join(u["text"] for u in ref["utterances"])
    hyp_text = " ".join(s.text for s in version.segments)
    w = M.wer(M.normalize_tokens(ref_text), M.normalize_tokens(hyp_text))
    crit = M.critical_errors(w["ops"], names)
    segs = [{"start": s.start, "end": s.end, "speaker": s.speaker} for s in version.segments]
    return {
        "wer": round(w["wer"], 4), "ref_words": w["ref_words"], "sub": w["sub"], "del": w["del"], "ins": w["ins"],
        "cer": round(M.cer(ref_text, hyp_text), 4),
        "critical": crit["classes"], "meaning_changing": crit["meaning_changing"],
        "speaker": M.speaker_attribution(ref["utterances"], segs),
        "timestamps": M.timestamp_offsets(ref["utterances"], segs),
        "_ops": w["ops"],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stt-model", default="tiny")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--llm-model", default="qwen2.5-coder:7b")
    parser.add_argument("--llm-base", default="http://localhost:11434")
    parser.add_argument("--skip-llm", action="store_true")
    args = parser.parse_args()

    refs = load_refs()
    refs = [r for r in refs if r["split"] in ("dev", "eval")]
    dev = [r for r in refs if r["split"] == "dev"]
    gloss = glossary()
    names = M.glossary_tokens(gloss)
    OUT.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    stt_results = run_stt(refs, args.stt_model, args.device)
    threshold, tuning = tune_threshold(dev, stt_results)

    raw_versions = {}
    for ref in refs:
        result = stt_results[ref["recording_id"]]["result"]
        segments = segments_from_stt(result.segments, ref["recording_id"])
        for seg, label in zip(segments, diarize(ref, result.segments, threshold)):
            seg.speaker, seg.speaker_source = label, "diarization" if label != "UNKNOWN" else "none"
        raw_versions[ref["recording_id"]] = TranscriptVersion(
            ref["recording_id"], 1, "raw", segments, duration_seconds=result.duration_seconds,
            producer={"stt": f"faster-whisper-{args.stt_model}", "device": args.device,
                      "diarization": f"local-spectral threshold={threshold}"})

    dictionary, learned = learn_dictionary(dev, raw_versions, gloss)
    llm = None
    if not args.skip_llm:
        from core.llm.litellm_client import LiteLLMClient
        llm = LiteLLMClient(model=args.llm_model, api_base=args.llm_base, temperature=0.0, max_tokens=2048)

    per_rec, timings = {}, {}
    for ref in refs:
        rid = ref["recording_id"]
        versions = {"raw": raw_versions[rid]}
        started = time.perf_counter()
        versions["dictionary"] = SegmentCorrector(dictionary).apply_dictionary(versions["raw"])
        timings.setdefault(rid, {})["dictionary_s"] = round(time.perf_counter() - started, 4)
        if llm:
            for name, guard in (("llm", False), ("llm_guarded", True)):
                started = time.perf_counter()
                versions[name] = SegmentCorrector(dictionary, llm, guard=guard).apply_llm(versions["dictionary"])
                timings[rid][f"{name}_s"] = round(time.perf_counter() - started, 2)
        timings[rid]["stt_s"] = round(stt_results[rid]["seconds"], 2)
        timings[rid]["stt_rtf"] = round(stt_results[rid]["rtf"], 4)
        rec_dir = OUT / "versions" / rid
        rec_dir.mkdir(parents=True, exist_ok=True)
        scores = {}
        for name, version in versions.items():
            (rec_dir / f"{name}.json").write_text(version.to_json())
            scores[name] = score(ref, version, names)
        raw_ops = scores["raw"]["_ops"]
        for name in versions:
            if name != "raw":
                scores[name]["delta_vs_raw"] = M.correction_delta(raw_ops, scores[name]["_ops"], names)
            if name in ("llm", "llm_guarded"):
                accepted = [e for e in versions[name].edits if e.accepted]
                rejected = [e for e in versions[name].edits if not e.accepted]
                scores[name]["llm_edits"] = {
                    "accepted": len(accepted), "rejected": len(rejected),
                    "rejected_examples": [{"segment": e.segment_id, "before": e.before, "after": e.after,
                                           "reason": e.rejection_reason} for e in rejected][:10],
                    "failed_batches": versions[name].producer.get("failed_batches", []),
                }
        for s in scores.values():
            s.pop("_ops", None)
        per_rec[rid] = {"split": ref["split"], "duration_seconds": ref["duration_seconds"],
                        "noise": ref.get("noise"), "scores": scores}

    aggregate = {}
    for split in ("dev", "eval"):
        rows = {rid: r for rid, r in per_rec.items() if r["split"] == split}
        aggregate[split] = {}
        for name in CONFIGS:
            present = [r["scores"][name] for r in rows.values() if name in r["scores"]]
            if not present:
                continue
            ref_words = sum(p["ref_words"] for p in present)
            errors = sum(p["sub"] + p["del"] + p["ins"] for p in present)
            agg = {"recordings": len(present), "ref_words": ref_words, "wer": round(errors / ref_words, 4),
                   "cer_mean": round(statistics.mean(p["cer"] for p in present), 4)}
            for cls in ("number", "date", "name", "negation"):
                tot = sum(p["critical"][cls]["total"] for p in present)
                err = sum(p["critical"][cls]["errors"] for p in present)
                agg[f"{cls}_error_rate"] = round(err / tot, 4) if tot else None
                agg[f"{cls}_tokens"] = tot
            crit_tot = sum(sum(p["critical"][c]["total"] for c in p["critical"]) for p in present)
            crit_err = sum(sum(p["critical"][c]["errors"] for c in p["critical"]) for p in present)
            agg["critical_fact_error_rate"] = round(crit_err / crit_tot, 4) if crit_tot else None
            agg["meaning_changing_substitutions"] = sum(len(p["meaning_changing"]) for p in present)
            agg["speaker_attribution_error"] = round(statistics.mean(p["speaker"]["attribution_error_rate"] for p in present), 4)
            if name != "raw":
                for key in ("corrected", "introduced", "corrected_critical", "introduced_critical",
                            "introduced_insertions", "changed_but_still_wrong"):
                    agg[key] = sum(p["delta_vs_raw"][key] for p in present)
            if name in ("llm", "llm_guarded"):
                agg["llm_edits_accepted"] = sum(p["llm_edits"]["accepted"] for p in present)
                agg["llm_edits_rejected"] = sum(p["llm_edits"]["rejected"] for p in present)
            aggregate[split][name] = agg

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "stt": {"engine": "faster-whisper", "model": args.stt_model, "device": args.device, "compute_type": "int8"},
        "llm": None if args.skip_llm else {"model": args.llm_model, "base": "local ollama", "temperature": 0.0},
        "diarization": {"selected_threshold": threshold, "dev_tuning": tuning},
        "dictionary": {"entries": len(dictionary), "learned_from": [r["recording_id"] for r in dev], "entries_list": learned},
        "aggregate": aggregate, "per_recording": per_rec, "timings": timings,
        "wall_clock_s": round(time.perf_counter() - t0, 1),
    }
    (OUT / "transcription_report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    print(json.dumps({"aggregate": aggregate, "dictionary_entries": len(dictionary),
                      "diarization_threshold": threshold, "wall_clock_s": report["wall_clock_s"]}, indent=1))


if __name__ == "__main__":
    main()
