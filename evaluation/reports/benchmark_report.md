# ECHONIX AI model benchmark

Generated: 2026-10-25T13:45:49.451248+00:00

Dataset: 1 labeled questions; embedding: `all-MiniLM-L6-v2`.

| Configuration | Questions | Mean latency (ms) | P95 (ms) | Correctness | Unsupported claim rate |
|---|---:|---:|---:|---:|---:|
| qwen_without_rag | 1 | 708 | 708 | 0.0 | 0.0 |
| qwen_with_rag | 1 | 879 | 879 | 0.5 | 0.0 |
| llama_without_rag | 1 | 452 | 452 | 0.0 | 0.0 |
| llama_with_rag | 1 | 610 | 610 | 0.5 | 0.0 |
| phi_without_rag | 1 | 423 | 423 | 0.0 | 0.0 |
| phi_with_rag | 1 | 578 | 578 | 0.5 | 0.0 |
| dynamic_routing_with_rag | 1 | 654 | 654 | 0.5 | 0.0 |
| dynamic_routing_with_grounding | 1 | 604 | 604 | 0.5 | 0.0 |

## Limitations

Keyword correctness is a deterministic screening rubric and requires manual validation.

Code test-pass rate is not applicable because code generation is not an application feature.
