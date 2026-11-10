def guardrail_accuracy(predictions: list[str], labels: list[str]) -> float:
    if not labels:
        return 0.0
    return sum(prediction == label for prediction, label in zip(predictions, labels)) / len(labels)
