import asyncio
import tempfile
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from pydantic import BaseModel

from core.stt import create_stt
from core.stt.faster_whisper_client import FasterWhisperSTT
from core.stt.base import BaseSTT, STTResult, TranscriptSegment
from core.exceptions import STTError


# Pool of STT instances — each handles one transcription at a time.
# For faster-whisper, each instance owns a loaded model.
# For whisperx CLI, the same lightweight instance is enqueued N times to act
# as a semaphore over subprocess spawns.
_pool: asyncio.Queue | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _pool
    from core.config import settings
    _pool = asyncio.Queue()
    if (settings.stt_backend or "").lower() == "whisperx":
        stt = create_stt()
        for _ in range(settings.stt_workers):
            await _pool.put(stt)   # same instance, used purely for concurrency gating
    else:
        for _ in range(settings.stt_workers):
            instance = FasterWhisperSTT.from_settings()
            instance._load_model()
            await _pool.put(instance)
    yield


app = FastAPI(title="STT Service", version="0.2.0", lifespan=lifespan)


class SegmentResponse(BaseModel):
    start: float
    end: float
    text: str
    confidence: float


class TranscribeResponse(BaseModel):
    text: str
    segments: list[SegmentResponse]
    language: str
    duration_seconds: float


@app.get("/health")
async def health():
    loaded = _pool is not None and not _pool.empty()
    return {"status": "ok", "model_loaded": loaded}


@app.post("/transcribe", response_model=TranscribeResponse)
async def transcribe(
    audio: UploadFile = File(...),
    language: str = Form(default="en"),
    hotwords: str = Form(default=""),         # comma-separated list
    initial_prompt: str = Form(default=""),
):
    if _pool is None:
        raise HTTPException(status_code=503, detail="STT model not loaded")

    data = await audio.read()
    suffix = os.path.splitext(audio.filename or "audio.mp3")[1] or ".audio"

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(data)
        tmp_path = tmp.name

    hw_list = [w.strip() for w in hotwords.split(",") if w.strip()] if hotwords else None
    prompt = initial_prompt or None

    # Acquire an instance from the pool (waits if all are busy)
    stt: BaseSTT = await _pool.get()
    try:
        result: STTResult = await asyncio.to_thread(
            stt.transcribe, tmp_path, language, hw_list, prompt
        )
    except STTError as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await _pool.put(stt)
        os.unlink(tmp_path)

    return TranscribeResponse(
        text=result.text,
        segments=[
            SegmentResponse(
                start=s.start, end=s.end, text=s.text, confidence=s.confidence
            )
            for s in result.segments
        ],
        language=result.language,
        duration_seconds=result.duration_seconds,
    )
