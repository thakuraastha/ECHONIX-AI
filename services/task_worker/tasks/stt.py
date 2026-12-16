import uuid
import tempfile
import os
import mimetypes
from typing import Optional

from core.config import settings
from core.database import get_session
from core.models.task import Task, TaskStatus
from core.models.transcript import Transcript
from core.stt.http_client import HTTPSTTClient
from core.storage import get_storage
from core.models.meeting import Meeting
from core.rag.indexing import index_transcript_safely
from core.youtube import download_youtube_audio
from core.transcript.schema import STAGE_RAW, TranscriptVersion, segments_from_stt
from core.transcript.store import TranscriptStore


def _persist_structured(storage, meeting_id: str, transcript_id: str, result) -> str:
    """Store the immutable v1 raw version and a timestamped text view; return the text key."""
    version = TranscriptVersion(str(meeting_id), 1, STAGE_RAW, segments_from_stt(result.segments, str(meeting_id)),
                                language=result.language, duration_seconds=result.duration_seconds,
                                producer={"stt": "stt_service"})
    store = TranscriptStore(storage)
    if store.load(str(meeting_id), str(transcript_id), stage=STAGE_RAW) is None:
        store.save(str(meeting_id), str(transcript_id), version)
    key = f"{TranscriptStore.prefix(str(meeting_id), str(transcript_id))}/raw.txt"
    storage.upload(key, version.render_timestamped().encode("utf-8"), "text/plain")
    return key
from services.task_worker.celery_app import celery_app


@celery_app.task(name="services.task_worker.tasks.stt.run_stt", bind=True)
def run_stt(
    self,
    task_id: str,
    transcript_id: str,
    audio_key: str,
    language: str = "en",
    stt_url: Optional[str] = None,
    hotwords: Optional[list[str]] = None,
    initial_prompt: Optional[str] = None,
):
    """Download audio from storage, run STT, store raw transcript.

    hotwords / initial_prompt: optional per-call overrides. Fall back to
    settings.stt_hotwords / settings.stt_initial_prompt when not provided.
    """
    _task_id = uuid.UUID(task_id)
    _transcript_id = uuid.UUID(transcript_id)

    storage = get_storage()
    _stt_url = stt_url or settings.stt_service_url
    stt = HTTPSTTClient(base_url=_stt_url)

    # Apply env-level defaults at the topmost layer so both backends see the same thing.
    if hotwords is None and settings.stt_hotwords:
        hotwords = [w.strip() for w in settings.stt_hotwords.split(",") if w.strip()]
    if initial_prompt is None and settings.stt_initial_prompt:
        initial_prompt = settings.stt_initial_prompt

    with get_session() as session:
        task = session.get(Task, _task_id)
        task.status = TaskStatus.RUNNING

    try:
        audio_data = storage.download(audio_key)

        suffix = os.path.splitext(audio_key)[1] or ".audio"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(audio_data)
            tmp_path = tmp.name

        try:
            result = stt.transcribe(
                tmp_path,
                language=language,
                hotwords=hotwords,
                initial_prompt=initial_prompt,
            )
        finally:
            os.unlink(tmp_path)

        # Extract meeting_id from audio_key: meetings/{uuid}/audio/filename
        parts = audio_key.split("/")
        meeting_id = parts[1] if len(parts) > 1 else "unknown"
        raw_key = _persist_structured(storage, meeting_id, transcript_id, result)

        with get_session() as session:
            transcript = session.get(Transcript, _transcript_id)
            transcript.raw_ref = raw_key
            transcript.language = result.language
            transcript.duration_seconds = result.duration_seconds

            task = session.get(Task, _task_id)
            task.status = TaskStatus.DONE
            task.output_ref = raw_key

        with get_session() as session:
            transcript = session.get(Transcript, _transcript_id)
            meeting = session.get(Meeting, transcript.meeting_id)
            index_transcript_safely(transcript, meeting, storage)

    except Exception as e:
        with get_session() as session:
            task = session.get(Task, _task_id)
            task.status = TaskStatus.FAILED
            task.error = str(e)
        raise


@celery_app.task(name="services.task_worker.tasks.stt.run_youtube_stt", bind=True)
def run_youtube_stt(
    self,
    task_id: str,
    transcript_id: str,
    youtube_url: str,
    language: str = "en",
    stt_url: Optional[str] = None,
    hotwords: Optional[list[str]] = None,
    initial_prompt: Optional[str] = None,
):
    """Download one YouTube video's audio, transcribe it, and index the result."""
    _task_id = uuid.UUID(task_id)
    _transcript_id = uuid.UUID(transcript_id)

    storage = get_storage()
    _stt_url = stt_url or settings.stt_service_url
    stt = HTTPSTTClient(base_url=_stt_url)

    if hotwords is None and settings.stt_hotwords:
        hotwords = [word.strip() for word in settings.stt_hotwords.split(",") if word.strip()]
    if initial_prompt is None and settings.stt_initial_prompt:
        initial_prompt = settings.stt_initial_prompt

    with get_session() as session:
        task = session.get(Task, _task_id)
        task.status = TaskStatus.RUNNING

    try:
        with tempfile.TemporaryDirectory(prefix="echonix-youtube-") as tmp_dir:
            audio_path, metadata = download_youtube_audio(youtube_url, tmp_dir)
            suffix = audio_path.suffix or ".audio"

            with get_session() as session:
                transcript = session.get(Transcript, _transcript_id)
                meeting_id = transcript.meeting_id

            video_id = metadata["id"].replace("/", "_")
            audio_key = f"meetings/{meeting_id}/audio/youtube_{video_id}{suffix}"
            content_type = mimetypes.guess_type(audio_path.name)[0] or "application/octet-stream"
            storage.upload(audio_key, audio_path.read_bytes(), content_type)

            with get_session() as session:
                transcript = session.get(Transcript, _transcript_id)
                transcript.audio_ref = audio_key

            result = stt.transcribe(
                str(audio_path),
                language=language,
                hotwords=hotwords,
                initial_prompt=initial_prompt,
            )

        raw_key = _persist_structured(storage, meeting_id, transcript_id, result)

        with get_session() as session:
            transcript = session.get(Transcript, _transcript_id)
            transcript.raw_ref = raw_key
            transcript.language = result.language
            transcript.duration_seconds = result.duration_seconds

            task = session.get(Task, _task_id)
            task.status = TaskStatus.DONE
            task.output_ref = raw_key

        with get_session() as session:
            transcript = session.get(Transcript, _transcript_id)
            meeting = session.get(Meeting, transcript.meeting_id)
            index_transcript_safely(transcript, meeting, storage)

    except Exception as e:
        with get_session() as session:
            task = session.get(Task, _task_id)
            task.status = TaskStatus.FAILED
            task.error = str(e)
        raise
