# Architecture

## Overview

ECHONIX AI is a microservices system. All services run in Docker containers and communicate over HTTP or through a shared message queue (Redis + Celery).

The central design principle is that **`core/` is a pure sync Python library with no framework dependencies**. Both the CLI and the API call `core/` directly, keeping business logic testable in isolation.

---

## Service Map

```
┌────────────────────────────────────────────────────────────┐
│                     Client Layer                           │
│        Browser (Web UI)          CLI (standalone)          │
└──────────────────┬─────────────────────────────────────────┘
                   │ HTTP
                   ▼
┌──────────────────────────────────────────────────────────────┐
│   gateway  (port 8000)                                       │
│   FastAPI + async SQLAlchemy                                 │
│   Serves Web UI at GET /                                     │
│   Serves stored files at GET /storage/{key}                  │
│   Forwards long tasks → Redis → task_worker via Celery       │
└───────┬─────────────────────────────────────────────────────┘
        │ Celery (Redis broker)
        ▼
┌──────────────────────────────────────────────────────────────┐
│   task_worker_stt  (queue: stt,  concurrency = STT_CONCURRENCY)   │
│   task_worker_llm  (queue: llm,  concurrency = LLM_CONCURRENCY)   │
│   - stt queue:  run_stt        → HTTP → stt_service               │
│   - llm queue:  run_correction → LLM API (direct)                 │
│                 run_summary    → LLM API (direct)                  │
│                 run_aggregation→ LLM API (direct)                  │
└───────┬────────────────────────────────────────────────────────────┘
        │
        ├─── HTTP ──► stt_service (port 8080)
        │              backend = STT_BACKEND in {whisperx, faster_whisper}
        │              - whisperx       : thin orchestrator, spawns per-task containers
        │              - faster_whisper : model loaded in-process (CPU or CUDA)
        │
        └─── HTTP ──► LLM server (user-configured, any OpenAI-compatible)
                      e.g. vLLM, Ollama, OpenAI, Anthropic

Shared resources (all containers):
  ┌──────────────┐  ┌──────────────────────┐  ┌──────────────┐
  │  Redis :6379 │  │  Local filesystem    │  │  SQLite file │
  │  (Celery)    │  │  ./data/storage/     │  │  (metadata)  │
  └──────────────┘  └──────────────────────┘  └──────────────┘
```

---

## Data Flow

### Option A: Audio Upload → Summary

```
POST /meetings/{id}/audio
  → Store audio to ./data/storage/meetings/{id}/audio/{filename}
  → Create Transcript row (audio_ref set, raw_ref = null)
  → Create Task row (status = pending)
  → celery_app.send_task("run_stt", [task_id, transcript_id, audio_ref, language, stt_url?])
  → Return {task_id, transcript_id}

[Celery worker: run_stt]
  → Task.status = running
  → HTTP POST stt_service/transcribe (sends audio bytes + optional hotwords / initial_prompt)
  → stt_service returns {text, duration_seconds, language, segments}
  → Store transcript text to ./data/storage/meetings/{id}/transcripts/raw.txt
  → Update Transcript.raw_ref
  → Task.status = done
```

Inside `stt_service`, the transcribe call is dispatched per backend:
- `faster_whisper` — picks an instance from an in-process model pool, runs inference synchronously.
- `whisperx` — copies audio to a shared docker volume (`stt_workdir`), POSTs to the host's Docker Engine API to create + start + wait on a `whisperx-cli:local` container, reads the JSON output, deletes the container, returns the result.

### Option B: Direct Transcript Input → Summary (skip STT)

```
POST /meetings/{id}/transcript  {"text": "...", "language": "zh"}
  → Store text to raw.txt AND corrected.txt
  → Create Transcript row with both refs set
  → Return TranscriptResponse immediately (no task queued)
```

### Correction → Summary (common path)

```
POST /meetings/{id}/correct
  → Read Transcript.raw_ref
  → Create Task row (status = pending)
  → celery_app.send_task("run_correction", [..., llm_base_url?, llm_model?, llm_api_key?])

[Celery worker: run_correction]
  → Apply dictionary substitutions (longest-match, single-pass)
  → Call LLM with corrected text + dictionary hints
  → Store result to ./data/storage/meetings/{id}/transcripts/corrected.txt
  → Update Transcript.corrected_ref → Task.status = done

POST /meetings/{id}/summarize
  → Read Transcript (corrected_ref if available, else raw_ref)
  → celery_app.send_task("run_summary", [..., llm_base_url?, llm_model?, llm_api_key?])

[Celery worker: run_summary]
  → Resolve system prompt: custom_system_prompt > prompt_id (DB) > scene template
  → Build MeetingContext from participants, topics, date
  → Call LLM → strip <think>...</think> → store Summary row
  → Task.status = done
```

### Task Status Tracking

```
Client polls GET /tasks/{id}    → DB lookup → return TaskResponse
            OR
Client opens GET /tasks/{id}/stream (SSE)
  → StreamingResponse polls DB every 2s
  → Yields SSE event on each status change
  → Closes stream when status is done / failed / cancelled
```

---

## Abstraction Layers

Every external dependency has a base class that can be swapped without touching callers.

| Layer | Base class | Current implementation | Swap to |
|-------|-----------|----------------------|---------|
| LLM | `core/llm/base.py::BaseLLM` | `LiteLLMClient` (OpenAI-compatible, Ollama, Anthropic) | Any provider via LiteLLM |
| STT | `core/stt/base.py::BaseSTT` | `WhisperXDockerSTT` (default, container-per-task) / `FasterWhisperSTT` (in-process) / `HTTPSTTClient` (the remote-stt-service client used by gateway+worker) | NVIDIA Riva, OpenAI Whisper API |
| Storage | `core/storage/base.py::BaseStorage` | `LocalStorage` (filesystem) | S3, GCS, Azure Blob |
| Correction | `core/correction/corrector.py` | Dictionary + LiteLLM pipeline | Any BaseLLM |

---

## Database Schema

All primary keys are `uuid.UUID`. SQLite in development, PostgreSQL in production.

```
meetings
  id            UUID PK
  title         TEXT
  date          DATETIME
  language      TEXT
  created_at    DATETIME

transcripts
  id                UUID PK
  meeting_id        UUID FK → meetings.id
  audio_ref         TEXT (storage key — null if transcript was typed directly)
  raw_ref           TEXT (storage key, set by STT worker or direct input)
  corrected_ref     TEXT (storage key, set by correction worker or direct input)
  language          TEXT
  duration_seconds  FLOAT (null if transcript was typed directly)
  created_at        DATETIME

summaries
  id                 UUID PK
  meeting_id         UUID FK → meetings.id (null for aggregations)
  transcript_id      UUID
  content            TEXT (full summary Markdown)
  content_ref        TEXT (storage key, optional)
  is_aggregated      BOOLEAN
  source_meeting_ids TEXT (JSON array of UUID strings, for aggregations)
  created_at         DATETIME

tasks
  id              UUID PK
  meeting_id      UUID FK → meetings.id
  task_type       ENUM (stt, correction, summary, aggregation)
  status          ENUM (pending, running, done, failed, cancelled)
  celery_task_id  TEXT (Celery result ID, for revoke)
  input_ref       TEXT (storage key)
  output_ref      TEXT (storage key or summary UUID)
  error           TEXT
  created_at      DATETIME

system_prompts
  id             UUID PK
  name           TEXT
  scene          ENUM (weekly_standup, project_review, client_interview, general, custom)
  template       TEXT (system prompt text)
  is_builtin     BOOLEAN
  created_at     DATETIME
```

---

## Storage Layout

Files are stored on the local filesystem at `LOCAL_STORAGE_PATH` (default `./data/storage/`).
In Docker, `./data/` is mounted as a volume so files persist across container restarts and rebuilds.

```
data/storage/
├── meetings/
│   └── {meeting_id}/
│       ├── audio/
│       │   └── {filename}              ← original uploaded audio
│       ├── transcripts/
│       │   ├── raw.txt                 ← STT output or direct input
│       │   └── corrected.txt           ← LLM-corrected or direct input
│       └── summary.md                  ← summary content
└── aggregations/
    └── meetings_{id1}_{id2}_...md      ← cross-meeting aggregation
```

The gateway mounts this directory at `/storage`, so files are accessible directly:
```
GET http://localhost:8000/storage/meetings/{id}/audio/{filename}
```

---

## STT Backends

The `stt_service` container exposes a single `POST /transcribe` HTTP API; the implementation behind it is chosen at startup via `STT_BACKEND` + the matching compose profile.

### whisperx (default, container-per-task)

The `stt_service_whisperx` image is a thin FastAPI orchestrator (`docker/stt_service.whisperx.Dockerfile`) — it does **not** contain whisperx itself, only `fastapi` + `httpx` + a mount of `/var/run/docker.sock`.

Per `/transcribe` request, `WhisperXDockerSTT` talks to the host's Docker Engine HTTP API and runs:

```
POST /containers/create   (image=whisperx-cli:local, Cmd=[audio_path, --language, ...])
POST /containers/{id}/start
POST /containers/{id}/wait      ← long-polls until container exits
GET  /containers/{id}/logs
DELETE /containers/{id}
```

Audio I/O happens on a shared `stt_workdir` volume mounted at `/workdir` in the orchestrator and `/work` in the spawned `whisperx-cli` container. The HF model cache is bind-mounted from the host (`HF_CACHE_HOST_PATH`, default `${HOME}/.cache/huggingface`) into each spawned container, so model files are shared with the faster-whisper backend (both use `Systran/faster-whisper-*` from HF Hub).

**One-time setup** (build the per-task image):
```bash
docker compose --profile whisperx-build build whisperx_cli
```

The `whisperx-cli:local` image is CPU-only by default (`docker/whisperx_cli.Dockerfile`). It can be rebuilt with GPU args (`BASE_IMAGE=nvidia/cuda:12.2.2-cudnn8-runtime-ubuntu22.04`, `TORCH_INDEX_URL=https://download.pytorch.org/whl/cu121`, `STRIP_TRITON=0`).

### faster_whisper (alternative, in-process)

The `stt_service` image (`docker/stt_service.Dockerfile`) is built on `nvidia/cuda:12.2.2-cudnn8-runtime-ubuntu22.04` with faster-whisper installed. On startup it loads `STT_WORKERS` model instances into an `asyncio.Queue` pool and serves transcribe requests by acquiring an instance from the pool.

- GPU: `STT_DEVICE=cuda`, `STT_COMPUTE_TYPE=float16` (recommended for Ampere+).
- CPU: `STT_DEVICE=cpu`, `STT_COMPUTE_TYPE=int8`.

For GPU mode, the host needs NVIDIA Container Toolkit; `deploy.resources.reservations.devices` in `docker-compose.yml` makes the GPU visible to this container.

### Shared

Both backends:
- Pull `Systran/faster-whisper-*` from HF Hub into `~/.cache/huggingface/` on the host.
- Expose identical request/response shape on `POST /transcribe`.
- Accept `hotwords` / `initial_prompt` form fields (faster_whisper passes `initial_prompt` to its own decoder; `hotwords` is ignored by older faster-whisper versions, supported by ≥ 1.0).

Only the active `stt_service*` container needs GPU access. All other containers (`gateway`, `task_worker_*`, `redis`) remain unchanged regardless of backend.

---

## Upgrade Paths

### SQLite → PostgreSQL

Change `DATABASE_URL` in `.env`:
```env
DATABASE_URL=postgresql+asyncpg://user:pass@host:5432/echonix_ai
```

Add `asyncpg` to dependencies. No code changes.

### Local Storage → S3 / GCS

Implement `core/storage/base.py::BaseStorage`:

```python
class S3Storage(BaseStorage):
    def upload(self, key, data, content_type): ...
    def download(self, key): ...
    def delete(self, key): ...
    def get_url(self, key, expires_seconds=3600): ...
    def exists(self, key): ...
```

Update `get_storage()` in `core/storage/__init__.py` to return the new backend.

### STT → External API (e.g. NVIDIA Riva)

Implement `core/stt/base.py::BaseSTT` and update `services/gateway/dependencies.py::get_stt()`.

### Docker Compose → Kubernetes

Each service in `docker-compose.yml` maps 1:1 to a Kubernetes `Deployment`:

| Docker service | K8s notes |
|----------------|-----------|
| `gateway` | Standard Deployment |
| `task_worker_stt` | Scale replicas; keep concurrency ≤ STT_WORKERS per replica |
| `task_worker_llm` | Scale replicas horizontally |
| `stt_service` | 1 replica, GPU node selector required |
| `redis` | Use managed Redis (ElastiCache, Cloud Memorystore) |
| SQLite | Use managed PostgreSQL |
| Local storage | Use S3 / GCS with the new storage backend |

---

## Correction Pipeline Detail

```
Input text
    │
    ▼ Stage 1: CorrectionDictionary.apply()
    │   - Sort all entries by key length (longest first)
    │   - Compile into single regex: pattern1|pattern2|...
    │   - Single-pass substitution (replaced text is never re-scanned)
    │
    ▼ Stage 2: LLM correction
    │   - System prompt includes dictionary as a hint: "- get hub → GitHub"
    │   - LLM handles long-tail errors not in the dictionary
    │   - <think>...</think> blocks stripped from response
    │
    ▼ Corrected text
```

The single-pass regex ensures that if "AI model" is in the dictionary, it will not be broken into "AI" and "model" by a shorter entry.

---

## Why Celery (not asyncio background tasks)?

FastAPI's `BackgroundTasks` runs in the same process and dies with the server. Celery tasks:
- Persist across server restarts
- Can be cancelled via `revoke`
- Are retryable
- Can be inspected and monitored
- Scale independently (add more task_worker_stt / task_worker_llm replicas)

The trade-off is operational complexity (Redis required). For a simpler deployment, `BackgroundTasks` or `asyncio.create_task` would be sufficient if durability is not needed.
