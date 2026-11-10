import re


def keyword_correctness(answer: str, expected_keywords: list[str]) -> float:
    """Transparent deterministic rubric; results still require human review."""
    if not expected_keywords:
        return 1.0
    normalized = re.sub(r"\s+", " ", answer.lower())
    return sum(keyword.lower() in normalized for keyword in expected_keywords) / len(expected_keywords)


def citation_correctness(answer: str, citation_count: int) -> float:
    cited = {int(value) for value in re.findall(r"\[SOURCE (\d+)\]", answer, flags=re.I)}
    return 1.0 if cited and all(1 <= value <= citation_count for value in cited) else 0.0
