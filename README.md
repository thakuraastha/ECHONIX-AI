# ECHONIX AI

AI-powered meeting intelligence — transcribes recordings and YouTube videos, corrects transcripts, generates structured summaries, and answers cited questions with RAG. Multiple summaries can be aggregated into cross-meeting reports.

## Features

- **Speech-to-Text** via [WhisperX](https://github.com/m-bain/whisperX) (default, container-per-task with `--hotwords` / `--initial_prompt` support) or [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (alternative, model-pool in-process), swappable per deployment
- **LLM Transcript Correction** — contextual repair of STT errors with any OpenAI-compatible server, Ollama, or Anthropic
- **Custom Correction Dictionary** — deterministic substitution for proper nouns, names, and technical terms (CSV / JSON)
- **Structured Summaries** — built-in scene templates (weekly standup, project review, client interview, general) plus user-defined prompts
- **Cross-Meeting Aggregation** — synthesize multiple meeting summaries into a single cross-meeting report
- **Document Export** — Markdown output with optional attached images and documents
- **Web UI + REST API** — browser frontend served from the gateway, fully async FastAPI backend
- **Grounded RAG Q&A** — persistent ChromaDB, MiniLM embeddings, hybrid BM25/dense retrieval, citations, timestamps, and cross-meeting search
- **Local model routing** — Qwen 2.5, Llama 3.2, and Phi-3 through Ollama with complexity-aware automatic selection
- **Knowledge workspace** — separate HTML/CSS/JavaScript frontend for chat, document ingestion, action items, and measured benchmark results
- **CLI** — standalone file-based tool; works without Docker, points at any STT/LLM server

## Architecture

```
Audio File
    │
    ▼
STT Service (faster-whisper / WhisperX — selected by STT_BACKEND)
    │
    ▼
Correction Pipeline
  ① Dictionary substitution  ← deterministic, proper nouns first
  ② LLM contextual repair    ← handles long-tail STT errors
    │
    ▼
LLM Summarizer + Prompt Template
    │
    ├──► Single Meeting Summary ──► Markdown Export
    │
    └──► Multiple Summaries ──────► Aggregator ──► Cross-meeting Report
```

Long-running operations (STT, correction, summarization) run asynchronously via Celery. Use `GET /tasks/{id}` to poll or `GET /tasks/{id}/stream` (SSE) for real-time updates.

### Services

| Container | Port | Role |
|-----------|------|------|
| `gateway` | 8000 | FastAPI REST API + Web UI (`GET /`) |
| `stt_service` | 8080 | STT HTTP server — backend chosen via `STT_BACKEND` + matching compose profile (`whisperx` default, `faster-whisper` alternative) |
| `task_worker_stt` | — | Celery worker — STT queue |
| `task_worker_llm` | — | Celery worker — LLM queue (correction / summary / aggregation) |
| `redis` | 6379 | Celery broker |

## Quickstart

**Requirements:** Docker + Docker Compose, and an LLM (local or cloud).

```bash
git clone <repo-url>
cd ECHONIX-AI

cp .env.example .env
# Edit .env — set LLM_MODEL, LLM_BASE_URL, LLM_API_KEY
# See .env.example for examples (vLLM, Ollama, OpenAI, Anthropic)

# First-time only — build the per-task WhisperX CLI image (~3-8 min):
docker compose --profile whisperx-build build whisperx_cli

# Start the stack (default profile = whisperx, from COMPOSE_PROFILES in .env):
docker compose up -d --build
```

- Web UI: **http://localhost:8000**
- Swagger docs: **http://localhost:8000/docs**

> After editing `.env`, always run `docker compose up -d` (not `restart`) to re-read env vars.

### STT backend

The default and recommended backend is **WhisperX on CPU**:

```env
COMPOSE_PROFILES=whisperx
STT_BACKEND=whisperx
STT_DEVICE=cpu
STT_COMPUTE_TYPE=int8
```

The `stt_service` container is a thin FastAPI orchestrator. For each `/transcribe` request it spawns a fresh `whisperx-cli:local` container via the Docker Engine HTTP API (mounted `/var/run/docker.sock`), waits for it to exit, then tears it down. The Web UI's audio upload page shows extra inputs for **Hotwords** and **Initial Prompt** (both supported only by WhisperX).

**Alternative backend — faster-whisper** (model loaded in-process, no per-task container churn):

```env
COMPOSE_PROFILES=faster-whisper
STT_BACKEND=faster_whisper
STT_DEVICE=cuda          # or cpu
STT_COMPUTE_TYPE=float16 # or int8 for cpu
```

Both backends pull `Systran/faster-whisper-*` from the same HF Hub cache (bound from the host at `~/.cache/huggingface/`), so a model downloaded by one is reused by the other.

#### Switching between backends

The two backends are mutually exclusive — only one `stt_service` container runs at a time, selected by the active compose profile. To switch:

```bash
# 1. Stop the currently active profile (use whichever you're on)
docker compose --profile whisperx down            # or --profile faster-whisper

# 2. Edit .env — change BOTH lines together:
#      COMPOSE_PROFILES=<faster-whisper | whisperx>
#      STT_BACKEND=<faster_whisper | whisperx>
#    (Hyphen in COMPOSE_PROFILES, underscore in STT_BACKEND.)

# 3. Bring up the new profile
docker compose --profile faster-whisper up -d     # or:
docker compose --profile whisperx up -d
```

First-time switch **to WhisperX** also needs the per-task CLI image:
```bash
docker compose --profile whisperx-build build whisperx_cli   # ~3-8 min, one-off
```

The orchestrator image (`stt_service_whisperx`) and the faster-whisper image are built automatically on `up`. Subsequent switches don't need `--build`.

You can verify the active backend any time:
```bash
curl -s http://localhost:8000/info | python3 -m json.tool | grep stt_backend
```

### Environment variables

All in `.env`. The most relevant for STT/LLM:

| Variable | Accepted values | Notes |
|----------|----------------|-------|
| `LLM_MODEL` | provider/model — e.g. `gpt-4o`, `ollama/llama3.2`, `gemini/gemini-2.0-flash`, `openai/Qwen/Qwen3-4B` (vLLM) | LiteLLM convention |
| `LLM_BASE_URL` | URL | Required for local servers (vLLM, Ollama). Leave empty for OpenAI / Anthropic / Gemini |
| `LLM_API_KEY` | string | Set to `no-key` for local servers that don't require auth — must not be empty |
| `STT_BACKEND` | `whisperx` (default) \| `faster_whisper` | Must match the active compose profile |
| `COMPOSE_PROFILES` | `whisperx` (default) \| `faster-whisper` | Note the hyphen for `faster-whisper` — these are compose profile names, not backend names |
| `STT_MODEL` | `tiny`, `base`, `small`, `medium`, `large-v2`, `large-v3` | Both backends fetch from `Systran/faster-whisper-*` on HF Hub |
| `STT_DEVICE` | `cpu` \| `cuda` | The WhisperX image defaults to CPU build; rebuild with GPU args for `cuda` |
| `STT_COMPUTE_TYPE` | `float16`, `int8_float16`, `int8`, `float32` | `float16` for GPU, `int8` for CPU |
| `STT_WORKERS` | int | faster-whisper: # of loaded model instances. WhisperX: # of concurrent spawned containers |
| `STT_INITIAL_PROMPT` | string | Decoder context hint, e.g. `This is an English meeting recording`. Applied per-request unless overridden |
| `STT_HOTWORDS` | comma-separated | WhisperX-only bias toward proper nouns, e.g. `eXmp-q911, DQE, ubuntu`. Ignored by faster-whisper |
| `WHISPERX_REF` | commit SHA | Pinned version of `JH989876525/whisperX` baked into `whisperx-cli` image |
| `WHISPERX_IMAGE` | image tag | Tag of the per-task image (default `whisperx-cli:local`) |
| `HF_CACHE_HOST_PATH` | host path | Bound into each spawned task container. Empty → compose defaults to `${HOME}/.cache/huggingface` |

## CLI

The CLI is file-based and requires no database. It sends HTTP requests to your STT and LLM servers.

```bash
pip install -e ".[cli]"

# Transcribe audio → stdout or file
echonix-ai transcribe audio.mp3 \
  --stt-url http://localhost:8080

# Correct a transcript with LLM + optional dictionary
echonix-ai correct transcript.txt \
  --llm-url http://localhost:8002/v1 \
  --model openai/Qwen/Qwen3-4B \
  --terms "Alibaba=Alibaba,get hub=GitHub" \
  --output corrected.txt

# Generate a summary
echonix-ai summarize corrected.txt \
  --llm-url http://localhost:8002/v1 \
  --model openai/Qwen/Qwen3-4B \
  --scene weekly_standup \
  --output summary.md

# Aggregate multiple summaries into a report
echonix-ai aggregate week1.md week2.md week3.md \
  --llm-url http://localhost:8002/v1 \
  --model openai/Qwen/Qwen3-4B \
  --output report.md
```

## LLM Configuration

Edit `.env` — no code changes needed to switch providers.

```env
# Local vLLM / any OpenAI-compatible server
LLM_MODEL=openai/Qwen/Qwen3-4B
LLM_BASE_URL=http://host.docker.internal:8002/v1
LLM_API_KEY=no-key       # local servers: use "no-key" (cannot be empty)

# OpenAI
LLM_MODEL=openai/gpt-4o
LLM_API_KEY=sk-...

# Ollama
LLM_MODEL=ollama/llama3.2
LLM_BASE_URL=http://host.docker.internal:11434

# Anthropic
LLM_MODEL=anthropic/<model-id>
LLM_API_KEY=sk-ant-...
```

## Evidence and reliability

ECHONIX AI is built to preserve **who said what, when, and with what certainty**:

- **Traceable transcripts.** Speech-to-text output is stored as an immutable, time-aligned version (segment id, start/end, speaker label, ASR confidence). Dictionary, LLM and human edits each create a new version with a full edit history; the original is never overwritten.
- **Guarded correction.** LLM corrections that would change a number, date, negation or name, or rewrite too much, are rejected and kept for review.
- **Grounded answers.** Each claim in an answer is checked against the cited transcript segments. Unsupported claims are removed, and the system abstains when nothing is supported. Evidence comes with recording, version, speaker and timestamps, and can be played back in the UI.
- **Verified action items.** Owners and deadlines are recorded only when the meeting states them. Proposals, agreements, revisions, cancellations and disagreements are kept distinct, across meetings too.
- **Recoverable processing.** Resumable checksum-verified uploads, idempotent jobs, per-stage checkpoints, leases, retries and timeouts. A killed worker resumes without redoing finished work or duplicating outputs.
- **Privacy controls.** Optional API key, retention purge, full deletion, and a report of which components send data to external services.

Run a recording through the full pipeline locally, with no Docker:

```bash
echonix-ai process meeting.wav --title "Weekly sync" --date 2026-12-01 --term "North Wind=Northwind"
```

Research documentation, with every number generated from the measured reports in `evaluation/reports/`:

| Document | Contents |
|---|---|
| [AUDIO_PIPELINE](docs/research/AUDIO_PIPELINE.md) | Audit of the original pipeline, updated architecture, API |
| [TRANSCRIPTION_EVALUATION](docs/research/TRANSCRIPTION_EVALUATION.md) | Dataset, provenance, conventions, WER and critical-fact error rates |
| [CORRECTION_ERROR_ANALYSIS](docs/research/CORRECTION_ERROR_ANALYSIS.md) | Raw vs dictionary vs LLM vs guarded LLM |
| [RAG_BENCHMARK](docs/research/RAG_BENCHMARK.md) | 47-question benchmark: retrieval, answers, abstention, per-question results |
| [ACTION_ITEM_EVALUATION](docs/research/ACTION_ITEM_EVALUATION.md) | Owners, deadlines, statuses, cross-meeting revisions |
| [SUMMARY_FACTUALITY](docs/research/SUMMARY_FACTUALITY.md) | Preserved, omitted and contradicted facts; introduced content |
| [WORKER_RECOVERY](docs/research/WORKER_RECOVERY.md) | Failure handling and the long-recording crash test |
| [DATA_PRIVACY](docs/research/DATA_PRIVACY.md) | Auth, retention, deletion, logging, local vs external processing |
| [REPRODUCIBILITY](docs/research/REPRODUCIBILITY.md) | Exact commands and environment |
| [LIMITATIONS](docs/research/LIMITATIONS.md) | What the results do and do not show |

## Testing

All tests run without any external services (in-memory SQLite, mocked storage and Celery):

```bash
pip install -e ".[dev]"
pytest                           # 255 tests
pytest --cov=core                # with coverage report
```

## RAG and Ollama

See [docs/rag.md](docs/rag.md) for architecture, environment configuration,
API examples, model setup and security limitations. The original 52-item keyword benchmark
(`evaluation/benchmark_models.py`) is kept for history; the evidence-grounded benchmark is in
[docs/research/RAG_BENCHMARK.md](docs/research/RAG_BENCHMARK.md).

```bash
ollama pull qwen2.5:1.5b
ollama pull llama3.2:3b
ollama pull phi3:mini
python evaluation/benchmark_models.py --limit 5
```

## Documentation

| | |
|--|--|
| [Setup Guide](docs/setup.md) | **Complete deployment guide in English** — Starting from a clean Ubuntu machine: hardware, OS, Docker, GPU setup, first-meeting workflow, troubleshooting, and backups |
| [User Guide](docs/user_guide.md) | For end users: Web UI workflow, hotwords, and common questions |
| [Usage Guide](docs/usage.md) | CLI commands, REST API examples with curl |
| [Development Guide](docs/development.md) | Dev setup, project structure, adding features |
| [Architecture](docs/architecture.md) | Design decisions, data flow, abstraction layers, upgrade paths |

## License

MIT
