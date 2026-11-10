from core.stt.base import BaseSTT, TranscriptSegment, STTResult
from core.stt.faster_whisper_client import FasterWhisperSTT
from core.stt.whisperx_cli import WhisperXDockerSTT


def create_stt() -> BaseSTT:
    """Construct the configured STT backend (used by stt_service on startup)."""
    from core.config import settings
    backend = (settings.stt_backend or "faster_whisper").lower()
    if backend == "whisperx":
        return WhisperXDockerSTT.from_settings()
    if backend in ("faster_whisper", "faster-whisper"):
        return FasterWhisperSTT.from_settings()
    raise ValueError(
        f"Unknown STT_BACKEND={settings.stt_backend!r} "
        "(expected 'faster_whisper' or 'whisperx')"
    )


__all__ = [
    "BaseSTT",
    "TranscriptSegment",
    "STTResult",
    "FasterWhisperSTT",
    "WhisperXDockerSTT",
    "create_stt",
]
