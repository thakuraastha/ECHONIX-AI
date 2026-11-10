import re

from core.correction.dictionary import CorrectionDictionary
from core.llm.base import BaseLLM
from core.exceptions import CorrectionError

CORRECTION_SYSTEM_PROMPT = """You are a professional transcript-correction assistant for English and multilingual meeting records.

Correct the transcript according to these rules:
1. Fix speech-recognition errors, misspellings, and incorrect homophones.
2. Fix common recognition errors in mixed-language speech.
3. If a custom glossary is supplied, prefer its canonical terms.
4. Preserve the original meaning without adding or removing content.
5. Improve punctuation and readability.
6. Return only the corrected transcript, without commentary.

{dictionary_section}"""

CORRECTION_USER_PROMPT = """Correct the following meeting transcript:

{transcript}"""


def _clean_correction_response(value: str) -> str:
    """Keep only transcript text when a local model adds an explanation."""
    text = value.strip()
    text = re.sub(
        r"^(?:here(?:'s| is)\s+)?(?:the\s+)?corrected transcript\s*:\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.split(
        r"\n\s*(?:#{1,6}\s*)?(?:corrections?|changes?|improvements?)\s*:\s*\n",
        text,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    return text.strip()


class TranscriptCorrector:
    """
    Two-stage transcript correction:
    1. Apply dictionary substitutions (high-confidence proper nouns)
    2. LLM-based contextual correction for remaining errors
    """

    def __init__(self, llm: BaseLLM, dictionary: CorrectionDictionary | None = None) -> None:
        self.llm = llm
        self.dictionary = dictionary or CorrectionDictionary()

    def correct(self, transcript: str) -> str:
        """Correct a transcript using dictionary + LLM."""
        if not transcript.strip():
            return transcript

        # Stage 1: Apply dictionary corrections
        after_dict = self.dictionary.apply(transcript)

        # Stage 2: LLM contextual correction
        dictionary_section = ""
        if len(self.dictionary) > 0:
            dictionary_section = f"Custom glossary (use these canonical terms):\n{self.dictionary.to_prompt_hint()}"

        system_prompt = CORRECTION_SYSTEM_PROMPT.format(
            dictionary_section=dictionary_section
        ).strip()

        try:
            corrected = self.llm.chat(
                system_prompt=system_prompt,
                user_message=CORRECTION_USER_PROMPT.format(transcript=after_dict),
            )
            return _clean_correction_response(corrected)
        except Exception as e:
            raise CorrectionError(f"LLM correction failed: {e}") from e
