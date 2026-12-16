"""Reliability tests for the persistent job runner.

These run against a real SQLite file database, and the crash test kills a real
worker process with SIGKILL in the middle of a stage.
"""
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.database import Base
from core.jobs.runner import JobRunner, PermanentError, StageSpec, TransientError
from core.models.job import ProcessingJob

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def db(tmp_path):
    url = f"sqlite:///{tmp_path / 'jobs.db'}"
    engine = create_engine(url, connect_args={"check_same_thread": False})
    from core.models import job, action_item, meeting, transcript, summary  # noqa: F401
    Base.metadata.create_all(engine)
    return url, sessionmaker(bind=engine)


def _runner(Session, stages, **kw):
    kw.setdefault("sleep", lambda s: None)
    kw.setdefault("backoff_seconds", (0.0,))
    return JobRunner(Session, stages, **kw)


def _submit(runner, config=None):
    job, created = runner.submit(str(uuid.uuid4()), "a.wav", "abc", config or {})
    return job, created


def test_duplicate_submission_returns_same_job(db):
    _, Session = db
    runner = _runner(Session, [StageSpec("only", lambda ctx: {})])
    meeting = str(uuid.uuid4())
    first, created1 = runner.submit(meeting, "a.wav", "sha", {"llm_correction": True})
    second, created2 = runner.submit(meeting, "a.wav", "sha", {"llm_correction": True})
    third, created3 = runner.submit(meeting, "a.wav", "sha", {"llm_correction": False})
    assert created1 and not created2 and created3
    assert first["id"] == second["id"] != third["id"]
    with Session() as s:
        assert s.query(ProcessingJob).count() == 2
        assert s.get(ProcessingJob, uuid.UUID(first["id"])).submissions == 2


def test_transient_error_is_retried_then_succeeds(db):
    _, Session = db
    calls = {"n": 0}

    def flaky(ctx):
        calls["n"] += 1
        if calls["n"] < 3:
            raise TransientError("connection refused")
        return {"attempt": ctx.attempt}

    runner = _runner(Session, [StageSpec("flaky", flaky, max_attempts=3)])
    job, _ = _submit(runner)
    result = runner.run(job["id"])
    assert result["status"] == "succeeded"
    assert result["stages"]["flaky"]["attempts"] == 3
    assert result["stages"]["flaky"]["output"] == {"attempt": 3}


def test_permanent_error_is_not_retried(db):
    _, Session = db
    calls = {"n": 0}

    def bad(ctx):
        calls["n"] += 1
        raise PermanentError("audio is corrupt")

    runner = _runner(Session, [StageSpec("bad", bad, max_attempts=5)])
    job, _ = _submit(runner)
    result = runner.run(job["id"])
    assert calls["n"] == 1
    assert result["status"] == "failed"
    assert result["error_stage"] == "bad"
    assert "audio is corrupt" in result["error"]


def test_optional_stage_failure_yields_labelled_partial_result(db):
    _, Session = db
    stages = [
        StageSpec("stt", lambda ctx: {"segments": 3}),
        StageSpec("summary", lambda ctx: (_ for _ in ()).throw(PermanentError("model rejected prompt")),
                  required=False),
        StageSpec("actions", lambda ctx: {"items": 2}, required=False),
    ]
    runner = _runner(Session, stages)
    job, _ = _submit(runner)
    result = runner.run(job["id"])
    assert result["status"] == "partial"
    assert result["error_stage"] == "summary"
    assert set(result["partial_outputs"]) == {"stt", "actions"}
    assert result["stages"]["actions"]["status"] == "done"


def test_model_timeout_is_recorded_as_transient_and_retried(db):
    _, Session = db

    def slow(ctx):
        time.sleep(1.5)
        return {}

    runner = _runner(Session, [StageSpec("summary", slow, timeout_seconds=0.3, max_attempts=2, required=False)],
                     lease_seconds=3)
    job, _ = _submit(runner)
    started = time.monotonic()
    result = runner.run(job["id"])
    assert time.monotonic() - started < 1.5
    assert result["status"] == "partial"
    assert result["stages"]["summary"]["attempts"] == 2
    assert "StageTimeout" in result["stages"]["summary"]["error"]
    assert result["stages"]["summary"]["transient"] is True


def test_scratch_directories_are_removed_after_success_and_failure(db, tmp_path):
    _, Session = db
    seen = []

    def ok(ctx):
        seen.append(ctx.scratch_dir)
        Path(ctx.scratch_dir, "tmp.wav").write_bytes(b"x")
        return {}

    def fail(ctx):
        seen.append(ctx.scratch_dir)
        Path(ctx.scratch_dir, "tmp.wav").write_bytes(b"x")
        raise PermanentError("boom")

    runner = _runner(Session, [StageSpec("ok", ok), StageSpec("fail", fail, required=False)],
                     scratch_root=str(tmp_path / "scratch"))
    job, _ = _submit(runner)
    runner.run(job["id"])
    assert len(seen) == 2
    assert all(not os.path.exists(path) for path in seen)


def test_completed_stages_are_not_rerun_on_restart(db):
    _, Session = db
    counts = {"a": 0, "b": 0}
    state = {"fail_b": True}

    def a(ctx):
        counts["a"] += 1
        return {"a": 1}

    def b(ctx):
        counts["b"] += 1
        if state["fail_b"]:
            raise PermanentError("model unavailable")
        assert ctx.outputs["a"] == {"a": 1}   # checkpointed output is handed to the resumed stage
        return {"b": 1}

    runner = _runner(Session, [StageSpec("a", a), StageSpec("b", b, max_attempts=1)])
    job, _ = _submit(runner)
    assert runner.run(job["id"])["status"] == "failed"
    # Operator fixes the model and requeues: reset only the failed stage.
    with Session() as s:
        row = s.get(ProcessingJob, uuid.UUID(job["id"]))
        stages = row.stages
        stages["b"] = {"status": "pending", "attempts": 0}
        row.stages, row.status = stages, "queued"
        s.commit()
    state["fail_b"] = False
    result = _runner(Session, [StageSpec("a", a), StageSpec("b", b, max_attempts=1)]).run(job["id"])
    assert result["status"] == "succeeded"
    assert counts == {"a": 1, "b": 2}


def test_second_worker_cannot_steal_a_live_lease(db):
    _, Session = db
    runner_a = _runner(Session, [StageSpec("x", lambda ctx: {})], worker_id="A", lease_seconds=60)
    runner_b = _runner(Session, [StageSpec("x", lambda ctx: {})], worker_id="B", lease_seconds=60)
    job, _ = _submit(runner_a)
    assert runner_a.acquire(job["id"])
    assert not runner_b.acquire(job["id"])
    assert runner_b.run(job["id"])["skipped_reason"]


def test_worker_killed_mid_stage_is_recovered_without_rerunning_finished_stages(db, tmp_path):
    url, Session = db
    from tests.job_worker_helper import build
    markers = tmp_path / "markers"
    markers.mkdir()
    runner = _runner(Session, build(str(markers), "finish"), lease_seconds=1)
    job, _ = _submit(runner)

    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    proc = subprocess.Popen([sys.executable, "-m", "tests.job_worker_helper", url, job["id"], str(markers), "hang"],
                            cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.time() + 60
    while not (markers / "second.started").exists():
        assert proc.poll() is None, proc.stderr.read().decode()
        assert time.time() < deadline, "worker never reached the second stage"
        time.sleep(0.05)
    os.kill(proc.pid, signal.SIGKILL)       # hard crash: no cleanup handlers run
    proc.wait(timeout=10)

    with Session() as s:
        row = s.get(ProcessingJob, uuid.UUID(job["id"]))
        assert row.status == "running" and row.stages["second"]["status"] == "running"
        assert row.stages["first"]["status"] == "done"

    # Wait for the dead worker's 1 s lease to expire (timestamps have 1 s resolution).
    recovered, deadline = [], time.time() + 10
    while job["id"] not in recovered and time.time() < deadline:
        time.sleep(0.25)
        recovered = runner.recover_stale()
    assert job["id"] in recovered
    result = runner.run(job["id"])          # "restarted" worker in this process
    assert result["status"] == "succeeded"
    assert result["recoveries"] == 1
    assert result["stages"]["second"]["interrupted"] == 1
    assert (markers / "first.count").read_text() == "1"   # never re-executed
    assert (markers / "second.count").read_text() == "2"  # interrupted once, then completed
    assert (markers / "third.count").read_text() == "1"


def test_scratch_from_a_killed_attempt_is_removed_on_recovery(db, tmp_path):
    _, Session = db
    root = tmp_path / "scratch"
    runner = _runner(Session, [StageSpec("x", lambda ctx: {})], scratch_root=str(root))
    job, _ = _submit(runner)
    leftover = root / job["id"] / "stt-1"
    leftover.mkdir(parents=True)
    (leftover / "audio.wav").write_bytes(b"left by a SIGKILLed worker")
    assert runner.run(job["id"])["status"] == "succeeded"
    assert not (root / job["id"]).exists()
