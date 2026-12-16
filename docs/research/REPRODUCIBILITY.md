# Reproducing every result

All numbers in the research docs come from JSON files in `evaluation/reports/`. They are copied into the docs by `evaluation/render_reports.py`; nothing is typed by hand.

## Environment used

- Apple M5, 16 GB RAM, macOS (Darwin 27); Python 3.12; CPU inference only.
- STT: `faster-whisper` model **tiny** (`int8`, CPU). Larger models were not downloaded for this study.
- LLM: `qwen2.5-coder:7b` (Q4_K_M) via local Ollama, temperature 0. This was the general-purpose model available locally; the router defaults in `.env.example` (`qwen2.5:1.5b`, `llama3.2:3b`, `phi3:mini`) were not installed.
- Embeddings: `all-MiniLM-L6-v2`. Vector store: Chroma 1.5.9.

## Commands

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
```

```bash
.venv/bin/python -m pytest -q
```

```bash
.venv/bin/python evaluation/datasets/build_audio.py --long
```

```bash
.venv/bin/python evaluation/transcription_eval.py --stt-model tiny --llm-model qwen2.5-coder:7b
```

```bash
.venv/bin/python evaluation/qa_benchmark.py --model qwen2.5-coder:7b
```

```bash
.venv/bin/python evaluation/intelligence_eval.py actions && .venv/bin/python evaluation/intelligence_eval.py summaries
```

```bash
.venv/bin/python evaluation/reliability_bench.py
```

```bash
.venv/bin/python evaluation/render_reports.py
```

Order matters: the QA, action and summary evaluations read the transcript versions and the best ASR configuration written by `transcription_eval.py`.

Process a single recording end to end without Docker:

```bash
.venv/bin/echonix-ai process path/to/meeting.wav --title "Weekly sync" --date 2026-12-01 --term "North Wind=Northwind"
```

## Determinism and variance

- Audio synthesis is deterministic for a given macOS voice set (seeded noise). Voices can change across macOS versions, so each reference file records the audio SHA-256. Compare hashes before comparing results.
- faster-whisper with beam search on CPU was deterministic across our repeated runs. The diarization threshold grid and dictionary learning are deterministic.
- LLM calls use temperature 0, but Ollama output is not guaranteed bit-identical across versions or hardware, so expect small differences in LLM-dependent numbers. Each benchmark was run once; **no confidence intervals are reported**, and with 41 answerable questions one question is 2.4 percentage points.
- `evaluation/reports/rag/qa_results_checker_v1.json` is the QA run *before* the claim-checker fixes described in [RAG_BENCHMARK.md](RAG_BENCHMARK.md). It is kept so the effect of those (eval-informed) changes is visible.

## Files

| Path | Content |
|---|---|
| `evaluation/datasets/recordings/meetings.json` | Scripts, speakers/voices, glossary, provenance, licence |
| `evaluation/datasets/references/*.json` | Reference transcripts with measured timestamps and audio hashes |
| `evaluation/datasets/qa_benchmark.json` | 47 questions with rubrics, evidence ids, answerability, speaker, temporal labels |
| `evaluation/datasets/meeting_annotations.json` | Gold action items/decisions, cross-meeting revisions, summary facts |
| `evaluation/reports/transcription/versions/<rec>/<config>.json` | Every transcript version scored, with edit histories |
| `evaluation/reports/**.json` | Raw measured results, including per-question and per-item rows |

The legacy `evaluation/benchmark_models.py` and its report (1 question, keyword rubric) are left unchanged for history. They are superseded by the benchmarks above.
