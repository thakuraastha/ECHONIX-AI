import json
import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import DateTime, Float, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class ActionItemRecord(Base):
    """A verified action item or decision.  ``id`` is deterministic (see
    ``ActionItem.id``) so re-running extraction updates rather than duplicates."""

    __tablename__ = "action_items"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    meeting_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    transcript_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    transcript_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    kind: Mapped[str] = mapped_column(String(16), default="action")
    task: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="proposed")
    owner: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    owner_source: Mapped[str] = mapped_column(String(32), default="not_established")
    deadline: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    speaker: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    start_time: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    end_time: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    quote: Mapped[str] = mapped_column(Text, default="")
    verification: Mapped[str] = mapped_column(String(32), default="unverified")
    extractor: Mapped[str] = mapped_column(String(16), default="rules")
    _evidence_segment_ids: Mapped[str] = mapped_column("evidence_segment_ids", Text, default="[]")
    _notes: Mapped[str] = mapped_column("notes", Text, default="[]")
    _history: Mapped[str] = mapped_column("history", Text, default="[]")
    _disagreement: Mapped[str] = mapped_column("disagreement", Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    @classmethod
    def from_item(cls, item, meeting_id: uuid.UUID, transcript_id: Optional[uuid.UUID]) -> "ActionItemRecord":
        record = cls(id=uuid.UUID(item.id), meeting_id=meeting_id, transcript_id=transcript_id)
        record.update_from(item)
        return record

    def update_from(self, item) -> None:
        self.transcript_version = item.transcript_version
        self.kind = item.kind
        self.task = item.task
        self.status = item.status
        self.owner = item.owner
        self.owner_source = item.owner_source
        self.deadline = item.deadline
        self.speaker = item.speaker
        self.start_time = item.start_time
        self.end_time = item.end_time
        self.quote = item.quote
        self.verification = item.verification
        self.extractor = item.extractor
        self._evidence_segment_ids = json.dumps(item.evidence_segment_ids)
        self._notes = json.dumps(item.notes)
        self._history = json.dumps(item.history)
        self._disagreement = json.dumps(item.disagreement)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id), "meeting_id": str(self.meeting_id),
            "transcript_id": str(self.transcript_id) if self.transcript_id else None,
            "transcript_version": self.transcript_version, "kind": self.kind, "task": self.task,
            "status": self.status, "owner": self.owner, "owner_source": self.owner_source,
            "deadline": self.deadline, "speaker": self.speaker, "start_time": self.start_time,
            "end_time": self.end_time, "quote": self.quote, "verification": self.verification,
            "extractor": self.extractor,
            "evidence_segment_ids": json.loads(self._evidence_segment_ids or "[]"),
            "notes": json.loads(self._notes or "[]"),
            "history": json.loads(self._history or "[]"),
            "disagreement": json.loads(self._disagreement or "[]"),
        }
