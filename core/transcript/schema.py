"""Structured, versioned transcripts.

A transcript is a list of time-aligned segments.  Every processing stage
(speech-to-text, dictionary correction, LLM correction, human edit) produces a
*new* version; earlier versions are never overwritten.  Segment identifiers are
stable across versions, so every corrected sentence can be traced back to the
original speech-to-text output and to the exact audio interval it came from.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

STAGE_RAW = "raw"
STAGE_DICTIONARY = "dictionary"
STAGE_LLM = "llm"
STAGE_HUMAN = "human"
STAGES = (STAGE_RAW, STAGE_DICTIONARY, STAGE_LLM, STAGE_HUMAN)

UNKNOWN_SPEAKER = "UNKNOWN"


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def format_ts(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0:
        return "--:--:--"
    total = int(seconds)
    return f"{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"


@dataclass
class Segment:
    """One time-aligned unit of speech.

    ``speaker`` is the diarization label (``SPEAKER_00``) or ``UNKNOWN`` when no
    diarization ran.  ``speaker_name`` is only set when a person explicitly
    mapped a label to a name; it is never inferred by a model.
    """

    id: str
    start: float
    end: float
    text: str
    speaker: str = UNKNOWN_SPEAKER
    speaker_name: Optional[str] = None
    speaker_source: str = "none"          # none | diarization | user | reference
    confidence: Optional[float] = None    # avg log-prob from STT when available
    flags: list[str] = field(default_factory=list)

    @property
    def display_speaker(self) -> str:
        return self.speaker_name or self.speaker

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Segment":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class Edit:
    """A single change between two versions of one segment."""

    segment_id: str
    stage: str
    before: str
    after: str
    rule: str                      # dictionary entry, "llm", "human", ...
    accepted: bool = True
    rejection_reason: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TranscriptVersion:
    recording_id: str
    version: int
    stage: str
    segments: list[Segment]
    parent_version: Optional[int] = None
    language: str = "en"
    duration_seconds: Optional[float] = None
    created_at: str = field(default_factory=utcnow)
    producer: dict[str, Any] = field(default_factory=dict)   # model names, settings
    edits: list[Edit] = field(default_factory=list)
    partial: bool = False

    @property
    def version_id(self) -> str:
        return f"v{self.version}_{self.stage}"

    @property
    def text(self) -> str:
        return " ".join(s.text for s in self.segments if s.text)

    def segment(self, segment_id: str) -> Optional[Segment]:
        for seg in self.segments:
            if seg.id == segment_id:
                return seg
        return None

    def render_timestamped(self) -> str:
        """Human-readable form that the legacy text pipeline can still parse."""
        return "\n".join(
            f"[{format_ts(s.start)}] {s.display_speaker}: {s.text}" for s in self.segments
        )

    def content_hash(self) -> str:
        payload = json.dumps([[s.id, s.start, s.end, s.speaker, s.text] for s in self.segments])
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "recording_id": self.recording_id,
            "version": self.version,
            "version_id": self.version_id,
            "stage": self.stage,
            "parent_version": self.parent_version,
            "language": self.language,
            "duration_seconds": self.duration_seconds,
            "created_at": self.created_at,
            "producer": self.producer,
            "partial": self.partial,
            "content_hash": self.content_hash(),
            "segments": [s.to_dict() for s in self.segments],
            "edits": [e.to_dict() for e in self.edits],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=1)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TranscriptVersion":
        return cls(
            recording_id=data["recording_id"],
            version=int(data["version"]),
            stage=data["stage"],
            parent_version=data.get("parent_version"),
            language=data.get("language", "en"),
            duration_seconds=data.get("duration_seconds"),
            created_at=data.get("created_at") or utcnow(),
            producer=data.get("producer") or {},
            partial=bool(data.get("partial", False)),
            segments=[Segment.from_dict(s) for s in data.get("segments", [])],
            edits=[Edit(**e) for e in data.get("edits", [])],
        )

    @classmethod
    def from_json(cls, raw: str | bytes) -> "TranscriptVersion":
        return cls.from_dict(json.loads(raw))

    def derive(self, stage: str, segments: list[Segment], edits: list[Edit],
               producer: Optional[dict[str, Any]] = None) -> "TranscriptVersion":
        """Create the next version.  Timestamps and ids must be preserved."""
        if [s.id for s in segments] != [s.id for s in self.segments]:
            raise ValueError("derived version must keep the same segment ids in the same order")
        for old, new in zip(self.segments, segments):
            if (old.start, old.end) != (new.start, new.end):
                raise ValueError(f"segment {old.id} timestamps changed during {stage}")
        return TranscriptVersion(
            recording_id=self.recording_id,
            version=self.version + 1,
            stage=stage,
            segments=segments,
            parent_version=self.version,
            language=self.language,
            duration_seconds=self.duration_seconds,
            producer=producer or {},
            edits=edits,
        )


def segments_from_stt(stt_segments, recording_id: str) -> list[Segment]:
    """Convert STT output to segments with stable ids (``s0000``, ``s0001`` …)."""
    out = []
    for index, seg in enumerate(stt_segments):
        text = (getattr(seg, "text", "") or "").strip()
        out.append(Segment(
            id=f"s{index:04d}",
            start=round(float(seg.start), 3),
            end=round(float(seg.end), 3),
            text=text,
            speaker=getattr(seg, "speaker", None) or UNKNOWN_SPEAKER,
            speaker_source="diarization" if getattr(seg, "speaker", None) else "none",
            confidence=getattr(seg, "confidence", None),
        ))
    return out


def segments_from_plain_text(text: str) -> list[Segment]:
    """Fallback for pasted text: one segment per line, with no timing information.

    Timing is recorded as ``-1`` so downstream code can tell users that there is
    no audio position to inspect, rather than inventing one.
    """
    import re
    pattern = re.compile(
        r"^\s*\[?(?P<ts>\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)\]?\s*(?:[-–—]\s*)?(?:(?P<spk>[^:\[\]]{1,60}):)?\s*(?P<body>.*)$"
    )
    segments: list[Segment] = []
    for line in [line for line in text.splitlines() if line.strip()]:
        match = pattern.match(line)
        start = -1.0
        speaker = UNKNOWN_SPEAKER
        body = line.strip()
        source = "none"
        if match and match.group("body"):
            parts = [float(p) for p in match.group("ts").split(":")]
            start = parts[0] * 60 + parts[1] if len(parts) == 2 else parts[0] * 3600 + parts[1] * 60 + parts[2]
            if match.group("spk"):
                speaker = match.group("spk").strip()
                source = "user"
            body = match.group("body").strip()
        segments.append(Segment(id=f"s{len(segments):04d}", start=start, end=start,
                                text=body, speaker=speaker, speaker_name=speaker if source == "user" else None,
                                speaker_source=source))
    # End time of a timed line is the next line's start (still an estimate, flagged).
    for current, nxt in zip(segments, segments[1:]):
        if current.start >= 0 and nxt.start >= current.start:
            current.end = nxt.start
            current.flags.append("end_time_estimated")
    return segments
