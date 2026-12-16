import logging
from datetime import datetime, timezone

from core.rag.rag_pipeline import RAGPipeline
from core.rag.schemas import SourceDocument

logger = logging.getLogger(__name__)


def index_transcript(
    transcript,
    meeting,
    storage,
    pipeline: RAGPipeline | None = None,
) -> int:
    from core.transcript.store import TranscriptStore
    try:
        version = TranscriptStore(storage).latest(str(transcript.meeting_id), str(transcript.id))
    except Exception:
        version = None
    if version is not None:
        # Structured path: exact segment timestamps, speakers and version id travel with every chunk.
        return (pipeline or RAGPipeline()).index_transcript_version(
            version, transcript_id=str(transcript.id), meeting_id=str(transcript.meeting_id),
            title=meeting.title, meeting_date=meeting.date.strftime("%Y-%m-%d") if meeting.date else None)
    ref = transcript.corrected_ref or transcript.raw_ref
    if not ref:
        return 0
    text = storage.download(ref).decode("utf-8")
    document = SourceDocument(
        document_id=str(transcript.id),
        meeting_id=str(transcript.meeting_id),
        title=meeting.title,
        text=text,
        source_type="meeting_transcript",
        metadata={
            "transcript_id": str(transcript.id),
            "language": transcript.language,
            "created_at": (transcript.created_at or datetime.now(timezone.utc)).isoformat(),
            "version": 1,
        },
    )
    return (pipeline or RAGPipeline()).index_document(document)


def index_transcript_safely(transcript, meeting, storage) -> int:
    """Best-effort hook: transcript persistence must survive an indexing outage."""
    try:
        return index_transcript(transcript, meeting, storage)
    except Exception:
        logger.exception("Transcript %s was saved but RAG indexing failed", transcript.id)
        return 0


def delete_meeting_index_safely(meeting_id: str) -> None:
    try:
        RAGPipeline().vector_store.delete_meeting(meeting_id)
    except Exception:
        logger.exception("Meeting %s was deleted but its RAG index cleanup failed", meeting_id)
