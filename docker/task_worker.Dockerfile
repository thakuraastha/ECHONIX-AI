FROM python:3.11-slim

WORKDIR /app

# ffmpeg decodes recordings for local speaker diarization (core/stt/diarization.py)
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    litellm \
    sqlalchemy \
    aiosqlite \
    pydantic \
    pydantic-settings \
    python-dotenv \
    celery \
    redis \
    httpx \
    chromadb==1.5.9 \
    sentence-transformers==5.7.0 \
    langchain-text-splitters==1.1.3 \
    rank-bm25==0.2.2 \
    pypdf==6.19.0 \
    python-docx==1.2.0 \
    psutil==7.2.2 \
    "yt-dlp[default]"

COPY core/ ./core/
COPY services/task_worker/ ./services/task_worker/

CMD ["sh", "-c", "celery -A services.task_worker.celery_app worker -Q ${CELERY_QUEUES:-llm} --concurrency=${CELERY_CONCURRENCY:-1} --loglevel=info"]
