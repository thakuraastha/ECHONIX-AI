"""Run the eight required configurations against one fixed labeled dataset.

This command writes only measurements produced by real Ollama calls. It never
creates placeholder scores. Use ``--limit`` for a smoke run.
"""
import argparse
import csv
import json
import platform
import shutil
import statistics
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import settings  # noqa: E402
from core.rag.embeddings import EmbeddingService  # noqa: E402
from core.rag.llm_service import OllamaAdapter  # noqa: E402
from core.rag.rag_pipeline import RAGPipeline  # noqa: E402
from core.rag.schemas import SourceDocument  # noqa: E402
from core.rag.vector_store import ChromaVectorStore  # noqa: E402
from evaluation.answer_quality import citation_correctness, keyword_correctness  # noqa: E402
from evaluation.hallucination_metrics import unsupported_claim_rate  # noqa: E402
from evaluation.resource_monitor import measure_resources  # noqa: E402

ROOT = Path(__file__).resolve().parent
CONFIGURATIONS = [
    ("qwen_without_rag", settings.model_simple, False, False),
    ("qwen_with_rag", settings.model_simple, True, False),
    ("llama_without_rag", settings.model_medium, False, False),
    ("llama_with_rag", settings.model_medium, True, False),
    ("phi_without_rag", settings.model_complex, False, False),
    ("phi_with_rag", settings.model_complex, True, False),
    ("dynamic_routing_with_rag", "auto", True, False),
    ("dynamic_routing_with_grounding", "auto", True, True),
]


def percentile(values: list[float], percentile_value: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round((len(ordered) - 1) * percentile_value))
    return round(ordered[index], 2)


def run(limit: int | None = None) -> dict:
    dataset = json.loads((ROOT / "datasets" / "meeting_qa.json").read_text(encoding="utf-8"))
    if limit:
        dataset = dataset[:limit]
    temp_dir = tempfile.mkdtemp(prefix="echonix-benchmark-")
    try:
        pipeline = RAGPipeline(
            vector_store=ChromaVectorStore(temp_dir, "benchmark"),
            embeddings=EmbeddingService(),
            llm=OllamaAdapter(),
        )
        indexed = set()
        for item in dataset:
            if item["meeting_id"] in indexed:
                continue
            pipeline.index_document(SourceDocument(
                document_id=f'doc-{item["meeting_id"]}', meeting_id=item["meeting_id"],
                title=item["title"], text=item["context"], source_type="benchmark_transcript",
            ))
            indexed.add(item["meeting_id"])

        runs = []
        raw = []
        adapter = OllamaAdapter()
        for name, model, use_rag, grounding in CONFIGURATIONS:
            latencies, correctness, citations, statuses = [], [], [], []
            for item in dataset:
                with measure_resources() as resources:
                    if use_rag:
                        previous = settings.enable_grounding
                        settings.enable_grounding = grounding
                        try:
                            result = pipeline.ask(item["question"], item.get("meeting_ids", [item["meeting_id"]]), model, 5)
                        finally:
                            settings.enable_grounding = previous
                    else:
                        generation = adapter.generate(
                            f'Answer this question concisely.\nQuestion: {item["question"]}', model
                        )
                        result = {"answer": generation.text, "latency_ms": generation.latency_ms,
                                  "citations": [], "grounding_status": "NOT_CHECKED", "model_used": model}
                latencies.append(result["latency_ms"])
                correctness.append(keyword_correctness(result["answer"], item["keywords"]))
                citations.append(citation_correctness(result["answer"], len(result["citations"])))
                statuses.append(result["grounding_status"])
                raw.append({"configuration": name, "question_id": item["id"], **resources, **result})
            runs.append({
                "configuration": name, "model": model, "questions": len(dataset),
                "mean_latency_ms": round(statistics.mean(latencies), 2),
                "median_latency_ms": round(statistics.median(latencies), 2),
                "p95_latency_ms": percentile(latencies, 0.95),
                "correctness": round(statistics.mean(correctness), 4),
                "citation_correctness": round(statistics.mean(citations), 4),
                "unsupported_claim_rate": round(unsupported_claim_rate(statuses), 4),
                "grounded_rate": round(sum(s == "SUPPORTED" for s in statuses) / len(statuses), 4),
            })
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "hardware": {"platform": platform.platform(), "processor": platform.processor()},
            "dataset_size": len(dataset), "embedding_model": settings.embedding_model,
            "retrieval": {"dense_top_k": settings.dense_top_k, "sparse_top_k": settings.sparse_top_k},
            "runs": runs, "raw_results": raw,
            "limitations": "Keyword correctness is a deterministic screening rubric and requires manual validation.",
        }
        (ROOT / "reports").mkdir(exist_ok=True)
        (ROOT / "reports" / "benchmark_results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        with (ROOT / "reports" / "benchmark_results.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(runs[0].keys()))
            writer.writeheader()
            writer.writerows(runs)
        markdown = [
            "# ECHONIX AI model benchmark", "",
            f"Generated: {report['generated_at']}", "",
            f"Dataset: {len(dataset)} labeled questions; embedding: `{settings.embedding_model}`.", "",
            "| Configuration | Questions | Mean latency (ms) | P95 (ms) | Correctness | Unsupported claim rate |",  # noqa: E501
            "|---|---:|---:|---:|---:|---:|",
        ]
        for item in runs:
            markdown.append(
                f"| {item['configuration']} | {item['questions']} | {item['mean_latency_ms']} | "
                f"{item['p95_latency_ms']} | {item['correctness']} | {item['unsupported_claim_rate']} |"
            )
        markdown += ["", "## Limitations", "", report["limitations"], "",
                     "Code test-pass rate is not applicable because code generation is not an application feature."]
        (ROOT / "reports" / "benchmark_report.md").write_text("\n".join(markdown), encoding="utf-8")
        return report
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="Run only the first N labeled questions")
    args = parser.parse_args()
    output = run(args.limit)
    print(json.dumps({"generated_at": output["generated_at"], "runs": output["runs"]}, indent=2))
