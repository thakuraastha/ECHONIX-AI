# Audio pipeline: audit and updated architecture

Goal: convert recordings into summaries and answers **while preserving who said what, when, and with what certainty.**

## 1. Audit of the original pipeline

The original path was: upload → STT task → `raw.txt` → optional dictionary + LLM correction → `corrected.txt` → summary / RAG index → answers.
Every point where a timestamp, name, number, speaker or meaning could be lost or altered:

| # | Where | What was lost or altered | Consequence |
|---|---|---|---|
| 1 | `services/task_worker/tasks/stt.py` | STT returned time-aligned segments, but only `result.text` (one joined string) was stored. | **Every timestamp was discarded.** RAG chunks for audio transcripts always had `start_time = -1`; "evidence" could not be traced back to the audio. |
| 2 | `core/stt/faster_whisper_client.py`, `core/stt/whisperx_cli.py` | No diarization on the faster-whisper path; WhisperX parser ignored any speaker field. | No speaker attribution at all. "Who said X" could only be guessed from names spoken in the text. |
| 3 | `core/correction/corrector.py` | The LLM rewrote the *whole transcript as one string*, with "improve punctuation and readability" in the prompt. | No mapping from corrected text to audio time, and nothing stopped the model from changing values. |
| 4 | `tasks/correction.py`, `PUT /meetings/{id}/transcript` | `corrected.txt` was overwritten on every correction or manual edit. | No correction history; earlier versions were unrecoverable. |
| 5 | `core/correction/dictionary.py` | Plain substring replacement. | An entry `Al → Alice` also rewrote "**Al**so"; short entries corrupted unrelated words. |
| 6 | `tasks/stt.py` | Fixed key `meetings/{id}/transcripts/raw.txt`. | A second recording for the same meeting silently overwrote the first transcript file. |
| 7 | `core/rag/chunking.py` | Chunk time and speaker came from regexes over text offsets. | Approximate at best; no transcript version or segment ids travelled with chunks. |
| 8 | `core/rag/grounding_validator.py` | "Supported" if ≥45 % of an answer's words longer than 3 characters appeared anywhere in the retrieved text. | Numbers shorter than 4 characters were ignored entirely; "budget is 44,000" passed against "42,000"; wrong owner/date/negation passed if the vocabulary matched. |
| 9 | `routers/rag.py /action-items` | Free-form JSON from a RAG answer; parse failure silently returned `[]`. | Owners/deadlines never verified; suggestions could appear as assignments. |
| 10 | `core/summary/templates.py` | Required format `- [ ] Owner: task`. | Pressured the model to invent an owner for every task. |
| 11 | Celery tasks | Status column only; no checkpoints, leases or idempotency. | A killed worker left tasks `running` forever; re-running a summary created duplicate rows; temp files (`delete=False`) leaked on crashes. |
| 12 | Gateway | No authentication; `/storage` served every recording and transcript publicly; CORS `*`; deleting a meeting left derived files. | Privacy exposure. |
| 13 | `evaluation/` | 52 short text-only items, run on **1 question**, keyword rubric, no evidence spans, no timestamps, no audio. | Results could not support any claim about factual reliability. |

## 2. Updated architecture

```
 Upload (resumable, SHA-256 verified, content-addressed)            POST /api/uploads …/complete
        │
        ▼
 ProcessingJob (DB row: idempotency key, lease, per-stage state)     POST /api/meetings/{id}/jobs
        │  JobRunner — checkpoint after every stage, retries, timeouts, scratch cleanup
        ▼
 ingest ─► stt (+ local diarization) ─► dictionary ─► llm_correction* ─► index* ─► summary* ─► actions*
              │                            │                 │                │            │           │
              ▼                            ▼                 ▼                │            │           │
         v1_raw.json              v2_dictionary.json   v3_llm.json            │            │           │
         (immutable TranscriptVersion: segments with id, start, end,          │            │           │
          speaker label, ASR confidence, flags; Edit history per version)    │            │           │
                                                                              ▼            ▼           ▼
                       Chroma chunks = whole segments + recording id, version, speakers,  Summary   ActionItemRecord
                       segment ids, exact start/end                                     (+factuality (verified evidence,
                              │                                                          check)      status history)
                              ▼
          Retrieval (hybrid BM25 + dense) ─► generation ─► claim-level support check ─► answer
                                                              │
                     every kept claim carries: recording, version, segment ids, speaker, start/end, quote
                     unsupported claims are removed; no supported claim → explicit abstention
                     uncertainty notes: unknown/unnamed speaker, low ASR confidence, no timestamp
                                                        (* optional stages: failure ⇒ job "partial", earlier outputs kept)
```

### Key components

| Concern | Module |
|---|---|
| Versioned, time-aligned transcripts | `core/transcript/schema.py`, `core/transcript/store.py` |
| Fact-bearing token detection (numbers, dates, names, negations) | `core/factcheck/critical.py` |
| Segment-level, guarded correction | `core/correction/segment_corrector.py`, `core/correction/dictionary.py` |
| Local diarization baseline | `core/stt/diarization.py` |
| Provenance-preserving chunking | `core/rag/segment_chunking.py` |
| Claim-level support | `core/rag/claim_support.py`, used by `core/rag/rag_pipeline.py` |
| Action items / decisions | `core/intelligence/actions.py`, `core/models/action_item.py` |
| Summary factuality | `core/intelligence/summary_factuality.py` |
| Jobs, leases, checkpoints | `core/jobs/runner.py`, `core/jobs/stages.py`, `core/models/job.py` |
| API | `services/gateway/routers/pipeline.py` |
| Worker entry + crash recovery | `services/task_worker/tasks/pipeline.py` |
| In-process pipeline (no Docker) | `echonix-ai process` in `cli/main.py` |

### Invariants

1. **The original is never modified.** Each stage writes a new immutable version; re-saving identical content is a no-op, different content under an existing version number is refused.
2. **Timestamps are never moved or invented.** `TranscriptVersion.derive()` refuses any change to segment ids or start/end. Pasted text without timing is stored with `start = -1` and shown as "no timestamp".
3. **Names are never inferred.** Diarization yields `SPEAKER_00`…; a name appears only when a person assigns it (`POST /api/meetings/{id}/speakers`), stored as a new `human` version with `speaker_source = "user"`.
4. **Critical facts are not edited silently.** The LLM correction guard rejects edits that change numbers, dates, negations or non-glossary names, or rewrite more than half a segment; rejected edits are kept for review.
5. **Answers carry evidence or abstain.** See [RAG_BENCHMARK.md](RAG_BENCHMARK.md).

### API (new)

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/uploads` · PUT `/api/uploads/{id}?offset=` · GET `/api/uploads/{id}` · POST `/api/uploads/{id}/complete` | Resumable upload with server-side offset and checksum |
| POST | `/api/meetings/{id}/jobs` | Idempotent job submission (200 = existing job, 202 = new) |
| GET | `/api/jobs/{id}`, `/api/meetings/{id}/jobs` | Stage-level status, errors, partial outputs |
| POST | `/api/jobs/{id}/resume` | Retry only the failed stages |
| GET | `/api/meetings/{id}/transcript-versions[/{n}]` | Manifest / one version |
| GET | `/api/meetings/{id}/transcript-diff?base=1` | Applied changes and rejected edits |
| POST | `/api/meetings/{id}/speakers` | User-asserted speaker names (new version) |
| GET | `/api/meetings/{id}/action-items` | Verified items with evidence |
| GET | `/api/meetings/{id}/audio` | Authenticated original audio (Range requests) for playback of cited spans |
| GET | `/api/privacy/processing` | Which components are local vs external |

The legacy endpoints still work. Legacy STT now also stores a v1 version (so its timestamps survive), legacy correction produces versions when one exists, and manual edits archive the previous text.

### UI

The web UI (light and dark themes) adds: process-a-recording with live stage status and "partial" labelling; an **Evidence** view (versions, speakers, low-confidence flags, click-to-play any segment); **Corrections** (applied vs rejected edits); verified **Actions**; claim-level chat answers with playable evidence and uncertainty notes; a **Benchmarks** page rendered from the measured reports; a privacy panel.
