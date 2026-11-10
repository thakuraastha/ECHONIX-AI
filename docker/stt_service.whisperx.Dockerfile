# syntax=docker/dockerfile:1.6
#
# stt_service orchestrator (WhisperX backend mode).
#
# This image does NOT contain whisperx itself — it's a thin FastAPI wrapper that
# talks to the host Docker daemon (via /var/run/docker.sock mounted in) and spawns
# one `whisperx-cli:local` container per /transcribe request.
#
# Build the actual whisperx-cli image separately:
#   docker compose --profile whisperx-build build whisperx_cli
#
FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN pip install \
        fastapi \
        "uvicorn[standard]" \
        python-multipart \
        pydantic \
        pydantic-settings \
        python-dotenv \
        httpx

COPY core/ ./core/
COPY services/stt_service/ ./services/stt_service/

EXPOSE 8080

CMD ["python", "-m", "uvicorn", "services.stt_service.main:app", "--host", "0.0.0.0", "--port", "8080"]
