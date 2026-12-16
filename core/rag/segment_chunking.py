"""Chunk a :class:`TranscriptVersion` without losing provenance.

Each chunk is a run of whole, consecutive segments (segments are never cut in
half), so the chunk's start/end time, speakers and segment ids are exact rather
than estimated from text offsets.  The rendered chunk text carries
``[hh:mm:ss] SPEAKER:`` prefixes so the generator also sees who spoke when.
"""
from __future__ import annotations

import hashlib
import json
from typing import Optional

from core.rag.schemas import TextChunk
from core.transcript.schema import TranscriptVersion, format_ts


def render_segment(seg) -> str:
    return f"[{format_ts(seg.start)}] {seg.display_speaker}: {seg.text}"


def chunk_transcript_version(
    version: TranscriptVersion,
    *,
    transcript_id: str,
    meeting_id: str,
    title: str,
    meeting_date: Optional[str] = None,
    workspace_id: str = "default",
    max_chars: int = 600,
    overlap_segments: int = 1,
) -> list[TextChunk]:
    segments = [s for s in version.segments if s.text.strip()]
    chunks: list[TextChunk] = []
    start = 0
    while start < len(segments):
        end, size = start, 0
        while end < len(segments) and (end == start or size + len(render_segment(segments[end])) <= max_chars):
            size += len(render_segment(segments[end])) + 1
            end += 1
        window = segments[start:end]
        text = "\n".join(render_segment(s) for s in window)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
        index = len(chunks)
        timed = [s for s in window if s.start is not None and s.start >= 0]
        speakers = sorted({s.display_speaker for s in window})
        metadata = {
            "document_id": transcript_id,
            "recording_id": meeting_id,
            "meeting_id": meeting_id,
            "transcript_id": transcript_id,
            "transcript_version": version.version_id,
            "transcript_stage": version.stage,
            "title": title,
            "meeting_date": meeting_date or "",
            "source_type": "meeting_transcript",
            "workspace_id": workspace_id,
            "chunk_index": index,
            "start_time": float(timed[0].start) if timed else -1.0,
            "end_time": float(max(s.end for s in timed)) if timed else -1.0,
            "speaker": ", ".join(speakers),
            "segment_ids": json.dumps([s.id for s in window]),
            "segments_json": json.dumps([
                [s.id, s.start, s.end, s.display_speaker, s.text, s.confidence, s.flags] for s in window
            ], ensure_ascii=False),
        }
        chunk_id = f"{transcript_id}:{version.version_id}:{index}:{digest}"
        chunks.append(TextChunk(chunk_id, transcript_id, text, metadata))
        if end >= len(segments):
            break
        start = max(start + 1, end - overlap_segments)
    return chunks


def chunk_segments(metadata: dict) -> list[dict]:
    """Decode the per-segment provenance stored on a chunk."""
    raw = metadata.get("segments_json")
    if not raw:
        return []
    out = []
    for row in json.loads(raw):
        seg_id, start, end, speaker, text = row[:5]
        confidence = row[5] if len(row) > 5 else None
        flags = row[6] if len(row) > 6 else []
        out.append({"segment_id": seg_id, "start": start, "end": end, "speaker": speaker,
                    "text": text, "confidence": confidence, "flags": flags or []})
    return out
