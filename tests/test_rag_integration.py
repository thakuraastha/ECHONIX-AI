from unittest.mock import MagicMock, patch

import pytest

from core.rag.embeddings import EmbeddingService
from core.rag.schemas import TextChunk


def test_embedding_service_returns_384_dimensions():
    import numpy as np
    model = MagicMock()
    model.encode.return_value = np.zeros((2, 384), dtype=float)
    with patch("core.rag.embeddings._load_model", return_value=model):
        vectors = EmbeddingService().embed_documents(["one", "two"])
    assert len(vectors) == 2
    assert len(vectors[0]) == 384


def test_chroma_persists_filters_and_deletes(tmp_path):
    pytest.importorskip("chromadb")
    from core.rag.vector_store import ChromaVectorStore

    path = str(tmp_path / "chroma")
    store = ChromaVectorStore(path, "test_collection")
    chunks = [
        TextChunk("c1", "d1", "alpha release", {"document_id": "d1", "meeting_id": "m1", "workspace_id": "default"}),
        TextChunk("c2", "d2", "private plan", {"document_id": "d2", "meeting_id": "m2", "workspace_id": "other"}),
    ]
    store.upsert(chunks, [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])

    reopened = ChromaVectorStore(path, "test_collection")
    assert [item.chunk_id for item in reopened.all("default")] == ["c1"]
    assert reopened.query([1.0, 0.0, 0.0], 2, "default", ["m1"])[0].chunk_id == "c1"
    reopened.delete_document("d1")
    assert reopened.all("default") == []


def test_pipeline_skips_unchanged_document(tmp_path):
    pytest.importorskip("chromadb")
    from core.rag.rag_pipeline import RAGPipeline
    from core.rag.schemas import SourceDocument
    from core.rag.vector_store import ChromaVectorStore

    class FakeEmbeddings:
        def embed_documents(self, texts):
            return [[1.0, 0.0, 0.0] for _ in texts]

        def embed_query(self, text):
            return [1.0, 0.0, 0.0]

    pipeline = RAGPipeline(
        vector_store=ChromaVectorStore(str(tmp_path / "dedupe"), "dedupe_collection"),
        embeddings=FakeEmbeddings(),
        llm=MagicMock(),
    )
    document = SourceDocument("doc", "Meeting", "The release is Friday.", "meeting_transcript")
    assert pipeline.index_document(document) == 1
    assert pipeline.index_document(document) == 0
