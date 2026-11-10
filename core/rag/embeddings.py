from functools import lru_cache
from typing import Iterable

from core.config import settings


@lru_cache(maxsize=2)
def _load_model(model_name: str):
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(model_name)


class EmbeddingService:
    def __init__(self, model_name: str = settings.embedding_model, batch_size: int = settings.embedding_batch_size):
        self.model_name = model_name
        self.batch_size = batch_size

    @property
    def model(self):
        return _load_model(self.model_name)

    def embed_documents(self, texts: Iterable[str]) -> list[list[float]]:
        values = list(texts)
        if not values:
            return []
        result = self.model.encode(
            values,
            batch_size=self.batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        vectors = result.tolist()
        if self.model_name == "all-MiniLM-L6-v2" and any(len(vector) != 384 for vector in vectors):
            raise ValueError("all-MiniLM-L6-v2 must produce 384-dimensional embeddings")
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]
