def unsupported_claim_rate(statuses: list[str]) -> float:
    if not statuses:
        return 0.0
    return sum(value == "UNSUPPORTED" for value in statuses) / len(statuses)
