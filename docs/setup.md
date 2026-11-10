# Setup Guide

This guide covers a production-style Docker deployment and a lightweight local development setup for ECHONIX AI.

## 1. Requirements

Recommended single-machine configuration:

- Ubuntu 22.04 or newer
- 8 CPU cores and 16 GB RAM
- 30 GB of free disk space
- NVIDIA GPU with at least 8 GB VRAM for fast speech recognition
- Docker Engine with the Docker Compose plugin
- NVIDIA Container Toolkit when using a GPU in Docker
- Internet access for the initial image and model downloads

The LLM may be OpenAI-compatible, Anthropic through LiteLLM, Ollama, or vLLM. A local model usually needs additional GPU memory.

## 2. Install system dependencies

### Git

```bash
sudo apt update
sudo apt install -y git
```

### Docker Engine and Compose

Follow Docker's official Ubuntu installation instructions, then verify:

```bash
docker --version
docker compose version
docker run --rm hello-world
```

Add your user to the Docker group if you want to run Docker without `sudo`:

```bash
sudo usermod -aG docker "$USER"
```

Sign out and back in before testing again.

### NVIDIA support

Install a compatible NVIDIA driver and verify it with:

```bash
nvidia-smi
```

Install NVIDIA Container Toolkit, configure the Docker runtime, restart Docker, and verify GPU access:

```bash
docker run --rm --gpus all nvidia/cuda:12.3.2-base-ubuntu22.04 nvidia-smi
```

If this fails, resolve GPU container access before starting the speech-recognition service.

## 3. Obtain and configure the project

```bash
git clone <repository-url> ECHONIX-AI
cd ECHONIX-AI
cp .env.example .env
mkdir -p data/storage/audio data/chromadb
```

Edit `.env` and select an LLM configuration.

### OpenAI-compatible provider

```dotenv
LLM_MODEL=gpt-4o
LLM_API_KEY=your-key
LLM_BASE_URL=https://api.openai.com/v1
```

### Anthropic through LiteLLM

```dotenv
LLM_MODEL=anthropic/claude-sonnet-4-5
LLM_API_KEY=your-key
```

### Local Ollama

Install Ollama on the host, download a model, and expose it to Docker:

```bash
ollama pull qwen3:4b
OLLAMA_HOST=0.0.0.0:11434 ollama serve
```

Then configure:

```dotenv
LLM_MODEL=ollama/qwen3:4b
LLM_API_KEY=ollama
LLM_BASE_URL=http://host.docker.internal:11434/v1
```

Verify that Ollama listens beyond loopback before connecting from a container.

### Speech recognition

Typical GPU settings:

```dotenv
STT_BACKEND=faster_whisper
STT_MODEL=large-v3
STT_DEVICE=cuda
STT_COMPUTE_TYPE=float16
```

For CPU-only testing, use a smaller model and an appropriate compute type such as `int8`.

## 4. Start the Docker stack

```bash
docker compose up -d --build
docker compose ps
```

The first start can take several minutes while images and models are downloaded. Follow logs with:

```bash
docker compose logs -f gateway
docker compose logs -f stt_service
docker compose logs -f task_worker_stt
```

Open `http://localhost:8000` when all required services are healthy.

## 5. Local development setup

For a small local setup without Docker:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
uvicorn services.gateway.main:app --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765`.

Run tests with:

```bash
pytest -q
```

## 6. Verify the complete flow

1. Open **Settings** and test the configured STT and LLM endpoints.
2. Create an English meeting.
3. Upload a short one-to-three-minute recording, or paste a transcript.
4. Wait for transcription to complete.
5. Correct the transcript if needed.
6. Generate a summary with an English built-in prompt.
7. Download the Markdown result.
8. Index the meeting in RAG Chat and ask a question that can be verified from the transcript.

## 7. Common operations

### Recreate containers after changing `.env`

```bash
docker compose up -d --force-recreate
```

`docker compose restart` does not reload environment variables.

### View worker failures

```bash
docker compose logs --tail=200 task_worker_stt
docker compose logs --tail=200 task_worker_llm
```

### Stop services

```bash
docker compose down
```

### Remove all local Docker data

This is destructive and removes application state stored in Docker volumes:

```bash
docker compose down -v
```

Delete the project `data/` directory only when you intentionally want to remove the local database, indexes, and uploaded audio.

## 8. Troubleshooting

### `stt_service` remains unhealthy

- Confirm that `nvidia-smi` works on the host.
- Confirm that the CUDA test container can access the GPU.
- Inspect `stt_service` logs for model-download or out-of-memory errors.
- Use a smaller STT model if GPU memory is insufficient.

### A transcription remains pending

- Check the STT worker logs.
- Confirm Redis is reachable.
- Confirm `stt_service` is healthy.
- Restart only the failed worker after correcting the cause.

### A summary task fails

- Test the LLM URL in Settings.
- Check the API key and model name.
- For a host-local service, verify that containers can resolve and reach `host.docker.internal`.

### Disk usage is high

Uploaded audio under `data/storage/audio/` and model caches are usually the largest consumers. Delete obsolete meetings through the UI so related records are removed consistently.

### Speech recognition is slow

Confirm GPU utilization during a transcription. If the GPU is idle, review the Docker GPU runtime. A smaller model improves speed with a possible accuracy tradeoff.

## 9. Data and backup

Persistent project data is stored under `data/`, including the SQLite database, Chroma index, generated artifacts, and uploaded audio.

Create a simple backup while writes are paused:

```bash
tar -czf echonix-ai-backup-$(date +%F).tar.gz data/
```

To restore, stop the services, replace `data/` with the backup contents, and start the stack again.

For API and CLI examples, see [Usage Guide](usage.md). For component details, see [Architecture](architecture.md).
