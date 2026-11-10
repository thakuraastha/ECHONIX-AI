from core.config import settings


class ModelRouter:
    MODELS = {
        "qwen": settings.model_simple,
        "llama": settings.model_medium,
        "phi": settings.model_complex,
        "simple": settings.model_simple,
        "medium": settings.model_medium,
        "complex": settings.model_complex,
    }

    def select(self, requested: str, complexity: str) -> str:
        if requested and requested != "auto":
            if requested not in self.MODELS and requested not in self.MODELS.values():
                raise ValueError("model must be auto, qwen, llama, phi, or a configured model name")
            return self.MODELS.get(requested, requested)
        return self.MODELS[complexity]
