# ECHONIX AI RAG integration

## Architecture

ECHONIX AI remains the system of record. The RAG layer is a
framework-independent package under `core/rag/`; FastAPI exposes it at
`/api/rag`, and both transcript-writing API paths and Celery transcription /
correction tasks invoke the same incremental indexer.

```text
Transcript or document
  -> transcript-aware RecursiveCharacterTextSplitter
  -> all-MiniLM-L6-v2 embeddings
  -> persistent Chroma collection
  -> dense search + BM25
  -> reciprocal-rank fusion
  -> complexity classifier and model router
  -> Ollama generation
  -> citation and grounding validation
  -> API response and web chat
```

Chroma data is stored below `CHROMA_PATH`; Docker defaults this to
`/app/data/chromadb`, which is included in the existing `./data:/app/data`
volume. Re-indexing one transcript replaces only that transcript's chunks.
Deleting a meeting removes its chunks.

## Local setup

Install Python 3.11 or 3.12 and the project dependencies:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Install Ollama and download the configured models:

```bash
ollama pull qwen2.5:1.5b
ollama pull llama3.2:3b
ollama pull phi3:mini
ollama serve
```

For a host Ollama server and Dockerized gateway, keep:

```env
OLLAMA_BASE_URL=http://host.docker.internal:11434
```

On Linux, Compose's `extra_hosts` maps `host.docker.internal` to the host
gateway. Native (non-Docker) execution should use `http://localhost:11434`.

Start the existing stack with the selected STT profile:

```bash
docker compose --profile whisperx-build build whisperx_cli
docker compose up -d --build
```

The web interface is at `http://localhost:8000`; RAG endpoints are also shown
at `http://localhost:8000/docs`.

## API

### Ask a grounded question

```bash
curl -X POST http://localhost:8000/api/rag/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"What was decided?","meeting_ids":["MEETING_UUID"],"model":"auto","top_k":5}'
```

`model` accepts `auto`, `qwen`, `llama`, `phi`, or a configured model name.
Token counts are `null` when Ollama does not report them. Similarity and RRF
scores are ranking signals, not probabilities.

Other routes:

- `POST /api/rag/meetings/{meeting_id}/index` re-indexes the latest transcript.
- `GET /api/rag/chunks?meeting_id=...` inspects source chunks and metadata.
- `POST /api/rag/documents` uploads and indexes TXT, MD, PDF, or DOCX.
- `DELETE /api/rag/documents/{document_id}` removes a supporting document.
- `POST /api/rag/action-items` extracts proposed, review-required tasks.
- `GET /api/rag/benchmarks` returns measured results if a run exists.

## Evaluation

The checked-in dataset contains 52 labeled factual, summary, decision, action,
cross-meeting, conflicting-information, out-of-scope, and unanswerable cases.
Run a smoke benchmark or the full eight-configuration comparison:

```bash
python evaluation/benchmark_models.py --limit 5
python evaluation/benchmark_models.py
```

Output is written to `evaluation/reports/benchmark_results.json` and displayed
by the Benchmarks page. The runner never fabricates missing measurements. Its
keyword rubric is deterministic but is not a substitute for the documented
manual ground-truth review.

## Security boundary

Uploaded content is treated as untrusted data. Filenames are reduced to their
basename, file types and sizes are validated, document prompt-injection phrases
are neutralized before generation, and requests are constrained to server-
validated meeting IDs. The original application has no authentication or
workspace membership model, so production-grade multi-user isolation remains
blocked on adding identity and ownership columns to the primary application.
