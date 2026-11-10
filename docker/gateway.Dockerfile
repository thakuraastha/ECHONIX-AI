FROM python:3.11-slim

WORKDIR /app

COPY pyproject.toml .
RUN pip install --no-cache-dir \
    fastapi \
    "uvicorn[standard]" \
    python-multipart \
    litellm \
    sqlalchemy \
    aiosqlite \
    pydantic \
    pydantic-settings \
    python-dotenv \
    jinja2 \
    celery \
    redis \
    httpx \
    chromadb==1.5.9 \
    sentence-transformers==5.7.0 \
    langchain-text-splitters==1.1.3 \
    rank-bm25==0.2.2 \
    pypdf==6.19.0 \
    python-docx==1.2.0 \
    psutil==7.2.2

COPY core/ ./core/
COPY services/gateway/ ./services/gateway/

CMD ["uvicorn", "services.gateway.main:app", "--host", "0.0.0.0", "--port", "8000"]
