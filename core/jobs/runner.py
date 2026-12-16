"""Recoverable, idempotent execution of the recording-processing pipeline.

Guarantees (each covered by tests in ``tests/test_job_recovery.py``):

* **Idempotent submission** – the same audio bytes + configuration for the
  same meeting map to one job (``idempotency_key``); resubmitting returns the
  existing job instead of creating duplicate transcripts, summaries or items.
* **Checkpoints** – every stage's result is committed before the next stage
  starts.  A restarted job skips stages already marked ``done``.
* **Leases** – a worker owns a job only while its lease is fresh; a worker
  killed mid-stage stops heart-beating, and the job becomes claimable again
  after ``lease_seconds``.  ``recover_stale`` requeues such jobs explicitly.
* **Retries** – transient errors (timeouts, connection failures) are retried
  with exponential backoff; permanent errors fail the stage immediately.
* **Partial results** – when an *optional* stage (LLM correction, summary,
  action items, indexing) fails permanently, earlier outputs are kept and the
  job ends as ``partial`` with ``error_stage`` set.  A required stage failure
  ends as ``failed`` (or ``partial`` if a transcript already exists).
* **Cleanup** – each attempt gets a scratch directory that is removed whether
  the stage succeeds or fails.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import tempfile
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from sqlalchemy import or_, update

from core.models.job import (
    JOB_FAILED, JOB_PARTIAL, JOB_QUEUED, JOB_RUNNING, JOB_SUCCEEDED, STAGE_DONE, STAGE_FAILED,
    STAGE_PENDING, STAGE_RUNNING, STAGE_SKIPPED, TERMINAL, ProcessingJob,
)


class TransientError(Exception):
    """Retryable failure (network, timeout, temporarily unavailable model)."""


class PermanentError(Exception):
    """Non-retryable failure (bad input, invalid configuration)."""


class StageTimeout(TransientError):
    pass


TRANSIENT_TYPES: tuple[type, ...] = (TransientError, TimeoutError, ConnectionError)


def is_transient(exc: BaseException) -> bool:
    if isinstance(exc, PermanentError):
        return False
    if isinstance(exc, TRANSIENT_TYPES):
        return True
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    return any(k in name for k in ("timeout", "connect", "unavailable")) or any(
        k in text for k in ("timed out", "timeout", "connection refused", "unreachable", "temporarily", "503", "429"))


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def idempotency_key(meeting_id: str, audio_sha256: str, config: dict[str, Any]) -> str:
    canonical = json.dumps(config, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{meeting_id}|{audio_sha256}|{canonical}".encode("utf-8")).hexdigest()


@dataclass
class StageSpec:
    name: str
    fn: Callable[["JobContext"], dict[str, Any]]
    timeout_seconds: float = 3600.0
    max_attempts: int = 3
    required: bool = True
    enabled: Callable[[dict[str, Any]], bool] = lambda config: True


@dataclass
class JobContext:
    job_id: str
    meeting_id: str
    transcript_id: Optional[str]
    audio_ref: Optional[str]
    config: dict[str, Any]
    outputs: dict[str, dict[str, Any]]
    scratch_dir: str
    attempt: int
    heartbeat: Callable[[], None] = field(default=lambda: None)
    audio_sha256: Optional[str] = None


class JobRunner:
    def __init__(
        self,
        session_factory,
        stages: list[StageSpec],
        worker_id: Optional[str] = None,
        lease_seconds: float = 60.0,
        backoff_seconds: tuple[float, ...] = (2.0, 8.0, 30.0),
        sleep: Callable[[float], None] = time.sleep,
        scratch_root: Optional[str] = None,
    ) -> None:
        self.Session = session_factory
        self.stages = stages
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.lease_seconds = lease_seconds
        self.backoff = backoff_seconds
        self.sleep = sleep
        self.scratch_root = scratch_root or os.path.join(tempfile.gettempdir(), "echonix-jobs")

    # ── Submission ─────────────────────────────────────────────────────────
    def submit(self, meeting_id: str, audio_ref: str, audio_sha256: str, config: dict[str, Any],
               transcript_id: Optional[str] = None) -> tuple[dict[str, Any], bool]:
        """Return ``(job, created)``.  Duplicate submissions return the existing job."""
        key = idempotency_key(meeting_id, audio_sha256, config)
        with self.Session() as session:
            existing = session.query(ProcessingJob).filter_by(idempotency_key=key).one_or_none()
            if existing:
                existing.submissions = (existing.submissions or 1) + 1
                session.commit()
                return existing.to_dict(), False
            job = ProcessingJob(
                meeting_id=uuid.UUID(meeting_id), idempotency_key=key, status=JOB_QUEUED,
                audio_ref=audio_ref, audio_sha256=audio_sha256,
                transcript_id=uuid.UUID(transcript_id) if transcript_id else uuid.uuid4(),
            )
            job.config = config
            job.stages = {s.name: {"status": STAGE_PENDING, "attempts": 0} for s in self.stages}
            session.add(job)
            try:
                session.commit()
            except Exception:  # lost a race with an identical concurrent submission
                session.rollback()
                existing = session.query(ProcessingJob).filter_by(idempotency_key=key).one()
                return existing.to_dict(), False
            return job.to_dict(), True

    # ── Leasing ────────────────────────────────────────────────────────────
    def acquire(self, job_id: str) -> bool:
        now = utcnow()
        with self.Session() as session:
            result = session.execute(
                update(ProcessingJob)
                .where(ProcessingJob.id == uuid.UUID(job_id))
                .where(ProcessingJob.status.notin_(list(TERMINAL)))
                .where(or_(ProcessingJob.lease_owner.is_(None),
                           ProcessingJob.lease_expires_at < now,
                           ProcessingJob.lease_owner == self.worker_id))
                .values(lease_owner=self.worker_id,
                        lease_expires_at=now + timedelta(seconds=self.lease_seconds),
                        heartbeat_at=now, status=JOB_RUNNING)
            )
            session.commit()
            return result.rowcount == 1

    def heartbeat(self, job_id: str) -> None:
        now = utcnow()
        with self.Session() as session:
            session.execute(
                update(ProcessingJob)
                .where(ProcessingJob.id == uuid.UUID(job_id), ProcessingJob.lease_owner == self.worker_id)
                .values(heartbeat_at=now, lease_expires_at=now + timedelta(seconds=self.lease_seconds))
            )
            session.commit()

    def release(self, job_id: str) -> None:
        with self.Session() as session:
            session.execute(
                update(ProcessingJob)
                .where(ProcessingJob.id == uuid.UUID(job_id), ProcessingJob.lease_owner == self.worker_id)
                .values(lease_owner=None, lease_expires_at=None)
            )
            session.commit()

    def recover_stale(self) -> list[str]:
        """Requeue running jobs whose worker stopped heart-beating (crash, OOM, restart)."""
        now = utcnow()
        recovered = []
        with self.Session() as session:
            stale = session.query(ProcessingJob).filter(
                ProcessingJob.status == JOB_RUNNING, ProcessingJob.lease_expires_at < now).all()
            for job in stale:
                stages = job.stages
                for state in stages.values():
                    if state.get("status") == STAGE_RUNNING:
                        state["status"] = STAGE_PENDING
                        state["interrupted"] = state.get("interrupted", 0) + 1
                job.stages = stages
                job.status, job.lease_owner, job.lease_expires_at = JOB_QUEUED, None, None
                job.recoveries = (job.recoveries or 0) + 1
                recovered.append(str(job.id))
            session.commit()
        return recovered

    # ── Execution ──────────────────────────────────────────────────────────
    def _update(self, job_id: str, mutate: Callable[[ProcessingJob], None]) -> dict[str, Any]:
        with self.Session() as session:
            job = session.get(ProcessingJob, uuid.UUID(job_id))
            mutate(job)
            session.commit()
            return job.to_dict()

    def _load(self, job_id: str) -> ProcessingJob:
        with self.Session() as session:
            job = session.get(ProcessingJob, uuid.UUID(job_id))
            session.expunge(job)
            return job

    def run(self, job_id: str) -> dict[str, Any]:
        if not self.acquire(job_id):
            job = self._load(job_id)
            return {**job.to_dict(), "skipped_reason": "job is terminal or leased by another worker"}
        job_scratch = os.path.join(self.scratch_root, job_id)
        # Files left by an attempt that was killed (SIGKILL/OOM skips cleanup handlers).
        # Holding the lease means no other worker is using this job's scratch space.
        shutil.rmtree(job_scratch, ignore_errors=True)
        try:
            return self._run_stages(job_id)
        finally:
            shutil.rmtree(job_scratch, ignore_errors=True)
            self.release(job_id)

    def _run_stages(self, job_id: str) -> dict[str, Any]:
        job = self._load(job_id)
        config = job.config
        stages_state = job.stages
        outputs = {name: s.get("output", {}) for name, s in stages_state.items() if s.get("status") == STAGE_DONE}
        failed_optional: list[str] = []
        for spec in self.stages:
            state = stages_state.get(spec.name, {"status": STAGE_PENDING, "attempts": 0})
            if state.get("status") in (STAGE_DONE, STAGE_SKIPPED):
                continue
            if not spec.enabled(config):
                self._set_stage(job_id, spec.name, status=STAGE_SKIPPED)
                continue
            ok, output, error = self._run_one(job, spec, outputs)
            if ok:
                outputs[spec.name] = output
                continue
            if spec.required:
                has_transcript = "stt" in outputs
                return self._update(job_id, lambda j: self._finish(
                    j, JOB_PARTIAL if has_transcript else JOB_FAILED, spec.name, error))
            failed_optional.append(spec.name)
        if failed_optional:
            first = failed_optional[0]
            err = self._load(job_id).stages[first].get("error")
            return self._update(job_id, lambda j: self._finish(j, JOB_PARTIAL, first, err))
        return self._update(job_id, lambda j: self._finish(j, JOB_SUCCEEDED, None, None))

    @staticmethod
    def _finish(job: ProcessingJob, status: str, stage: Optional[str], error: Optional[str]) -> None:
        job.status, job.error_stage, job.error, job.current_stage = status, stage, error, None

    def _set_stage(self, job_id: str, name: str, **values) -> None:
        def mutate(job: ProcessingJob) -> None:
            stages = job.stages
            stages.setdefault(name, {"status": STAGE_PENDING, "attempts": 0}).update(values)
            job.stages = stages
            if values.get("status") == STAGE_RUNNING:
                job.current_stage = name
        self._update(job_id, mutate)

    def _run_one(self, job: ProcessingJob, spec: StageSpec, outputs: dict) -> tuple[bool, dict, Optional[str]]:
        job_id = str(job.id)
        attempts = job.stages.get(spec.name, {}).get("attempts", 0)
        last_error = None
        if attempts >= spec.max_attempts:
            last_error = f"stage '{spec.name}' exhausted {spec.max_attempts} attempts (interrupted repeatedly)"
        while attempts < spec.max_attempts:
            attempts += 1
            self._set_stage(job_id, spec.name, status=STAGE_RUNNING, attempts=attempts,
                            started_at=utcnow().isoformat(), worker=self.worker_id)
            scratch = os.path.join(self.scratch_root, job_id, f"{spec.name}-{attempts}")
            os.makedirs(scratch, exist_ok=True)
            ctx = JobContext(job_id, str(job.meeting_id), str(job.transcript_id) if job.transcript_id else None,
                             job.audio_ref, job.config, outputs, scratch, attempts,
                             heartbeat=lambda: self.heartbeat(job_id), audio_sha256=job.audio_sha256)
            try:
                output = self._call_with_timeout(spec, ctx, job_id) or {}
                self._set_stage(job_id, spec.name, status=STAGE_DONE, output=output,
                                finished_at=utcnow().isoformat(), error=None)
                return True, output, None
            except Exception as exc:  # noqa: BLE001 - every failure is recorded
                last_error = f"{type(exc).__name__}: {exc}"
                transient = is_transient(exc)
                self._set_stage(job_id, spec.name, status=STAGE_FAILED, error=last_error,
                                transient=transient, finished_at=utcnow().isoformat(),
                                trace=traceback.format_exc(limit=3)[-1500:])
                if not transient:
                    break
                if attempts < spec.max_attempts:
                    self.sleep(self.backoff[min(attempts - 1, len(self.backoff) - 1)])
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        return False, {}, last_error

    def _call_with_timeout(self, spec: StageSpec, ctx: JobContext, job_id: str):
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"stage-{spec.name}")
        future = pool.submit(spec.fn, ctx)
        deadline = time.monotonic() + spec.timeout_seconds
        beat = max(1.0, self.lease_seconds / 3)
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise StageTimeout(f"stage '{spec.name}' exceeded {spec.timeout_seconds:.0f}s")
                try:
                    return future.result(timeout=min(beat, remaining))
                except FutureTimeout:
                    self.heartbeat(job_id)
        finally:
            # A timed-out thread cannot be killed in Python; it is abandoned and
            # its late result is ignored because the stage is already recorded.
            pool.shutdown(wait=False, cancel_futures=True)


def run_in_background_thread(runner: JobRunner, job_id: str) -> threading.Thread:
    thread = threading.Thread(target=runner.run, args=(job_id,), daemon=True)
    thread.start()
    return thread
