import re


class QueryClassifier:
    COMPLEX_MARKERS = ("compare", "across", "changed", "trend", "conflict", "why", "synthesize", "evaluate")
    SIMPLE_MARKERS = ("who", "when", "where", "what date", "how many")

    def classify(self, question: str, source_count: int = 0) -> str:
        lowered = question.lower()
        if source_count > 1 or any(marker in lowered for marker in self.COMPLEX_MARKERS):
            return "complex"
        if len(re.findall(r"\w+", question)) <= 12 and any(marker in lowered for marker in self.SIMPLE_MARKERS):
            return "simple"
        return "medium"
