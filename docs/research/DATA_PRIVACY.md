# Data privacy and operational safeguards

## Access control

- **API key.** Set `API_KEY` to require `X-API-Key: <key>` (or `Authorization: Bearer <key>`) on every API call **and** every stored file under `/storage`. Only `/`, `/static/*` and `/health` stay public. Comparison is constant-time. The web UI stores the key in the browser (Settings → Access & privacy) and fetches audio with the header, so recordings are never exposed through unauthenticated URLs.
- **CORS.** `CORS_ORIGINS` (comma-separated) replaces the previous hard-coded `*`. Restrict it in production.
- **Caching.** Responses under `/storage/` and `/api/meetings/` carry `Cache-Control: private, no-store`.
- **Scope.** This is a single shared secret, not per-user authorisation. Multi-user deployments need an identity provider and per-meeting ACLs; see [LIMITATIONS.md](LIMITATIONS.md).

## Storage layout

| Data | Location |
|---|---|
| Original audio | `meetings/{meeting}/audio/{sha256-prefix}.{ext}` (content-addressed) |
| Transcript versions + correction history | `meetings/{meeting}/transcripts/{transcript}/v{n}_{stage}.json`, `manifest.json` |
| Summaries | `meetings/{meeting}/summaries/{id}.md` (+ row in `summaries`) |
| Action items, jobs | SQLite / PostgreSQL tables `action_items`, `processing_jobs` |
| Embeddings + chunk text | Chroma at `CHROMA_PATH` |
| In-progress uploads | `uploads/{id}/` |
| Worker scratch | `$TMPDIR/echonix-jobs/{job}/…`, removed after each attempt and on recovery |

## Retention and deletion

- **Delete a meeting** (`DELETE /meetings/{id}`): removes the audio, every transcript version and correction history, summaries, jobs, action items, legacy text files, and the meeting's vector-index entries. Covered by `tests/test_api_pipeline.py::test_delete_meeting_removes_all_derived_data`.
- **Retention policy**: set `RETENTION_DAYS`, then run `echonix-ai purge` (dry run, lists ids only) and `echonix-ai purge --execute`. It deletes meetings older than the window with everything derived from them, plus upload sessions abandoned for more than 24 hours. Covered by `tests/test_retention.py`. Schedule it with cron or Celery beat; nothing runs automatically.
- Deleted files are unlinked; secure erasure depends on the underlying disk/volume.

## Logging

- New code logs ids and states only (`job … finished with status=…`), never transcript text, quotes, titles or speaker names. The `purge` command prints meeting ids, not titles.
- Job `error` fields store exception messages. A provider error could echo part of a prompt, so treat the database as containing transcript-derived data.
- Uvicorn access logs contain URL paths (meeting ids), not bodies.

## Which components are local and which send data out

`GET /api/privacy/processing` reports this for the running configuration, and the UI shows it.

| Component | Default | Sends recording/transcript data off the host? |
|---|---|---|
| Speech-to-text (faster-whisper / WhisperX) | `stt_service` container or in-process | No |
| Diarization (`core/stt/diarization.py`) | In-process | No |
| Embeddings (`all-MiniLM-L6-v2`) | In-process | No. Model files come from the Hugging Face Hub on first use; set `HF_HUB_OFFLINE=1` after download to stop update checks. |
| Vector store (Chroma) | Local disk | No |
| RAG answers (Ollama) | `OLLAMA_BASE_URL` | No when Ollama is local |
| Correction / summary LLM (LiteLLM) | `LLM_MODEL` + `LLM_BASE_URL` | **Yes** when pointed at a cloud provider (OpenAI, Anthropic, Gemini…): transcript segments and summaries are sent to that provider. |
| Web UI | Browser | Loads fonts from Google Fonts and the Markdown parser from jsDelivr (requests reveal the user's IP to those CDNs; no meeting data is sent). Self-host both for air-gapped use. |

## Evaluation data

The evaluation recordings contain no real person. Scripts are written for this project, voices are synthetic (macOS system TTS), and people, companies and figures are fictional. Audio is regenerated locally and is not committed. See [TRANSCRIPTION_EVALUATION.md](TRANSCRIPTION_EVALUATION.md#dataset).
