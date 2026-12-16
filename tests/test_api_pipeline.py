"""API tests: resumable uploads, idempotent jobs, transcript versions, speakers, auth, deletion."""
import hashlib
import uuid

import anyio

from core.config import settings
from core.models.job import ProcessingJob
from core.transcript.schema import Segment, TranscriptVersion
from core.transcript.store import TranscriptStore

AUDIO = b"RIFF" + bytes(range(256)) * 40


def _meeting(client):
    return client.post("/meetings", json={"title": "Atlas", "date": "2026-03-02"}).json()["id"]


def _upload(client, meeting_id, data=AUDIO, chunk=1000):
    digest = hashlib.sha256(data).hexdigest()
    init = client.post("/api/uploads", json={"meeting_id": meeting_id, "filename": "rec.wav",
                                             "size": len(data), "sha256": digest})
    assert init.status_code == 201
    upload_id = init.json()["upload_id"]
    offset = 0
    while offset < len(data):
        r = client.put(f"/api/uploads/{upload_id}?offset={offset}", content=data[offset:offset + chunk])
        assert r.status_code == 200
        offset = r.json()["offset"]
    done = client.post(f"/api/uploads/{upload_id}/complete")
    assert done.status_code == 200
    return upload_id, done.json()["audio_ref"], digest


def test_interrupted_upload_resumes_from_server_offset(api_client):
    meeting_id = _meeting(api_client)
    digest = hashlib.sha256(AUDIO).hexdigest()
    upload_id = api_client.post("/api/uploads", json={"meeting_id": meeting_id, "filename": "rec.wav",
                                                      "size": len(AUDIO), "sha256": digest}).json()["upload_id"]
    api_client.put(f"/api/uploads/{upload_id}?offset=0", content=AUDIO[:3000])
    # Connection drops; the client retries an old chunk with a stale offset.
    stale = api_client.put(f"/api/uploads/{upload_id}?offset=1000", content=AUDIO[1000:2000])
    assert stale.status_code == 409 and stale.json()["detail"]["offset"] == 3000
    # Completing early is refused, then the client resumes from the server's offset.
    assert api_client.post(f"/api/uploads/{upload_id}/complete").status_code == 409
    offset = api_client.get(f"/api/uploads/{upload_id}").json()["offset"]
    api_client.put(f"/api/uploads/{upload_id}?offset={offset}", content=AUDIO[offset:])
    done = api_client.post(f"/api/uploads/{upload_id}/complete").json()
    assert done["sha256"] == digest
    assert api_client.post(f"/api/uploads/{upload_id}/complete").json()["already_completed"] is True


def test_checksum_mismatch_discards_upload(api_client):
    meeting_id = _meeting(api_client)
    upload_id = api_client.post("/api/uploads", json={"meeting_id": meeting_id, "filename": "rec.wav",
                                                      "size": len(AUDIO), "sha256": "0" * 64}).json()["upload_id"]
    api_client.put(f"/api/uploads/{upload_id}?offset=0", content=AUDIO)
    assert api_client.post(f"/api/uploads/{upload_id}/complete").status_code == 422
    assert api_client.get(f"/api/uploads/{upload_id}").json()["offset"] == 0


def test_duplicate_job_submission_is_idempotent(api_client):
    meeting_id = _meeting(api_client)
    _, audio_ref, digest = _upload(api_client, meeting_id)
    body = {"audio_ref": audio_ref, "sha256": digest, "config": {"llm_correction": False}}
    first = api_client.post(f"/api/meetings/{meeting_id}/jobs", json=body)
    second = api_client.post(f"/api/meetings/{meeting_id}/jobs", json=body)
    assert first.status_code == 202 and second.status_code == 200
    assert first.json()["id"] == second.json()["id"] and second.json()["duplicate_submission"]
    assert api_client._celery_pipeline.send_task.call_count == 1   # dispatched once

    async def count():
        from sqlalchemy import func, select
        async with api_client._sessionmaker() as s:
            return (await s.execute(select(func.count()).select_from(ProcessingJob))).scalar()
    assert anyio.run(count) == 1
    jobs = api_client.get(f"/api/meetings/{meeting_id}/jobs").json()
    assert jobs[0]["submissions"] == 2


def test_job_rejects_audio_from_another_meeting(api_client):
    a, b = _meeting(api_client), _meeting(api_client)
    _, audio_ref, digest = _upload(api_client, a)
    r = api_client.post(f"/api/meetings/{b}/jobs", json={"audio_ref": audio_ref, "sha256": digest})
    assert r.status_code == 404


def test_versions_diff_and_speaker_assignment(api_client, mock_storage):
    meeting_id = _meeting(api_client)
    _, audio_ref, digest = _upload(api_client, meeting_id)
    job = api_client.post(f"/api/meetings/{meeting_id}/jobs", json={"audio_ref": audio_ref, "sha256": digest}).json()
    store = TranscriptStore(mock_storage)
    v1 = TranscriptVersion(meeting_id, 1, "raw", [Segment("s0000", 0.0, 2.0, "north wind ships", "SPEAKER_00"),
                                                  Segment("s0001", 2.0, 4.0, "I will do it", "SPEAKER_01")])
    store.save(meeting_id, job["transcript_id"], v1)
    v2 = v1.derive("dictionary", [Segment("s0000", 0.0, 2.0, "Northwind ships", "SPEAKER_00"), v1.segments[1]], [])
    store.save(meeting_id, job["transcript_id"], v2)

    manifest = api_client.get(f"/api/meetings/{meeting_id}/transcript-versions").json()
    assert [v["stage"] for v in manifest["versions"]] == ["raw", "dictionary"]
    diff = api_client.get(f"/api/meetings/{meeting_id}/transcript-diff?base=1").json()
    assert diff["changed_segments"] == [{"segment_id": "s0000", "start": 0.0, "end": 2.0, "before": "north wind ships",
                                         "after": "Northwind ships", "speaker_before": "SPEAKER_00",
                                         "speaker_after": "SPEAKER_00"}]
    r = api_client.post(f"/api/meetings/{meeting_id}/speakers", json={"names": {"SPEAKER_01": "Grace"}})
    assert r.status_code == 201 and r.json()["version"] == "v3_human"
    v3 = api_client.get(f"/api/meetings/{meeting_id}/transcript-versions/3").json()
    assert v3["segments"][1]["speaker_name"] == "Grace" and v3["segments"][1]["speaker_source"] == "user"
    assert v3["segments"][1]["speaker"] == "SPEAKER_01"           # original label kept
    assert api_client.get(f"/api/meetings/{meeting_id}/transcript-versions/1").json()["segments"][1]["speaker_name"] is None


def test_resume_only_resets_failed_stages(api_client):
    meeting_id = _meeting(api_client)
    _, audio_ref, digest = _upload(api_client, meeting_id)
    job = api_client.post(f"/api/meetings/{meeting_id}/jobs", json={"audio_ref": audio_ref, "sha256": digest}).json()
    assert api_client.post(f"/api/jobs/{job['id']}/resume").status_code == 409   # still queued

    async def fail_summary():
        async with api_client._sessionmaker() as s:
            row = await s.get(ProcessingJob, uuid.UUID(job["id"]))
            stages = row.stages
            stages["stt"] = {"status": "done", "attempts": 1}
            stages["summary"] = {"status": "failed", "attempts": 3, "error": "timeout"}
            row.stages, row.status, row.error_stage = stages, "partial", "summary"
            await s.commit()
    anyio.run(fail_summary)
    resumed = api_client.post(f"/api/jobs/{job['id']}/resume").json()
    assert resumed["reset_stages"] == ["summary"]
    assert resumed["stages"]["stt"]["status"] == "done"
    assert resumed["stages"]["summary"]["previous_error"] == "timeout"


def test_api_key_protects_api_and_storage(api_client, monkeypatch):
    monkeypatch.setattr(settings, "api_key", "s3cret")
    assert api_client.get("/meetings").status_code == 401
    assert api_client.get("/storage/meetings/x/audio/a.wav").status_code == 401
    assert api_client.get("/meetings", headers={"X-API-Key": "s3cret"}).status_code == 200
    assert api_client.get("/meetings", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert api_client.get("/health").status_code == 200
    assert api_client.get("/").status_code == 200


def test_delete_meeting_removes_all_derived_data(api_client, mock_storage):
    meeting_id = _meeting(api_client)
    _, audio_ref, digest = _upload(api_client, meeting_id)
    job = api_client.post(f"/api/meetings/{meeting_id}/jobs", json={"audio_ref": audio_ref, "sha256": digest}).json()
    TranscriptStore(mock_storage).save(meeting_id, job["transcript_id"],
                                       TranscriptVersion(meeting_id, 1, "raw", [Segment("s0000", 0, 1, "hi")]))
    assert any(k.startswith(f"meetings/{meeting_id}/") for k in mock_storage._data)
    assert api_client.delete(f"/meetings/{meeting_id}").status_code == 204
    assert not any(k.startswith(f"meetings/{meeting_id}/") for k in mock_storage._data)
    assert api_client.get(f"/api/meetings/{meeting_id}/jobs").json() == []


def test_privacy_endpoint_reports_external_processing(api_client, monkeypatch):
    monkeypatch.setattr(settings, "llm_model", "gpt-4o")
    monkeypatch.setattr(settings, "llm_base_url", "")
    body = api_client.get("/api/privacy/processing").json()
    assert body["correction_summary_llm"]["location"] == "EXTERNAL provider API"
    assert body["embeddings"]["location"].startswith("in process")
