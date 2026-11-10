import time

import httpx

from core.config import settings
from core.rag.schemas import GenerationResult


class OllamaAdapter:
    def __init__(self, base_url: str = settings.ollama_base_url):
        self.base_url = base_url.rstrip("/")

    def generate(self, prompt: str, model: str) -> GenerationResult:
        started = time.perf_counter()
        try:
            response = httpx.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": 0.1, "seed": 42, "num_predict": 500},
                },
                timeout=settings.ollama_timeout_seconds,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Ollama model '{model}' is unavailable: {exc}") from exc
        body = response.json()
        return GenerationResult(
            text=body.get("response", "").strip(),
            model=model,
            latency_ms=round((time.perf_counter() - started) * 1000),
            input_tokens=body.get("prompt_eval_count"),
            output_tokens=body.get("eval_count"),
        )
