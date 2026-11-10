from core.rag.chunking import TranscriptChunker
from core.rag.grounding_validator import GroundingValidator
from core.rag.model_router import ModelRouter
from core.rag.query_classifier import QueryClassifier
from core.rag.schemas import RetrievedChunk, SourceDocument


def test_transcript_chunking_preserves_timestamp_and_speaker():
    document = SourceDocument(
        document_id="doc-1",
        meeting_id="meeting-1",
        title="Planning",
        source_type="meeting_transcript",
        text="[00:01] Alice: We will ship Friday.\n[00:12] Bob: I will own the API tests.",
    )
    chunks = TranscriptChunker(chunk_size=200, chunk_overlap=10).split(document)
    assert len(chunks) == 1
    assert chunks[0].metadata["start_time"] == 1.0
    assert chunks[0].metadata["end_time"] == 12.0
    assert chunks[0].metadata["speaker"] == "Alice, Bob"
    assert chunks[0].metadata["meeting_id"] == "meeting-1"


def test_chunk_ids_are_deterministic():
    doc = SourceDocument("doc", "Title", "A sentence. " * 100, "meeting_transcript")
    chunker = TranscriptChunker(chunk_size=100, chunk_overlap=10)
    assert [c.chunk_id for c in chunker.split(doc)] == [c.chunk_id for c in chunker.split(doc)]


def test_query_classifier_and_model_router():
    classifier = QueryClassifier()
    assert classifier.classify("Who owns the API task?") == "simple"
    assert classifier.classify("How did the plan change across three meetings?") == "complex"
    router = ModelRouter()
    assert router.select("auto", "simple")
    assert router.select("phi", "medium") == router.MODELS["phi"]


def test_grounding_validator_refuses_without_sources():
    assert GroundingValidator().validate("A confident claim.", []) == "INSUFFICIENT_EVIDENCE"


def test_grounding_validator_accepts_lexically_supported_claim():
    source = RetrievedChunk("c1", "d1", "Alice owns the API tests due Friday.", {}, 1.0)
    status = GroundingValidator().validate("Alice owns the API tests due Friday.", [source])
    assert status == "SUPPORTED"
