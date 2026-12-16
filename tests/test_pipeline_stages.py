"""The real pipeline stages, run end to end through the JobRunner on a SQLite file DB.

STT is a test double (no model download in CI); everything else — transcript
versions, dictionary stage, action-item persistence, checkpoints — is the
production code path.
"""
import hashlib
import json
import uuid
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.database import Base
from core.jobs.runner import JobRunner
from core.jobs.stages import PipelineServices, build_stages
from core.models.action_item import ActionItemRecord
from core.models.meeting import Meeting
from core.models.summary import Summary
from core.stt.base import STTResult, TranscriptSegment
from core.transcript.store import TranscriptStore
from tests.conftest import MockLLM, MockSTT


@pytest.fixture
def env(tmp_path, mock_storage):
    engine = create_engine(f"sqlite:///{tmp_path / 'p.db'}", connect_args={"check_same_thread": False})
    from core.models import job, action_item, meeting, transcript, summary, task, prompt  # noqa: F401
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    meeting_id = uuid.uuid4()
    with Session() as s:
        s.add(Meeting(id=meeting_id, title="Atlas kickoff", date=datetime(2026, 3, 2)))
        s.commit()
    audio = b"fake-audio-bytes"
    audio_ref = f"meetings/{meeting_id}/audio/a.wav"
    mock_storage.upload(audio_ref, audio)
    stt_calls = {"n": 0}
    result = STTResult(text="", segments=[
        TranscriptSegment(0.0, 3.0, "Grace, can you migrate the schema by March 6?", -0.2),
        TranscriptSegment(3.0, 5.0, "Yes, I will finish it by March 6.", -0.3),
        TranscriptSegment(5.0, 8.0, "We chose North Wind for the launch.", -1.6),
    ], language="en", duration_seconds=8.0)

    class CountingSTT(MockSTT):
        def transcribe(self, *a, **k):
            stt_calls["n"] += 1
            return result

    llm = MockLLM(json.dumps({"s0002": "We chose Northwind for the launch."}))
    services = PipelineServices(Session, mock_storage, CountingSTT, llm_factory=lambda: llm,
                                diarize=lambda path, spans: ["SPEAKER_00", "SPEAKER_01", "SPEAKER_00"])
    runner = JobRunner(Session, build_stages(services), sleep=lambda s: None, backoff_seconds=(0,))
    return {"Session": Session, "runner": runner, "meeting_id": str(meeting_id), "audio_ref": audio_ref,
            "sha": hashlib.sha256(audio).hexdigest(), "storage": mock_storage, "stt_calls": stt_calls}


def _submit(env, **config):
    cfg = {"diarize": True, "llm_correction": True, "terms": {"North Wind": "Northwind"}, **config}
    return env["runner"].submit(env["meeting_id"], env["audio_ref"], env["sha"], cfg)


def test_full_pipeline_produces_traceable_versions_and_verified_items(env):
    job, _ = _submit(env)
    result = env["runner"].run(job["id"])
    assert result["status"] == "succeeded", result
    assert result["stages"]["index"]["status"] == "skipped"       # no RAG configured in this test
    store = TranscriptStore(env["storage"])
    manifest = store.manifest(env["meeting_id"], job["transcript_id"])
    assert [v["stage"] for v in manifest["versions"]] == ["raw", "dictionary", "llm"]
    raw = store.load(env["meeting_id"], job["transcript_id"], stage="raw")
    llm = store.latest(env["meeting_id"], job["transcript_id"])
    assert raw.segments[2].text == "We chose North Wind for the launch."           # original preserved
    assert llm.segments[2].text == "We chose Northwind for the launch."
    assert [s.speaker for s in raw.segments] == ["SPEAKER_00", "SPEAKER_01", "SPEAKER_00"]
    assert [(s.start, s.end) for s in llm.segments] == [(0.0, 3.0), (3.0, 5.0), (5.0, 8.0)]
    with env["Session"]() as s:
        items = [r.to_dict() for r in s.query(ActionItemRecord).all()]
    migration = next(i for i in items if "migrate" in i["task"].lower())
    assert migration["owner"] == "Grace" and migration["deadline"] == "March 6"
    assert migration["evidence_segment_ids"][0] == "s0000" and migration["start_time"] == 0.0


def test_rerunning_and_resubmitting_never_duplicates_outputs(env):
    job, created = _submit(env, summary=True)
    env["runner"].run(job["id"])
    again, created_again = _submit(env, summary=True)
    assert created and not created_again and again["id"] == job["id"]
    # Force every stage to run again (e.g. operator replays the job after a crash).
    with env["Session"]() as s:
        from core.models.job import ProcessingJob
        row = s.get(ProcessingJob, uuid.UUID(job["id"]))
        row.stages = {k: {"status": "pending", "attempts": 0} for k in row.stages}
        row.status = "queued"
        s.commit()
    assert env["runner"].run(job["id"])["status"] == "succeeded"
    assert env["stt_calls"]["n"] == 1                                   # raw version reused, STT not repeated
    with env["Session"]() as s:
        assert s.query(Summary).count() == 1
        n_items = s.query(ActionItemRecord).count()
    env["runner"].run(job["id"])
    with env["Session"]() as s:
        assert s.query(ActionItemRecord).count() == n_items
    manifest = TranscriptStore(env["storage"]).manifest(env["meeting_id"], job["transcript_id"])
    assert len(manifest["versions"]) == 3


def test_llm_outage_yields_partial_job_with_usable_transcript(env):
    class Down(MockLLM):
        def complete(self, messages, **kwargs):
            raise ConnectionError("connection refused")
    env["runner"].stages = build_stages(PipelineServices(
        env["Session"], env["storage"], lambda: MockSTT(), llm_factory=lambda: Down()))
    job, _ = _submit(env)
    result = env["runner"].run(job["id"])
    assert result["status"] == "partial" and result["error_stage"] == "llm_correction"
    assert result["stages"]["llm_correction"]["attempts"] == 3 and result["stages"]["llm_correction"]["transient"]
    assert result["stages"]["actions"]["status"] == "done"            # later stages still ran on v2
    assert set(result["partial_outputs"]) >= {"ingest", "stt", "dictionary", "actions"}


def test_corrupted_audio_fails_ingest_without_retries(env):
    env["storage"].upload(env["audio_ref"], b"tampered")
    job, _ = _submit(env)
    result = env["runner"].run(job["id"])
    assert result["status"] == "failed" and result["error_stage"] == "ingest"
    assert "checksum" in result["error"]
    assert result["stages"]["ingest"]["attempts"] == 1
