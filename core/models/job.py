"""Persistent processing jobs with checkpoints, leases and idempotency keys."""
import json
import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import DateTime, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base

JOB_QUEUED = "queued"
JOB_RUNNING = "running"
JOB_SUCCEEDED = "succeeded"
JOB_PARTIAL = "partial"        # some stages finished; a later stage failed permanently
JOB_FAILED = "failed"          # nothing usable was produced
JOB_CANCELLED = "cancelled"
TERMINAL = {JOB_SUCCEEDED, JOB_PARTIAL, JOB_FAILED, JOB_CANCELLED}

STAGE_PENDING, STAGE_RUNNING, STAGE_DONE, STAGE_FAILED, STAGE_SKIPPED = (
    "pending", "running", "done", "failed", "skipped")


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    meeting_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    transcript_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default=JOB_QUEUED, index=True)
    current_stage: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    audio_ref: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    audio_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    _config: Mapped[str] = mapped_column("config", Text, default="{}")
    _stages: Mapped[str] = mapped_column("stages", Text, default="{}")
    lease_owner: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    recoveries: Mapped[int] = mapped_column(Integer, default=0)
    submissions: Mapped[int] = mapped_column(Integer, default=1)
    error_stage: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    @property
    def config(self) -> dict[str, Any]:
        return json.loads(self._config or "{}")

    @config.setter
    def config(self, value: dict[str, Any]) -> None:
        self._config = json.dumps(value, sort_keys=True)

    @property
    def stages(self) -> dict[str, dict[str, Any]]:
        return json.loads(self._stages or "{}")

    @stages.setter
    def stages(self, value: dict[str, dict[str, Any]]) -> None:
        self._stages = json.dumps(value, sort_keys=True)

    def to_dict(self) -> dict[str, Any]:
        stages = self.stages
        return {
            "id": str(self.id),
            "meeting_id": str(self.meeting_id),
            "transcript_id": str(self.transcript_id) if self.transcript_id else None,
            "status": self.status,
            "current_stage": self.current_stage,
            "stages": stages,
            "partial_outputs": [name for name, s in stages.items() if s.get("status") == STAGE_DONE]
            if self.status in (JOB_PARTIAL, JOB_FAILED, JOB_RUNNING, JOB_QUEUED) else [],
            "error_stage": self.error_stage,
            "error": self.error,
            "recoveries": self.recoveries,
            "submissions": self.submissions,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
