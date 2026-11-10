from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class TranscriptSegment:
    start: float   # seconds
    end: float     # seconds
    text: str
    confidence: float = 0.0


@dataclass
class STTResult:
    text: str                              # Full concatenated transcript
    segments: list[TranscriptSegment] = field(default_factory=list)
    language: str = "en"
    duration_seconds: float = 0.0


class BaseSTT(ABC):
    """Abstract STT interface. Swap implementations (Whisper, WhisperX, NVIDIA Riva, etc.)."""

    @abstractmethod
    def transcribe(
        self,
        audio_path: str,
        language: str = "en",
        hotwords: list[str] | None = None,
        initial_prompt: str | None = None,
    ) -> STTResult:
        """Transcribe audio file at audio_path.

        hotwords: optional list of phrases to bias recognition toward (e.g. proper nouns).
                  Not all backends support this; unsupported backends should ignore.
        initial_prompt: optional context text fed as decoder prefix (e.g. "This is an English project meeting.").
        """
