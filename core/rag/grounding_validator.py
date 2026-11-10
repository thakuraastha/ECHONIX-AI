import re

from core.rag.schemas import RetrievedChunk


class GroundingValidator:
    def validate(self, answer: str, sources: list[RetrievedChunk]) -> str:
        if not sources:
            return "INSUFFICIENT_EVIDENCE"
        if not answer.strip():
            return "UNSUPPORTED"
        source_words = set(re.findall(r"[\w'-]+", " ".join(s.text for s in sources).lower()))
        claims = [c.strip() for c in re.split(r"(?<=[.!?])\s+", answer) if len(c.split()) >= 4]
        if not claims:
            return "PARTIALLY_SUPPORTED"
        supported = 0
        for claim in claims:
            words = set(re.findall(r"[\w'-]+", claim.lower()))
            content = {w for w in words if len(w) > 3}
            if not content or len(content & source_words) / len(content) >= 0.45:
                supported += 1
        ratio = supported / len(claims)
        if ratio >= 0.8:
            return "SUPPORTED"
        if ratio >= 0.4:
            return "PARTIALLY_SUPPORTED"
        return "UNSUPPORTED"
