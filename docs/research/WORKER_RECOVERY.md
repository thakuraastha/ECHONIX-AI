# Worker recovery, idempotency and partial results

## Model

Durable state lives in the `processing_jobs` table, not in Celery. Celery (or the CLI) only delivers a job id.

| Field | Role |
|---|---|
| `idempotency_key` (unique) | `sha256(meeting_id | audio_sha256 | canonical config)`. Same recording + same options for the same meeting ⇒ same job. |
| `stages` (JSON) | Per stage: `status` (pending/running/done/failed/skipped), `attempts`, `output`, `error`, `transient`, `interrupted`, timestamps, worker. |
| `lease_owner`, `lease_expires_at`, `heartbeat_at` | A worker owns a job only while it heart-beats (every lease/3 s, also during long stages). |
| `status` | `queued`, `running`, `succeeded`, `partial` (usable outputs exist, a later stage failed), `failed`, `cancelled`. |
| `error_stage`, `error` | Shown to users as the failure stage. |
| `recoveries`, `submissions` | Number of crash recoveries; number of identical submissions. |

## Guarantees and how they are enforced

| Failure | Behaviour |
|---|---|
| Duplicate submission (double click, client retry, re-running the CLI) | Same idempotency key ⇒ existing job returned (`200`, `duplicate_submission: true`), no second dispatch. |
| Interrupted upload | Chunks appended at a server-tracked offset; a stale or overlapping chunk gets `409` with the correct offset; completion verifies size **and** SHA-256; a mismatch discards the data. Audio is stored content-addressed, so the same bytes are never stored twice. |
| Worker killed mid-stage (SIGKILL, OOM, host restart) | Lease expires; `recover_stale()` (run on worker start-up and by the CLI) requeues the job and marks the interrupted stage `pending` with `interrupted += 1`. Completed stages are skipped on resume. |
| Crash after a stage wrote its output but before the checkpoint | Stages are re-runnable: an existing raw/dictionary/LLM version is reused instead of re-transcribing; summaries use a deterministic id (`uuid5(job, "summary")`); action items use deterministic ids and stale ones are removed. |
| Transient failure (timeout, connection refused, 429/503) | Retried with backoff up to `max_attempts` per stage. |
| Permanent failure (corrupt audio, checksum mismatch) | Not retried; job `failed` with `error_stage`. |
| Model timeout | Each stage runs under a wall-clock limit; a timeout is a transient `StageTimeout`. (A Python thread cannot be killed: the abandoned call's late result is ignored.) |
| Optional stage fails (LLM correction, index, summary, actions) | Later stages still run on the best available version; job ends `partial`; UI shows which outputs exist and offers "retry failed stage" (`POST /api/jobs/{id}/resume`, which resets only failed stages). |
| Temporary files | Each attempt gets its own scratch directory, removed on success and failure. Files left by a *killed* attempt are removed by the next lease holder before it runs (found by the reliability benchmark below). |
| Application restart | Worker start-up runs migrations, recovers stale jobs and re-dispatches queued ones. Celery uses `acks_late` + `task_reject_on_worker_lost`. |

## Tests (all executed)

- `tests/test_job_recovery.py`: duplicate submission; transient retry; permanent no-retry; optional-stage partial; model timeout; scratch cleanup; completed stages not re-run; live lease cannot be stolen; **real SIGKILL of a worker process mid-stage** followed by recovery; cleanup of a killed attempt's scratch.
- `tests/test_pipeline_stages.py`: the production stages end to end (mock STT only): versions, speakers, timestamps, verified items; re-running every stage creates no duplicate summaries, items or versions and does not call STT again; LLM outage ⇒ `partial` with usable transcript; tampered audio ⇒ `failed` at ingest without retries.
- `tests/test_api_pipeline.py`: interrupted upload resumes from server offset; checksum mismatch; idempotent API submission (dispatched once); resume resets only failed stages.

## Long-recording benchmark (real pipeline, no mocks)

`python evaluation/reliability_bench.py`: a ~12-minute recording through `echonix-ai process` (local faster-whisper, diarization, dictionary, indexing, action items). The worker is SIGKILLed during speech-to-text, restarted, and the command is then run a third time.

<!-- BEGIN:reliability_table -->
Audio length 724.9 s (168 STT segments). Worker SIGKILLed 4.6 s after start (during STT); job left `running`. Restart completed in 30.2 s with 1 recovery, STT attempts 2. Duplicate submission returned the existing job in 2.3 s (3 submissions → 1 job). Scratch files left: 0.

| Check | Result |
|---|---:|
| job not reported done after kill | pass |
| recovered and succeeded | pass |
| ingest not rerun | pass |
| no duplicate job | pass |
| no duplicate versions | pass |
| no duplicate action items | pass |
| no duplicate transcript rows | pass |
| scratch cleaned | pass |
<!-- END:reliability_table -->

Not covered: multi-host deployments sharing one scratch directory, or Redis/broker loss (job state survives in the DB, but a queued job id must be re-dispatched; the worker does this at start-up). PostgreSQL row-locking semantics were not tested (SQLite only).
