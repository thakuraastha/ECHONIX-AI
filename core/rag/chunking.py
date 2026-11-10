import hashlib
import re
from typing import Optional

from core.config import settings
from core.rag.schemas import SourceDocument, TextChunk

try:
    from langchain_text_splitters import RecursiveCharacterTextSplitter
except ImportError:  # pragma: no cover - dependency is present in production
    RecursiveCharacterTextSplitter = None


_TIMESTAMP = re.compile(
    r"^\s*(?:\[)?(?P<h>\d{1,2}):(?P<m>\d{2})(?::(?P<s>\d{2}(?:\.\d+)?))?(?:\])?\s*(?:[-–—]\s*)?(?P<speaker>[^:]{1,80}:)?"
)


def _seconds(match: re.Match) -> float:
    first = int(match.group("h"))
    second = int(match.group("m"))
    if match.group("s") is None:
        return first * 60 + second
    return first * 3600 + second * 60 + float(match.group("s"))


def _stable_id(document_id: str, index: int, text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return f"{document_id}:{index}:{digest}"


class TranscriptChunker:
    def __init__(self, chunk_size: int = settings.chunk_size, chunk_overlap: int = settings.chunk_overlap):
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self._splitter = (
            RecursiveCharacterTextSplitter(
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
                separators=["\n\n", "\n", ". ", "? ", "! ", "。", "？", "！", " ", ""],
            )
            if RecursiveCharacterTextSplitter
            else None
        )

    def split(self, document: SourceDocument) -> list[TextChunk]:
        text = document.text.strip()
        if not text:
            return []
        pieces = self._splitter.split_text(text) if self._splitter else self._fallback(text)
        chunks: list[TextChunk] = []
        cursor = 0
        lines = text.splitlines()
        timed_lines: list[tuple[int, float, Optional[str]]] = []
        offset = 0
        for line in lines:
            match = _TIMESTAMP.match(line)
            if match:
                speaker = match.group("speaker")
                timed_lines.append((offset, _seconds(match), speaker[:-1].strip() if speaker else None))
            offset += len(line) + 1

        for index, piece in enumerate(pieces):
            start = text.find(piece, cursor)
            if start < 0:
                start = cursor
            cursor = max(start + len(piece) - self.chunk_overlap, start)
            relevant = [item for item in timed_lines if start <= item[0] <= start + len(piece)]
            previous = [item for item in timed_lines if item[0] <= start]
            start_time = (relevant[0][1] if relevant else (previous[-1][1] if previous else None))
            end_time = relevant[-1][1] if relevant else start_time
            speakers = sorted({item[2] for item in relevant if item[2]})
            metadata = {
                **document.metadata,
                "document_id": document.document_id,
                "meeting_id": document.meeting_id or "",
                "title": document.title,
                "source_type": document.source_type,
                "workspace_id": document.workspace_id,
                "chunk_index": index,
                "start_time": start_time if start_time is not None else -1.0,
                "end_time": end_time if end_time is not None else -1.0,
                "speaker": ", ".join(speakers),
            }
            chunks.append(TextChunk(_stable_id(document.document_id, index, piece), document.document_id, piece, metadata))
        return chunks

    def _fallback(self, text: str) -> list[str]:
        step = max(1, self.chunk_size - self.chunk_overlap)
        return [text[i:i + self.chunk_size] for i in range(0, len(text), step)]
