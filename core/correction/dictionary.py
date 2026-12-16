import csv
import json
import re
from pathlib import Path


class CorrectionDictionary:
    """
    Manages a correction dictionary for transcript post-processing.
    Dictionary entries: wrong_term -> correct_term (exact string replacement).

    Handles the common case of STT errors for proper nouns, technical terms,
    company names, and people names that LLM may not reliably fix.
    """

    def __init__(self) -> None:
        self._entries: dict[str, str] = {}

    def add(self, wrong: str, correct: str) -> None:
        """Add a single correction entry."""
        self._entries[wrong] = correct

    def remove(self, wrong: str) -> None:
        """Remove a correction entry."""
        self._entries.pop(wrong, None)

    @staticmethod
    def _key_pattern(key: str) -> str:
        """Match ASCII terms on word boundaries so "Al" never rewrites "Also".

        Non-ASCII (e.g. CJK) terms keep substring matching because those
        scripts do not separate words with spaces.
        """
        escaped = re.escape(key)
        if key.isascii():
            left = r"(?<![\w])" if key[:1].isalnum() else ""
            right = r"(?![\w])" if key[-1:].isalnum() else ""
            return f"{left}{escaped}{right}"
        return escaped

    def _compiled(self):
        sorted_keys = sorted(self._entries, key=len, reverse=True)
        return re.compile("|".join(self._key_pattern(k) for k in sorted_keys))

    def apply(self, text: str) -> str:
        """Apply all dictionary corrections to text (single-pass, longest match first)."""
        return self.apply_with_trace(text)[0]

    def apply_with_trace(self, text: str) -> tuple[str, list[str]]:
        """Apply corrections and return the rules that fired (``wrong→correct``)."""
        if not self._entries:
            return text, []
        fired: list[str] = []

        def _sub(match: re.Match) -> str:
            wrong = match.group(0)
            correct = self._entries[wrong]
            if wrong != correct:
                fired.append(f"{wrong}→{correct}")
            return correct

        return self._compiled().sub(_sub, text), fired

    def canonical_terms(self) -> set[str]:
        """Lower-cased words of canonical glossary terms (allowed name changes)."""
        terms: set[str] = set()
        for correct in self._entries.values():
            terms.update(w.lower() for w in re.findall(r"[A-Za-z][A-Za-z'-]*", correct))
        return terms

    def load_csv(self, path: str | Path) -> None:
        """
        Load from CSV with columns: wrong,correct
        Supports BOM and various encodings common in Windows environments.
        """
        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                wrong = row.get("wrong", "").strip()
                correct = row.get("correct", "").strip()
                if wrong and correct:
                    self._entries[wrong] = correct

    def load_json(self, path: str | Path) -> None:
        """
        Load from JSON: {"wrong_term": "correct_term", ...}
        """
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for wrong, correct in data.items():
            if isinstance(correct, str):
                self._entries[wrong] = correct

    def to_prompt_hint(self) -> str:
        """Format dictionary as a hint string for LLM correction prompts."""
        if not self._entries:
            return ""
        lines = [f"- {wrong} → {correct}" for wrong, correct in self._entries.items()]
        return "\n".join(lines)

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, item: str) -> bool:
        return item in self._entries
