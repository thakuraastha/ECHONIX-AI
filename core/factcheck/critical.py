"""Detection of fact-bearing tokens: numbers, dates, names and negations.

These are the tokens whose silent alteration changes the meaning of a meeting
record ("$40,000" → "$14,000", "Thursday" → "Tuesday", "can" → "can't").  The
same extractor is used by the correction guard, the claim-support checker and
the evaluation metrics so that all three agree on what a "critical fact" is.
"""
from __future__ import annotations

import re
import unicodedata

NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
SCALE_WORDS = {"hundred": 100, "thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
ORDINAL_WORDS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
    "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13,
    "fourteenth": 14, "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18,
    "nineteenth": 19, "twentieth": 20, "thirtieth": 30,
}
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
RELATIVE_DATES = ("today", "tomorrow", "yesterday", "tonight", "eod", "eow", "noon", "midnight")
NEGATIONS = ("not", "no", "never", "cannot", "can't", "won't", "don't", "doesn't", "didn't",
             "isn't", "aren't", "wasn't", "weren't", "shouldn't", "wouldn't", "couldn't", "nobody", "none")
# Capitalised words that start sentences or are otherwise not names.
_NOT_NAMES = {
    "i", "i'll", "i'm", "i've", "i'd", "ok", "okay", "yes", "no", "so", "and", "but", "the", "a", "an", "we",
    "we'll", "we're", "it", "it's", "that", "this", "let's", "let", "well", "also", "then", "if", "what",
    "when", "who", "why", "how", "can", "could", "should", "would", "will", "do", "does", "did", "is",
    "are", "was", "were", "our", "my", "you", "your", "they", "he", "she", "thanks", "thank", "right",
    "sure", "great", "good", "hi", "hello", "actually", "sorry", "please", "just", "maybe", "now",
    "one", "two", "first", "next", "agreed", "fine", "yeah", "hmm", "um", "uh", "all", "there", "here",
    "for", "in", "on", "at", "to", "of", "by", "with", "from", "as", "or", "not", "until", "after",
    "before", "since", "because", "those", "these", "any", "some", "no.", "q", "source", "answer",
    "according", "roughly", "approximately", "around", "about", "based", "however", "additionally", "both",
    "during", "regarding", "unfortunately", "currently", "initially", "finally", "later", "earlier", "overall",
    "therefore", "meanwhile", "instead", "speaker", "unknown", "evidence", "meeting", "summary", "note",
} | set(MONTHS) | set(WEEKDAYS)

_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*|\d[\d,]*(?:\.\d+)?%?|\$\d[\d,]*(?:\.\d+)?")


def normalize_unicode(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')


def words_to_number(tokens: list[str]) -> int | None:
    """Parse a run of English number words ("forty two thousand") into an int."""
    if not tokens:
        return None
    total, current, seen = 0, 0, False
    for raw in tokens:
        token = raw.lower().strip(",.")
        if token in ("and", "a") and seen:
            continue
        if token in NUMBER_WORDS:
            current += NUMBER_WORDS[token]
            seen = True
        elif token == "hundred" and seen:
            current *= 100
        elif token in SCALE_WORDS and seen:
            total += current * SCALE_WORDS[token]
            current = 0
        else:
            return None
    return total + current if seen else None


def extract_numbers(text: str) -> list[str]:
    """Return canonical numeric values found in text (digits, number words, ordinals, percents)."""
    text = normalize_unicode(text)
    values: list[str] = []
    for match in re.finditer(r"\$?\d[\d,]*(?:\.\d+)?\s*(?:%|percent|k\b)?", text, flags=re.I):
        raw = match.group(0).lower().replace("$", "").replace(",", "").strip()
        multiplier = 1
        if raw.endswith("k"):
            raw, multiplier = raw[:-1].strip(), 1000
        raw = raw.replace("percent", "").replace("%", "").strip()
        try:
            number = float(raw) * multiplier
        except ValueError:
            continue
        values.append(_canon(number))
    for match in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)\b", text, flags=re.I):
        values.append(_canon(float(match.group(1))))
    tokens = re.findall(r"[A-Za-z]+", text)
    run: list[str] = []
    for token in tokens + [""]:
        low = token.lower()
        if low in NUMBER_WORDS or (run and low in SCALE_WORDS) or (run and low == "and"):
            run.append(token)
            continue
        if run:
            while run and run[-1].lower() == "and":
                run.pop()
            parsed = words_to_number(run)
            if parsed is not None:
                values.append(_canon(float(parsed)))
            run = []
        if low in ORDINAL_WORDS:
            values.append(_canon(float(ORDINAL_WORDS[low])))
    return values


def _canon(number: float) -> str:
    return str(int(number)) if float(number).is_integer() else f"{number:g}"


def extract_dates(text: str) -> list[str]:
    lowered = normalize_unicode(text).lower()
    found = []
    for word in MONTHS + WEEKDAYS + RELATIVE_DATES:
        for _ in re.finditer(rf"\b{word}\b", lowered):
            found.append(word)
    found += re.findall(r"\b\d{4}-\d{2}-\d{2}\b", lowered)
    found += re.findall(r"\b(?:end of (?:the )?(?:day|week|month|quarter|sprint))\b", lowered)
    found += re.findall(r"\bq[1-4]\b", lowered)
    return found


def extract_negations(text: str) -> list[str]:
    lowered = normalize_unicode(text).lower()
    found = [w for w in re.findall(r"[a-z']+", lowered) if w in NEGATIONS or w.endswith("n't")]
    return found


def extract_names(text: str, known_names: set[str] | None = None) -> list[str]:
    """Capitalised tokens that are plausibly names or organisations.

    With ``known_names`` (e.g. from a glossary or reference annotation) matching
    is exact and case-insensitive; otherwise a capitalisation heuristic is used.
    The heuristic is deliberately conservative and documented as such.
    """
    text = normalize_unicode(text)
    if known_names:
        lowered = text.lower()
        return [n for n in known_names if re.search(rf"\b{re.escape(n.lower())}\b", lowered)]
    names = []
    for match in re.finditer(r"\b[A-Z][a-zA-Z]+(?:[A-Z][a-z]+)*\b", text):
        word = match.group(0)
        if word.isupper() and len(word) > 3 and text[match.end():match.end() + 1] == "_":
            continue   # diarization labels such as SPEAKER_03 are not names
        if word.lower() in _NOT_NAMES:
            continue
        names.append(word)
    return names


def critical_profile(text: str, known_names: set[str] | None = None) -> dict[str, list[str]]:
    return {
        "numbers": sorted(extract_numbers(text)),
        "dates": sorted(extract_dates(text)),
        "names": sorted(n.lower() for n in extract_names(text, known_names)),
        "negations": sorted(extract_negations(text)),
    }


def profile_changes(before: str, after: str, known_names: set[str] | None = None) -> dict[str, dict[str, list[str]]]:
    """Return critical tokens added or removed between two strings."""
    a, b = critical_profile(before, known_names), critical_profile(after, known_names)
    changes: dict[str, dict[str, list[str]]] = {}
    for key in a:
        removed = _multiset_diff(a[key], b[key])
        added = _multiset_diff(b[key], a[key])
        if removed or added:
            changes[key] = {"removed": removed, "added": added}
    return changes


def _multiset_diff(left: list[str], right: list[str]) -> list[str]:
    remaining = list(right)
    out = []
    for item in left:
        if item in remaining:
            remaining.remove(item)
        else:
            out.append(item)
    return out
