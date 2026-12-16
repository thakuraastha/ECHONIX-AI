"""Concrete pipeline stages: ingest → stt(+diarize) → dictionary → llm → index → summary → actions.

Every stage is safe to re-run: outputs are written to deterministic keys,
transcript versions are immutable and re-saving identical content is a no-op,
and database rows use deterministic ids, so a retried or resumed stage updates
in place instead of duplicating.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Optional

from core.correction.dictionary import CorrectionDictionary
from core.correction.segment_corrector import SegmentCorrector
from core.jobs.runner import JobContext, PermanentError, StageSpec, TransientError
from core.transcript.schema import STAGE_DICTIONARY, STAGE_LLM, STAGE_RAW, TranscriptVersion, segments_from_stt
from core.transcript.store import TranscriptStore

logger = logging.getLogger(__name__)


@dataclass
class PipelineServices:
    session_factory: Any
    storage: Any
    stt_factory: Callable[[], Any]
    llm_factory: Optional[Callable[[], Any]] = None
    rag_factory: Optional[Callable[[], Any]] = None
    diarize: Optional[Callable[[str, list[tuple[float, float]]], list[str]]] = None


def _store(services: PipelineServices) -> TranscriptStore:
    return TranscriptStore(services.storage)


def _latest(services: PipelineServices, ctx: JobContext) -> TranscriptVersion:
    version = _store(services).latest(ctx.meeting_id, ctx.transcript_id)
    if version is None:
        raise PermanentError("no transcript version exists yet")
    return version


def _dictionary(services: PipelineServices, config: dict) -> CorrectionDictionary:
    dictionary = CorrectionDictionary()
    key = config.get("dictionary_key")
    if key and services.storage.exists(key):
        data = json.loads(services.storage.download(key)) if key.endswith(".json") else None
        if data is None:
            import csv
            import io
            for row in csv.DictReader(io.StringIO(services.storage.download(key).decode("utf-8-sig"))):
                if row.get("wrong") and row.get("correct"):
                    dictionary.add(row["wrong"].strip(), row["correct"].strip())
        else:
            for wrong, correct in data.items():
                dictionary.add(wrong, correct)
    for wrong, correct in (config.get("terms") or {}).items():
        dictionary.add(wrong, correct)
    return dictionary


def build_stages(services: PipelineServices) -> list[StageSpec]:
    def ingest(ctx: JobContext) -> dict:
        if not ctx.audio_ref or not services.storage.exists(ctx.audio_ref):
            raise PermanentError(f"audio not found in storage: {ctx.audio_ref}")
        data = services.storage.download(ctx.audio_ref)
        digest = hashlib.sha256(data).hexdigest()
        expected = ctx.audio_sha256 or ctx.config.get("audio_sha256")
        if expected and digest != expected:
            raise PermanentError("stored audio does not match the uploaded checksum")
        return {"audio_ref": ctx.audio_ref, "bytes": len(data), "sha256": digest}

    def stt(ctx: JobContext) -> dict:
        store = _store(services)
        existing = store.load(ctx.meeting_id, ctx.transcript_id, stage=STAGE_RAW)
        if existing is not None:   # crashed after saving, before the checkpoint
            return {"version": existing.version_id, "segments": len(existing.segments), "reused": True}
        suffix = os.path.splitext(ctx.audio_ref)[1] or ".audio"
        path = os.path.join(ctx.scratch_dir, f"audio{suffix}")
        with open(path, "wb") as handle:
            handle.write(services.storage.download(ctx.audio_ref))
        engine = services.stt_factory()
        result = engine.transcribe(path, language=ctx.config.get("language", "en"),
                                   hotwords=ctx.config.get("hotwords"),
                                   initial_prompt=ctx.config.get("initial_prompt"))
        ctx.heartbeat()
        if not result.segments and result.text.strip():
            raise PermanentError("STT returned text without segments; timestamps cannot be preserved")
        segments = segments_from_stt(result.segments, ctx.meeting_id)
        producer = {"stt": type(engine).__name__, "model": getattr(engine, "model_size", None)}
        if ctx.config.get("diarize") and services.diarize and segments:
            try:
                labels = services.diarize(path, [(s.start, s.end) for s in segments])
                for seg, label in zip(segments, labels):
                    seg.speaker = label
                    seg.speaker_source = "diarization" if label != "UNKNOWN" else "none"
                producer["diarization"] = "local-spectral-clustering"
            except Exception as exc:  # diarization is best-effort; text is still valid
                producer["diarization_error"] = str(exc)
        version = TranscriptVersion(ctx.meeting_id, 1, STAGE_RAW, segments, language=result.language,
                                    duration_seconds=result.duration_seconds, producer=producer)
        key = store.save(ctx.meeting_id, ctx.transcript_id, version)
        # Legacy plain-text view (kept for older endpoints), now with timestamps and speakers.
        legacy = f"{TranscriptStore.prefix(ctx.meeting_id, ctx.transcript_id)}/raw.txt"
        services.storage.upload(legacy, version.render_timestamped().encode("utf-8"), "text/plain")
        _update_transcript_row(services, ctx, raw_ref=legacy, language=result.language,
                               duration_seconds=result.duration_seconds)
        return {"version": version.version_id, "key": key, "segments": len(segments),
                "duration_seconds": result.duration_seconds}

    def dictionary(ctx: JobContext) -> dict:
        store = _store(services)
        existing = store.load(ctx.meeting_id, ctx.transcript_id, stage=STAGE_DICTIONARY)
        if existing is not None:
            return {"version": existing.version_id, "edits": len(existing.edits), "reused": True}
        base = store.load(ctx.meeting_id, ctx.transcript_id, stage=STAGE_RAW)
        version = SegmentCorrector(_dictionary(services, ctx.config)).apply_dictionary(base)
        store.save(ctx.meeting_id, ctx.transcript_id, version)
        return {"version": version.version_id, "edits": len(version.edits)}

    def llm_correction(ctx: JobContext) -> dict:
        store = _store(services)
        existing = store.load(ctx.meeting_id, ctx.transcript_id, stage=STAGE_LLM)
        if existing is not None:
            return {"version": existing.version_id, "reused": True}
        base = store.load(ctx.meeting_id, ctx.transcript_id, stage=STAGE_DICTIONARY)
        corrector = SegmentCorrector(_dictionary(services, ctx.config), services.llm_factory(),
                                     guard=ctx.config.get("llm_guard", True))
        version = corrector.apply_llm(base, progress=lambda *_: ctx.heartbeat())
        if version.partial and len(version.producer.get("failed_batches", [])) == len(
                range(0, len(base.segments), corrector.batch_size)):
            raise TransientError("every LLM correction batch failed: " + "; ".join(version.producer["failed_batches"])[:500])
        store.save(ctx.meeting_id, ctx.transcript_id, version)
        accepted = sum(e.accepted for e in version.edits)
        return {"version": version.version_id, "accepted_edits": accepted,
                "rejected_edits": len(version.edits) - accepted, "partial": version.partial}

    def index(ctx: JobContext) -> dict:
        version = _latest(services, ctx)
        meeting = _meeting(services, ctx)
        count = services.rag_factory().index_transcript_version(
            version, transcript_id=ctx.transcript_id, meeting_id=ctx.meeting_id,
            title=meeting["title"], meeting_date=meeting["date"])
        return {"version": version.version_id, "chunks_indexed": count}

    def summary(ctx: JobContext) -> dict:
        from core.intelligence.summary_factuality import introduced_unsupported
        from core.models.summary import Summary
        from core.summary.summarizer import MeetingSummarizer
        from core.summary.templates import MeetingContext, get_template
        version = _latest(services, ctx)
        meeting = _meeting(services, ctx)
        scene = ctx.config.get("scene", "general")
        text = version.render_timestamped()
        content = MeetingSummarizer(services.llm_factory()).summarize(
            text, get_template(scene), MeetingContext(date=meeting["date"], meeting_type=scene))
        factuality = introduced_unsupported(content, text)
        factuality["note"] = "tokens in the summary that do not occur anywhere in the transcript"
        summary_id = uuid.uuid5(uuid.NAMESPACE_URL, f"summary:{ctx.job_id}")
        key = f"meetings/{ctx.meeting_id}/summaries/{summary_id}.md"
        services.storage.upload(key, content.encode("utf-8"), "text/markdown")
        with services.session_factory() as session:
            row = session.get(Summary, summary_id) or Summary(id=summary_id, content="")
            row.meeting_id, row.transcript_id = uuid.UUID(ctx.meeting_id), uuid.UUID(ctx.transcript_id)
            row.content, row.content_ref, row.scene = content, key, scene
            row.transcript_version = version.version_id
            row.model_name = getattr(services.llm_factory(), "model", None)
            row.factuality = factuality
            session.merge(row)
            session.commit()
        return {"summary_id": str(summary_id), "version": version.version_id,
                "introduced_unsupported": factuality["count"]}

    def actions(ctx: JobContext) -> dict:
        from core.intelligence.actions import extract_rule_based, extract_with_llm
        from sqlalchemy import true

        from core.models.action_item import ActionItemRecord
        version = _latest(services, ctx)
        items = extract_rule_based(version)
        errors: list[str] = []
        if ctx.config.get("llm_actions") and services.llm_factory:
            llm_items, errors = extract_with_llm(version, services.llm_factory())
            seen = {tuple(i.evidence_segment_ids[:1]) for i in llm_items}
            items = llm_items + [i for i in items if tuple(i.evidence_segment_ids[:1]) not in seen]
        ids = set()
        with services.session_factory() as session:
            for item in items:
                record = session.get(ActionItemRecord, uuid.UUID(item.id))
                if record:
                    record.update_from(item)
                else:
                    session.add(ActionItemRecord.from_item(item, uuid.UUID(ctx.meeting_id), uuid.UUID(ctx.transcript_id)))
                ids.add(uuid.UUID(item.id))
            stale = session.query(ActionItemRecord).filter(
                ActionItemRecord.transcript_id == uuid.UUID(ctx.transcript_id),
                ActionItemRecord.id.notin_(ids) if ids else true()).all()
            for record in stale:
                session.delete(record)
            session.commit()
        return {"items": len(items), "version": version.version_id, "extraction_errors": errors}

    return [
        StageSpec("ingest", ingest, timeout_seconds=120, max_attempts=2),
        StageSpec("stt", stt, timeout_seconds=7200, max_attempts=3),
        StageSpec("dictionary", dictionary, timeout_seconds=120, max_attempts=2),
        StageSpec("llm_correction", llm_correction, timeout_seconds=1800, max_attempts=3, required=False,
                  enabled=lambda c: bool(c.get("llm_correction")) and services.llm_factory is not None),
        StageSpec("index", index, timeout_seconds=900, max_attempts=3, required=False,
                  enabled=lambda c: c.get("index", True) and services.rag_factory is not None),
        StageSpec("summary", summary, timeout_seconds=1800, max_attempts=3, required=False,
                  enabled=lambda c: bool(c.get("summary")) and services.llm_factory is not None),
        StageSpec("actions", actions, timeout_seconds=900, max_attempts=2, required=False,
                  enabled=lambda c: c.get("actions", True)),
    ]


def _meeting(services: PipelineServices, ctx: JobContext) -> dict:
    from core.models.meeting import Meeting
    with services.session_factory() as session:
        meeting = session.get(Meeting, uuid.UUID(ctx.meeting_id))
        if meeting is None:
            raise PermanentError("meeting was deleted while processing")
        return {"title": meeting.title, "date": meeting.date.strftime("%Y-%m-%d")}


def _update_transcript_row(services: PipelineServices, ctx: JobContext, **values) -> None:
    from core.models.transcript import Transcript
    with services.session_factory() as session:
        row = session.get(Transcript, uuid.UUID(ctx.transcript_id))
        if row is None:
            row = Transcript(id=uuid.UUID(ctx.transcript_id), meeting_id=uuid.UUID(ctx.meeting_id),
                             audio_ref=ctx.audio_ref)
            session.add(row)
        for key, value in values.items():
            setattr(row, key, value)
        session.commit()
