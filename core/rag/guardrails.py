import re

from core.config import settings


_INJECTION_PATTERNS = [
    re.compile(r"ignore (?:all |any )?(?:previous|prior|system) instructions", re.I),
    re.compile(r"(?:system|developer)\s*prompt", re.I),
    re.compile(r"do not follow (?:the )?(?:rules|instructions)", re.I),
]


def validate_question(question: str) -> str:
    cleaned = question.strip()
    if not cleaned:
        raise ValueError("question cannot be empty")
    if len(cleaned) > settings.rag_max_question_chars:
        raise ValueError(f"question exceeds {settings.rag_max_question_chars} characters")
    return cleaned


def sanitize_source(text: str) -> str:
    sanitized = text
    for pattern in _INJECTION_PATTERNS:
        sanitized = pattern.sub("[potential prompt injection removed]", sanitized)
    return sanitized
