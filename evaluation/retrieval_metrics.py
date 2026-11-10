def precision_at_k(retrieved_ids: list[str], relevant_ids: set[str], k: int) -> float:
    selected = retrieved_ids[:k]
    return sum(item in relevant_ids for item in selected) / max(1, len(selected))


def recall_at_k(retrieved_ids: list[str], relevant_ids: set[str], k: int) -> float:
    return sum(item in relevant_ids for item in retrieved_ids[:k]) / max(1, len(relevant_ids))
