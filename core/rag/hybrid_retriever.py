from typing import Optional

from core.config import settings
from core.rag.bm25_retriever import BM25Retriever
from core.rag.schemas import RetrievedChunk


class HybridRetriever:
    def __init__(self, vector_store, embeddings):
        self.vector_store = vector_store
        self.embeddings = embeddings
        self.sparse = BM25Retriever()

    def search(
        self,
        question: str,
        workspace_id: str = "default",
        meeting_ids: Optional[list[str]] = None,
        top_k: int = settings.final_top_k,
    ) -> list[RetrievedChunk]:
        dense = self.vector_store.query(
            self.embeddings.embed_query(question), settings.dense_top_k, workspace_id, meeting_ids
        )
        sparse = self.sparse.search(
            question, self.vector_store.all(workspace_id, meeting_ids), settings.sparse_top_k
        )
        merged: dict[str, RetrievedChunk] = {}
        scores: dict[str, float] = {}
        for item in dense:
            merged[item.chunk_id] = item
            scores[item.chunk_id] = scores.get(item.chunk_id, 0.0) + 1 / (60 + (item.dense_rank or 999))
        for item in sparse:
            existing = merged.get(item.chunk_id)
            if existing:
                existing.sparse_rank = item.sparse_rank
            else:
                merged[item.chunk_id] = item
            scores[item.chunk_id] = scores.get(item.chunk_id, 0.0) + 1 / (60 + (item.sparse_rank or 999))
        ranked = sorted(merged.values(), key=lambda c: scores[c.chunk_id], reverse=True)[:top_k]
        for item in ranked:
            item.score = scores[item.chunk_id]
        return ranked
