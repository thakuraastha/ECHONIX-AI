from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from core.config import settings
from core.database import init_db_async, run_migrations_async
import hmac

from fastapi.responses import JSONResponse

from services.gateway.routers import meetings, tasks, prompts, documents, rag, pipeline


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db_async()
    await run_migrations_async()
    yield


app = FastAPI(
    title="ECHONIX AI API",
    version="0.1.0",
    description="ECHONIX AI meeting intelligence REST API",
    lifespan=lifespan,
)

# Serve local storage files at /storage/{key}
_storage_dir = Path(settings.local_storage_path)
_storage_dir.mkdir(parents=True, exist_ok=True)
app.mount("/storage", StaticFiles(directory=str(_storage_dir)), name="local-storage")
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)


_PUBLIC_PATHS = ("/health",)
_PUBLIC_PREFIXES = ("/static/",)


@app.middleware("http")
async def require_api_key(request, call_next):
    """Optional shared-secret auth.  When API_KEY is set, every API call and every
    stored file (recordings, transcripts) requires it; only the UI shell is public."""
    path = request.url.path
    if settings.api_key and request.method != "OPTIONS" and path != "/" and path not in _PUBLIC_PATHS \
            and not path.startswith(_PUBLIC_PREFIXES):
        supplied = request.headers.get("x-api-key") or ""
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            supplied = supplied or auth[7:]
        if not hmac.compare_digest(supplied.encode(), settings.api_key.encode()):
            return JSONResponse({"detail": "Missing or invalid API key"}, status_code=401)
    return await call_next(request)


@app.middleware("http")
async def disable_frontend_cache(request, call_next):
    """Keep the browser from reusing stale frontend language or UI assets."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
        response.headers["Pragma"] = "no-cache"
    elif request.url.path.startswith(("/storage/", "/api/meetings/")):
        response.headers["Cache-Control"] = "private, no-store"
    return response

app.include_router(meetings.router, prefix="/meetings", tags=["meetings"])
app.include_router(tasks.router, prefix="/tasks", tags=["tasks"])
app.include_router(prompts.router, prefix="/prompts", tags=["prompts"])
app.include_router(documents.router, prefix="/documents", tags=["documents"])
app.include_router(rag.router, prefix="/api/rag", tags=["rag"])
app.include_router(pipeline.router, prefix="/api", tags=["pipeline"])


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/info")
def info():
    return {
        "stt_backend": settings.stt_backend,
        "stt_model": settings.stt_model,
        "stt_service_url": settings.stt_service_url,
        "stt_initial_prompt": settings.stt_initial_prompt,
        "stt_hotwords": settings.stt_hotwords,
        "llm_model": settings.llm_model,
        "llm_base_url": settings.llm_base_url,
        "auth_required": bool(settings.api_key),
        "rag": {
            "embedding_model": settings.embedding_model,
            "models": [settings.model_simple, settings.model_medium, settings.model_complex],
            "grounding_enabled": settings.enable_grounding,
            "guardrails_enabled": settings.enable_guardrails,
        },
    }


@app.get("/probe/stt")
async def probe_stt(url: str = Query(...)):
    """Proxy-probe the STT service health endpoint to avoid CORS issues."""
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.get(f"{url.rstrip('/')}/health")
        if r.status_code == 200:
            return {"ok": True, "detail": "reachable"}
        return {"ok": False, "detail": f"HTTP {r.status_code}"}
    except Exception as e:
        return {"ok": False, "detail": str(e)}


@app.get("/probe/llm")
async def probe_llm(url: str = Query(...), api_key: Optional[str] = Query(None)):
    """Probe LLM server via GET /v1/models. Returns available model IDs on success."""
    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    # Normalize: strip trailing /v1 so we always append /v1/models once
    base = url.rstrip('/')
    if base.endswith('/v1'):
        base = base[:-3]
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.get(base + "/v1/models", headers=headers)
        if r.status_code == 200:
            body = r.json()
            models = [m["id"] for m in body.get("data", [])]
            return {"ok": True, "detail": "reachable", "models": models}
        return {"ok": False, "detail": f"HTTP {r.status_code}", "models": []}
    except Exception as e:
        return {"ok": False, "detail": str(e), "models": []}


@app.get("/")
def serve_frontend():
    return FileResponse(Path(__file__).parent / "static" / "index.html")
