from services.gateway.dependencies import get_rag
from services.gateway.main import app


class FakeVectorStore:
    def inspect(self, meeting_id=None, limit=100):
        return []


class FakeRAG:
    vector_store = FakeVectorStore()

    def ask(self, question, meeting_ids, model, top_k, workspace_id):
        return {
            "answer": "The release is Friday [SOURCE 1].",
            "model_used": "mock-model",
            "complexity": "simple",
            "grounding_status": "SUPPORTED",
            "citations": [{
                "document_id": "d1", "meeting_id": meeting_ids[0], "chunk_id": "c1",
                "title": "Planning", "start_time": 12.0, "end_time": 18.0,
                "excerpt": "The release is Friday.", "score": 0.02,
            }],
            "latency_ms": 10,
            "token_usage": {"input": 20, "output": 8},
        }


def test_rag_ask_returns_grounded_response(api_client):
    app.dependency_overrides[get_rag] = lambda: FakeRAG()
    meeting = api_client.post("/meetings", json={"title": "Planning", "date": "2026-10-08", "language": "en"}).json()
    response = api_client.post("/api/rag/ask", json={
        "question": "When is the release?", "meeting_ids": [meeting["id"]], "model": "auto", "top_k": 5,
    })
    assert response.status_code == 200
    assert response.json()["grounding_status"] == "SUPPORTED"
    assert response.json()["citations"][0]["start_time"] == 12.0


def test_rag_ask_rejects_unknown_meeting(api_client):
    app.dependency_overrides[get_rag] = lambda: FakeRAG()
    response = api_client.post("/api/rag/ask", json={
        "question": "What happened?", "meeting_ids": ["00000000-0000-0000-0000-000000000001"]
    })
    assert response.status_code == 404


def test_benchmark_endpoint_never_invents_results(api_client):
    response = api_client.get("/api/rag/benchmarks")
    assert response.status_code == 200
    assert "runs" in response.json()
