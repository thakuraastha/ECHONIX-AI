import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.models.meeting import Meeting
from core.models.transcript import Transcript
from core.rag.document_loader import SUPPORTED_EXTENSIONS, load_document
from core.rag.indexing import index_transcript
from core.rag.schemas import SourceDocument
from services.gateway.dependencies import get_db, get_rag, get_storage

router = APIRouter()
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=settings.rag_max_question_chars)
    meeting_ids: list[uuid.UUID] = []
    model: str = "auto"
    top_k: int = Field(default=settings.final_top_k, ge=1, le=20)

    @field_validator("meeting_ids")
    @classmethod
    def unique_meetings(cls, values):
        return list(dict.fromkeys(values))


class ReindexResponse(BaseModel):
    meeting_id: uuid.UUID
    chunks_indexed: int


async def _authorized_meetings(db: AsyncSession, meeting_ids: list[uuid.UUID]) -> list[Meeting]:
    if not meeting_ids:
        return []
    found = (await db.execute(select(Meeting).where(Meeting.id.in_(meeting_ids)))).scalars().all()
    if len(found) != len(meeting_ids):
        raise HTTPException(status_code=404, detail="One or more meetings were not found")
    return found


@router.post("/ask")
async def ask(payload: AskRequest, db: AsyncSession = Depends(get_db), rag=Depends(get_rag)):
    await _authorized_meetings(db, payload.meeting_ids)
    try:
        return await run_in_threadpool(
            rag.ask,
            payload.question,
            [str(value) for value in payload.meeting_ids] or None,
            payload.model,
            payload.top_k,
            "default",
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/meetings/{meeting_id}/index", response_model=ReindexResponse)
async def reindex_meeting(
    meeting_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    storage=Depends(get_storage),
    rag=Depends(get_rag),
):
    meeting = await db.get(Meeting, meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")
    transcript = (await db.execute(
        select(Transcript).where(Transcript.meeting_id == meeting_id).order_by(Transcript.created_at.desc())
    )).scalars().first()
    if not transcript or not (transcript.corrected_ref or transcript.raw_ref):
        raise HTTPException(status_code=404, detail="No transcript is available to index")
    try:
        count = await run_in_threadpool(index_transcript, transcript, meeting, storage, rag)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Indexing failed: {exc}") from exc
    return ReindexResponse(meeting_id=meeting_id, chunks_indexed=count)


@router.get("/chunks")
async def inspect_chunks(
    meeting_id: Optional[uuid.UUID] = None,
    limit: int = 100,
    rag=Depends(get_rag),
):
    return {"chunks": await run_in_threadpool(rag.vector_store.inspect, str(meeting_id) if meeting_id else None, min(limit, 500))}


@router.post("/documents", status_code=201)
async def upload_document(
    document: UploadFile = File(...),
    meeting_id: Optional[uuid.UUID] = Form(None),
    db: AsyncSession = Depends(get_db),
    storage=Depends(get_storage),
    rag=Depends(get_rag),
):
    safe_name = Path(document.filename or "document").name
    suffix = Path(safe_name).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(status_code=415, detail=f"Supported types: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")
    data = await document.read(settings.rag_max_upload_mb * 1024 * 1024 + 1)
    if len(data) > settings.rag_max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File exceeds {settings.rag_max_upload_mb} MB")
    meeting = None
    if meeting_id:
        meeting = await db.get(Meeting, meeting_id)
        if not meeting:
            raise HTTPException(status_code=404, detail="Meeting not found")
    try:
        text = await run_in_threadpool(load_document, safe_name, data)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not text.strip():
        raise HTTPException(status_code=422, detail="No readable text was found in the document")
    document_id = str(uuid.uuid4())
    storage_key = f"rag/documents/{document_id}/{safe_name}"
    storage.upload(storage_key, data, document.content_type or "application/octet-stream")
    source = SourceDocument(
        document_id=document_id,
        meeting_id=str(meeting_id) if meeting_id else None,
        title=safe_name,
        text=text,
        source_type="supporting_document",
        metadata={
            "storage_ref": storage_key,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "version": 1,
        },
    )
    try:
        count = await run_in_threadpool(rag.index_document, source)
    except Exception as exc:
        storage.delete(storage_key)
        raise HTTPException(status_code=503, detail=f"Indexing failed: {exc}") from exc
    return {"document_id": document_id, "filename": safe_name, "chunks_indexed": count}


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(document_id: str, storage=Depends(get_storage), rag=Depends(get_rag)):
    chunks = await run_in_threadpool(rag.vector_store.inspect, None, 500)
    refs = {c["metadata"].get("storage_ref") for c in chunks if c["metadata"].get("document_id") == document_id}
    await run_in_threadpool(rag.vector_store.delete_document, document_id)
    for ref in refs:
        if ref:
            try:
                storage.delete(ref)
            except Exception:
                pass


@router.get("/suggestions")
async def suggestions(meeting_id: Optional[uuid.UUID] = None, db: AsyncSession = Depends(get_db)):
    if meeting_id and not await db.get(Meeting, meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    return {"suggestions": [
        "What decisions were made?",
        "What action items remain incomplete?",
        "Who was assigned follow-up work?",
        "What changed since the previous meeting?",
        "Which questions were left unresolved?",
    ]}


@router.post("/action-items")
async def action_items(payload: AskRequest, db: AsyncSession = Depends(get_db), rag=Depends(get_rag)):
    await _authorized_meetings(db, payload.meeting_ids)
    try:
        result = await run_in_threadpool(
            rag.ask,
            (
                "Extract action items. For each item give the task, proposed assignee only if explicit, "
                "due date only if explicit, priority, and source citation. Return JSON only."
            ),
            [str(value) for value in payload.meeting_ids] or None,
            payload.model,
            payload.top_k,
            "default",
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    raw = result["answer"].strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.I).strip()
    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        items = []
    return {
        "items": items if isinstance(items, list) else items.get("items", []),
        "meta": result,
        "deprecated": "Unverified free-form extraction. Use GET /api/meetings/{id}/action-items for "
                      "evidence-verified items.",
    }


@router.get("/benchmarks")
async def benchmark_results():
    """Return only measured reports; a missing report is reported as missing, never filled in."""
    reports = _PROJECT_ROOT / "evaluation" / "reports"

    def load(relative: str):
        path = reports / relative
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Benchmark report {relative} is invalid: {exc}") from exc

    legacy = load("benchmark_results.json") or {}
    body = legacy if isinstance(legacy, dict) else {"runs": legacy}
    body.setdefault("runs", [])
    body.setdefault("generated_at", None)
    transcription = load("transcription/transcription_report.json")
    if transcription:
        body["transcription"] = {k: transcription[k] for k in ("generated_at", "stt", "llm", "aggregate", "dictionary")
                                 if k in transcription}
    body["qa"] = load("rag/qa_results.json")
    body["actions"] = load("intelligence/action_items_report.json")
    body["summaries"] = load("intelligence/summary_factuality_report.json")
    return body
