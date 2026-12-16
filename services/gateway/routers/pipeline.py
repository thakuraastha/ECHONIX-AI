"""Reliable recording pipeline API.

* Resumable, checksum-verified uploads (``/api/uploads``)
* Idempotent job submission with persistent stage state (``/api/meetings/{id}/jobs``)
* Immutable transcript versions, correction history and diffs
* User-asserted speaker names (stored as a new ``human`` version, never inferred)
* Verified action items and decisions
* Authenticated audio access for "listen to the evidence"
"""
from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.jobs.runner import idempotency_key
from core.models.action_item import ActionItemRecord
from core.models.job import JOB_QUEUED, STAGE_PENDING, TERMINAL, ProcessingJob
from core.models.meeting import Meeting
from core.models.transcript import Transcript
from core.transcript.schema import STAGE_HUMAN, Edit, TranscriptVersion
from core.transcript.store import TranscriptStore
from services.gateway.dependencies import get_db, get_storage
from services.task_worker.celery_app import celery_app

router = APIRouter()

AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".webm", ".mp4", ".aac", ".opus"}
PIPELINE_STAGES = ["ingest", "stt", "dictionary", "llm_correction", "index", "summary", "actions"]


# ── Resumable uploads ──────────────────────────────────────────────────────
class UploadInit(BaseModel):
    meeting_id: uuid.UUID
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def _upload_keys(upload_id: str) -> tuple[str, str]:
    return f"uploads/{upload_id}/meta.json", f"uploads/{upload_id}/data.part"


def _read_meta(storage, upload_id: str) -> dict:
    meta_key, _ = _upload_keys(upload_id)
    if not storage.exists(meta_key):
        raise HTTPException(404, "Upload session not found")
    return json.loads(storage.download(meta_key))


@router.post("/uploads", status_code=201)
async def create_upload(payload: UploadInit, db: AsyncSession = Depends(get_db), storage=Depends(get_storage)):
    if not await db.get(Meeting, payload.meeting_id):
        raise HTTPException(404, "Meeting not found")
    suffix = Path(payload.filename).suffix.lower()
    if suffix not in AUDIO_EXTENSIONS:
        raise HTTPException(415, f"Unsupported audio type {suffix or '(none)'}")
    if payload.size > settings.upload_max_mb * 1024 * 1024:
        raise HTTPException(413, f"Recording exceeds {settings.upload_max_mb} MB")
    upload_id = uuid.uuid4().hex
    meta_key, _ = _upload_keys(upload_id)
    meta = {"upload_id": upload_id, "meeting_id": str(payload.meeting_id), "filename": Path(payload.filename).name,
            "size": payload.size, "sha256": payload.sha256, "complete": False}
    storage.upload(meta_key, json.dumps(meta).encode(), "application/json")
    return {"upload_id": upload_id, "offset": 0, "chunk_max_bytes": settings.upload_chunk_max_mb * 1024 * 1024}


@router.get("/uploads/{upload_id}")
async def upload_status(upload_id: str, storage=Depends(get_storage)):
    meta = _read_meta(storage, upload_id)
    _, data_key = _upload_keys(upload_id)
    return {**meta, "offset": storage.size(data_key)}


@router.put("/uploads/{upload_id}")
async def upload_chunk(upload_id: str, offset: int, request: Request, storage=Depends(get_storage)):
    """Append one chunk.  ``offset`` must equal the bytes already received, so a
    client that lost its connection asks ``GET /uploads/{id}`` and resumes there."""
    meta = _read_meta(storage, upload_id)
    if meta["complete"]:
        raise HTTPException(409, "Upload already completed")
    _, data_key = _upload_keys(upload_id)
    current = storage.size(data_key)
    if offset != current:
        raise HTTPException(409, detail={"message": "offset mismatch; resume from offset", "offset": current})
    chunk = await request.body()
    if len(chunk) > settings.upload_chunk_max_mb * 1024 * 1024:
        raise HTTPException(413, "Chunk too large")
    if current + len(chunk) > meta["size"]:
        raise HTTPException(400, "Chunk exceeds declared upload size")
    new_size = storage.append(data_key, chunk)
    return {"offset": new_size, "complete": new_size == meta["size"]}


@router.post("/uploads/{upload_id}/complete")
async def complete_upload(upload_id: str, db: AsyncSession = Depends(get_db), storage=Depends(get_storage)):
    meta = _read_meta(storage, upload_id)
    meta_key, data_key = _upload_keys(upload_id)
    if meta["complete"]:
        return {"audio_ref": meta["audio_ref"], "sha256": meta["sha256"], "already_completed": True}
    if storage.size(data_key) != meta["size"]:
        raise HTTPException(409, detail={"message": "upload incomplete", "offset": storage.size(data_key)})
    data = storage.download(data_key)
    digest = hashlib.sha256(data).hexdigest()
    if digest != meta["sha256"]:
        storage.delete(data_key)
        raise HTTPException(422, "Checksum mismatch; the upload was discarded, please upload again")
    suffix = Path(meta["filename"]).suffix.lower()
    audio_ref = f"meetings/{meta['meeting_id']}/audio/{digest[:16]}{suffix}"   # content-addressed: no duplicates
    if not storage.exists(audio_ref):
        storage.upload(audio_ref, data, "application/octet-stream")
    storage.delete(data_key)
    meta.update({"complete": True, "audio_ref": audio_ref})
    storage.upload(meta_key, json.dumps(meta).encode(), "application/json")
    return {"audio_ref": audio_ref, "sha256": digest, "already_completed": False}


# ── Jobs ───────────────────────────────────────────────────────────────────
class JobConfig(BaseModel):
    language: str = "en"
    diarize: bool = settings.diarization_enabled
    llm_correction: bool = False
    llm_guard: bool = settings.llm_correction_guard
    summary: bool = False
    scene: str = "general"
    actions: bool = True
    llm_actions: bool = False
    index: bool = True
    terms: dict[str, str] = {}
    dictionary_key: Optional[str] = None
    hotwords: Optional[list[str]] = None
    initial_prompt: Optional[str] = None


class JobSubmit(BaseModel):
    audio_ref: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    config: JobConfig = JobConfig()


def _dispatch(job_id: str) -> None:
    celery_app.send_task("services.task_worker.tasks.pipeline.run_job", args=[job_id], queue="stt")


@router.post("/meetings/{meeting_id}/jobs")
async def submit_job(meeting_id: uuid.UUID, payload: JobSubmit, response: Response,
                     db: AsyncSession = Depends(get_db), storage=Depends(get_storage)):
    if not await db.get(Meeting, meeting_id):
        raise HTTPException(404, "Meeting not found")
    if not payload.audio_ref.startswith(f"meetings/{meeting_id}/audio/") or not storage.exists(payload.audio_ref):
        raise HTTPException(404, "Audio not found for this meeting")
    config = payload.config.model_dump()
    config["audio_sha256"] = payload.sha256
    key = idempotency_key(str(meeting_id), payload.sha256, config)
    existing = (await db.execute(select(ProcessingJob).where(ProcessingJob.idempotency_key == key))).scalar_one_or_none()
    if existing:
        existing.submissions = (existing.submissions or 1) + 1
        await db.commit()
        await db.refresh(existing)
        response.status_code = 200
        return {**existing.to_dict(), "duplicate_submission": True}
    transcript_id = uuid.uuid4()
    db.add(Transcript(id=transcript_id, meeting_id=meeting_id, audio_ref=payload.audio_ref,
                      language=payload.config.language))
    job = ProcessingJob(meeting_id=meeting_id, transcript_id=transcript_id, idempotency_key=key, status=JOB_QUEUED,
                        audio_ref=payload.audio_ref, audio_sha256=payload.sha256)
    job.config = config
    job.stages = {name: {"status": STAGE_PENDING, "attempts": 0} for name in PIPELINE_STAGES}
    db.add(job)
    await db.commit()
    await db.refresh(job)
    _dispatch(str(job.id))
    response.status_code = 202
    return {**job.to_dict(), "duplicate_submission": False}


@router.get("/meetings/{meeting_id}/jobs")
async def list_jobs(meeting_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(ProcessingJob).where(ProcessingJob.meeting_id == meeting_id)
                             .order_by(ProcessingJob.created_at.desc()))).scalars().all()
    return [r.to_dict() for r in rows]


@router.get("/jobs/{job_id}")
async def get_job(job_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    job = await db.get(ProcessingJob, job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job.to_dict()


@router.post("/jobs/{job_id}/resume", status_code=202)
async def resume_job(job_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """Retry failed stages of a failed/partial job; completed stages are kept."""
    job = await db.get(ProcessingJob, job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if job.status not in TERMINAL or job.status == "succeeded":
        raise HTTPException(409, f"Job is {job.status}; only failed or partial jobs can be resumed")
    stages = job.stages
    reset = [name for name, s in stages.items() if s.get("status") == "failed"]
    for name in reset:
        stages[name] = {"status": STAGE_PENDING, "attempts": 0, "previous_error": stages[name].get("error")}
    job.stages, job.status, job.error, job.error_stage = stages, JOB_QUEUED, None, None
    await db.commit()
    await db.refresh(job)
    _dispatch(str(job.id))
    return {**job.to_dict(), "reset_stages": reset}


# ── Transcript versions ───────────────────────────────────────────────────
async def _transcript(db: AsyncSession, meeting_id: uuid.UUID, transcript_id: Optional[uuid.UUID]) -> Transcript:
    q = select(Transcript).where(Transcript.meeting_id == meeting_id)
    if transcript_id:
        q = q.where(Transcript.id == transcript_id)
    row = (await db.execute(q.order_by(Transcript.created_at.desc()))).scalars().first()
    if not row:
        raise HTTPException(404, "Transcript not found")
    return row


@router.get("/meetings/{meeting_id}/transcript-versions")
async def list_versions(meeting_id: uuid.UUID, transcript_id: Optional[uuid.UUID] = None,
                        db: AsyncSession = Depends(get_db), storage=Depends(get_storage)):
    t = await _transcript(db, meeting_id, transcript_id)
    return TranscriptStore(storage).manifest(str(meeting_id), str(t.id))


@router.get("/meetings/{meeting_id}/transcript-versions/{version}")
async def get_version(meeting_id: uuid.UUID, version: int, transcript_id: Optional[uuid.UUID] = None,
                      db: AsyncSession = Depends(get_db), storage=Depends(get_storage)):
    t = await _transcript(db, meeting_id, transcript_id)
    loaded = TranscriptStore(storage).load(str(meeting_id), str(t.id), version=version)
    if not loaded:
        raise HTTPException(404, "Version not found")
    return {**loaded.to_dict(), "transcript_id": str(t.id)}


@router.get("/meetings/{meeting_id}/transcript-diff")
async def diff_versions(meeting_id: uuid.UUID, base: int = 1, target: Optional[int] = None,
                        transcript_id: Optional[uuid.UUID] = None,
                        db: AsyncSession = Depends(get_db), storage=Depends(get_storage)):
    t = await _transcript(db, meeting_id, transcript_id)
    store = TranscriptStore(storage)
    a = store.load(str(meeting_id), str(t.id), version=base)
    b = store.load(str(meeting_id), str(t.id), version=target) if target else store.latest(str(meeting_id), str(t.id))
    if not a or not b:
        raise HTTPException(404, "Version not found")
    changes = []
    for sa, sb in zip(a.segments, b.segments):
        if sa.text != sb.text or sa.display_speaker != sb.display_speaker:
            changes.append({"segment_id": sa.id, "start": sa.start, "end": sa.end, "before": sa.text, "after": sb.text,
                            "speaker_before": sa.display_speaker, "speaker_after": sb.display_speaker})
    rejected = []
    for v in range(base + 1, b.version + 1):
        step = store.load(str(meeting_id), str(t.id), version=v)
        if step:
            rejected += [{**e.to_dict(), "version": v} for e in step.edits if not e.accepted]
    return {"base": a.version_id, "target": b.version_id, "changed_segments": changes, "rejected_edits": rejected}


class SpeakerNames(BaseModel):
    names: dict[str, str] = Field(description="diarization label -> person name, e.g. {'SPEAKER_00': 'Priya'}")


@router.post("/meetings/{meeting_id}/speakers", status_code=201)
async def assign_speakers(meeting_id: uuid.UUID, payload: SpeakerNames, transcript_id: Optional[uuid.UUID] = None,
                          db: AsyncSession = Depends(get_db), storage=Depends(get_storage)):
    """Record a person's assertion of who a speaker label is, as a new immutable version."""
    t = await _transcript(db, meeting_id, transcript_id)
    store = TranscriptStore(storage)
    latest = store.latest(str(meeting_id), str(t.id))
    if not latest:
        raise HTTPException(404, "No transcript version yet")
    segments, edits = [], []
    for seg in latest.segments:
        new = TranscriptVersion.from_dict({"recording_id": "x", "version": 0, "stage": "x",
                                           "segments": [seg.to_dict()]}).segments[0]
        name = payload.names.get(seg.speaker)
        if name and name.strip() and name != seg.speaker_name:
            new.speaker_name, new.speaker_source = name.strip(), "user"
            edits.append(Edit(seg.id, STAGE_HUMAN, seg.display_speaker, name.strip(), "speaker_assignment"))
        segments.append(new)
    if not edits:
        return {"version": latest.version_id, "changed": 0}
    version = latest.derive(STAGE_HUMAN, segments, edits, producer={"speaker_names": payload.names})
    await run_in_threadpool(store.save, str(meeting_id), str(t.id), version)
    return {"version": version.version_id, "changed": len(edits)}


# ── Action items & audio ──────────────────────────────────────────────────
@router.get("/meetings/{meeting_id}/action-items")
async def list_action_items(meeting_id: uuid.UUID, db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    rows = (await db.execute(select(ActionItemRecord).where(ActionItemRecord.meeting_id == meeting_id)
                             .order_by(ActionItemRecord.start_time))).scalars().all()
    return [r.to_dict() for r in rows]


@router.get("/meetings/{meeting_id}/audio")
async def meeting_audio(meeting_id: uuid.UUID, db: AsyncSession = Depends(get_db), storage=Depends(get_storage)):
    """Serve the original recording (Range requests supported) so users can play the cited span."""
    t = await _transcript(db, meeting_id, None)
    if not t.audio_ref or not storage.exists(t.audio_ref):
        raise HTTPException(404, "No audio for this meeting")
    if hasattr(storage, "local_path"):
        return FileResponse(storage.local_path(t.audio_ref), headers={"Cache-Control": "private, no-store"})
    return Response(storage.download(t.audio_ref), media_type="application/octet-stream")


@router.get("/privacy/processing")
async def processing_locality():
    """Which components keep data on this deployment and which may send it elsewhere."""
    def where(url: str) -> str:
        if not url:
            return "provider default (external unless a local provider is configured)"
        host = url.split("//")[-1].split("/")[0].split(":")[0]
        local = host in {"localhost", "127.0.0.1", "host.docker.internal", "ollama", "stt_service", "llm"} \
            or host.endswith(".local") or host.startswith(("10.", "192.168.", "172."))
        return "local/private network" if local else f"external host {host}"
    llm_external = not settings.llm_base_url and not settings.llm_model.startswith(("ollama/",))
    return {
        "speech_to_text": {"component": settings.stt_backend, "location": where(settings.stt_service_url)},
        "diarization": {"component": "local spectral clustering", "location": "in worker process"},
        "embeddings": {"component": settings.embedding_model, "location": "in process (sentence-transformers)"},
        "vector_store": {"component": "ChromaDB", "location": settings.chroma_path},
        "rag_answering": {"component": "Ollama", "location": where(settings.ollama_base_url)},
        "correction_summary_llm": {"component": settings.llm_model,
                                   "location": "EXTERNAL provider API" if llm_external else where(settings.llm_base_url)},
        "auth_required": bool(settings.api_key),
        "retention_days": settings.retention_days or None,
    }
