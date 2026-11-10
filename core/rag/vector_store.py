from pathlib import Path
from typing import Any, Optional

from core.config import settings
from core.rag.schemas import RetrievedChunk, TextChunk


class ChromaVectorStore:
    def __init__(self, path: str = settings.chroma_path, collection_name: str = settings.chroma_collection):
        import chromadb
        Path(path).mkdir(parents=True, exist_ok=True)
        self.client = chromadb.PersistentClient(path=path)
        self.collection = self.client.get_or_create_collection(
            name=collection_name,
            metadata={"hnsw:space": "cosine", "embedding_model": settings.embedding_model},
        )

    def upsert(self, chunks: list[TextChunk], embeddings: list[list[float]]) -> int:
        if not chunks:
            return 0
        self.collection.upsert(
            ids=[c.chunk_id for c in chunks],
            documents=[c.text for c in chunks],
            metadatas=[c.metadata for c in chunks],
            embeddings=embeddings,
        )
        return len(chunks)

    def delete_document(self, document_id: str) -> None:
        self.collection.delete(where={"document_id": document_id})

    def document_chunks(self, document_id: str) -> list[dict[str, Any]]:
        data = self.collection.get(where={"document_id": document_id}, include=["metadatas"])
        return [
            {"chunk_id": chunk_id, "metadata": metadata}
            for chunk_id, metadata in zip(data.get("ids", []), data.get("metadatas", []))
        ]

    def delete_ids(self, chunk_ids: list[str]) -> None:
        if chunk_ids:
            self.collection.delete(ids=chunk_ids)

    def delete_meeting(self, meeting_id: str) -> None:
        self.collection.delete(where={"meeting_id": meeting_id})

    def all(self, workspace_id: str = "default", meeting_ids: Optional[list[str]] = None) -> list[RetrievedChunk]:
        data = self.collection.get(include=["documents", "metadatas"])
        results = []
        for cid, text, metadata in zip(data.get("ids", []), data.get("documents", []), data.get("metadatas", [])):
            if metadata.get("workspace_id") != workspace_id:
                continue
            if meeting_ids and metadata.get("meeting_id") not in meeting_ids:
                continue
            results.append(RetrievedChunk(cid, metadata.get("document_id", ""), text, metadata, 0.0))
        return results

    def query(
        self,
        embedding: list[float],
        top_k: int,
        workspace_id: str = "default",
        meeting_ids: Optional[list[str]] = None,
    ) -> list[RetrievedChunk]:
        where: dict[str, Any] = {"workspace_id": workspace_id}
        if meeting_ids:
            meeting_filter: dict[str, Any] = {"meeting_id": {"$in": meeting_ids}}
            where = {"$and": [where, meeting_filter]}
        data = self.collection.query(
            query_embeddings=[embedding],
            n_results=max(1, top_k),
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        results = []
        for rank, (cid, text, metadata, distance) in enumerate(zip(
            data.get("ids", [[]])[0], data.get("documents", [[]])[0],
            data.get("metadatas", [[]])[0], data.get("distances", [[]])[0],
        ), 1):
            results.append(RetrievedChunk(
                cid, metadata.get("document_id", ""), text, metadata,
                score=1.0 - float(distance), dense_rank=rank,
            ))
        return results

    def inspect(self, meeting_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {"limit": limit, "include": ["documents", "metadatas"]}
        if meeting_id:
            kwargs["where"] = {"meeting_id": meeting_id}
        data = self.collection.get(**kwargs)
        return [
            {"chunk_id": cid, "text": text, "metadata": metadata}
            for cid, text, metadata in zip(data.get("ids", []), data.get("documents", []), data.get("metadatas", []))
        ]
