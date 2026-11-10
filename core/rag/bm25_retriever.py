import re

from core.rag.schemas import RetrievedChunk


def tokenize(text: str) -> list[str]:
    return re.findall(r"[\w'-]+", text.lower(), flags=re.UNICODE)


class BM25Retriever:
    def search(self, question: str, chunks: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
        if not chunks:
            return []
        from rank_bm25 import BM25Okapi
        corpus = [tokenize(c.text) for c in chunks]
        scores = BM25Okapi(corpus).get_scores(tokenize(question))
        ranked = sorted(enumerate(scores), key=lambda pair: pair[1], reverse=True)[:top_k]
        result = []
        for rank, (index, score) in enumerate(ranked, 1):
            chunk = chunks[index]
            result.append(RetrievedChunk(
                chunk.chunk_id, chunk.document_id, chunk.text, chunk.metadata,
                float(score), sparse_rank=rank,
            ))
        return result
