# Setup Verification Report

This report documents the local verification performed for ECHONIX AI.

## 1. Environment

- Local macOS development host
- Python virtual environment in `.venv`
- FastAPI gateway served by Uvicorn
- SQLite application database
- Chroma vector store for RAG
- Ollama available locally

## 2. Pre-flight checks

The following checks were completed:

- Python environment created and dependencies installed.
- Application modules imported successfully.
- Database tables initialized.
- Static HTML, CSS, and JavaScript served from the gateway.
- Health and information endpoints returned successful responses.

## 3. Local LLM configuration

Ollama was available on the host. Installed models included an embedding model and a Code Llama model. The application's configured generation model must exist in Ollama before LLM-backed summary, correction, aggregation, or RAG answer generation can succeed.

Useful checks:

```bash
ollama list
curl http://127.0.0.1:11434/api/tags
```

When Docker connects to host Ollama, Ollama must listen on an address reachable from containers rather than loopback only.

## 4. End-to-end application checks

The verified local flow included:

1. Start the gateway.
2. Open the web interface.
3. Create or list meetings.
4. Add transcript text.
5. Load prompts, summaries, tasks, aggregations, and settings.
6. Load the RAG workspace and benchmark pages.
7. Confirm that all user-facing interface text and built-in prompts are English.
8. Run the complete automated test suite.

## 5. Observations

- A local generation model is still required for live LLM answers.
- The embedding model must match the RAG configuration.
- Browser cache busting is enabled for static CSS and JavaScript.
- English is the default meeting and transcription language.
- Mandarin Chinese remains an optional input-language selection for multilingual use, but its label is displayed in English.

## 6. Verification commands

```bash
.venv/bin/pytest -q
node --check services/gateway/static/app.js
curl -fsS http://127.0.0.1:8765/health
curl -fsS http://127.0.0.1:8765/info
```

## 7. Result

The local gateway, static frontend, API routes, English prompt templates, and automated tests passed verification. LLM-dependent behavior requires the configured model service and model to be available at runtime.
