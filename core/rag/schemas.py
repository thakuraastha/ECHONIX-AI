from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class SourceDocument:
    document_id: str
    title: str
    text: str
    source_type: str
    meeting_id: Optional[str] = None
    workspace_id: str = "default"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class TextChunk:
    chunk_id: str
    document_id: str
    text: str
    metadata: dict[str, Any]


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: str
    text: str
    metadata: dict[str, Any]
    score: float
    dense_rank: Optional[int] = None
    sparse_rank: Optional[int] = None


@dataclass
class GenerationResult:
    text: str
    model: str
    latency_ms: int
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
