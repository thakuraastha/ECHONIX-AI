"""
API tests for /documents — aggregation list/get, generate.
"""
import uuid
import anyio

from core.models.summary import Summary


def test_list_aggregations_empty(api_client):
    resp = api_client.get("/documents/aggregations")
    assert resp.status_code == 200
    assert resp.json() == []


def test_get_aggregation_not_found(api_client):
    assert api_client.get(f"/documents/aggregations/{uuid.uuid4()}").status_code == 404


def test_start_aggregation_requires_at_least_two(api_client):
    mid = api_client.post("/meetings", json={}).json()["id"]
    resp = api_client.post("/documents/aggregate", json={"meeting_ids": [mid]})
    assert resp.status_code == 422


def test_start_aggregation_no_summaries(api_client):
    m1 = api_client.post("/meetings", json={}).json()["id"]
    m2 = api_client.post("/meetings", json={}).json()["id"]
    resp = api_client.post("/documents/aggregate", json={"meeting_ids": [m1, m2]})
    assert resp.status_code == 404  # no summaries found for those meetings


def test_start_aggregation_broker_failure_rolls_back_task(api_client):
    m1 = api_client.post("/meetings", json={}).json()["id"]
    m2 = api_client.post("/meetings", json={}).json()["id"]

    async def seed_summaries():
        async with api_client._sessionmaker() as session:
            session.add_all([
                Summary(meeting_id=uuid.UUID(m1), content="Summary one", is_aggregated=False),
                Summary(meeting_id=uuid.UUID(m2), content="Summary two", is_aggregated=False),
            ])
            await session.commit()

    anyio.run(seed_summaries)
    api_client._celery_documents.send_task.side_effect = ConnectionError("Redis unavailable")

    resp = api_client.post("/documents/aggregate", json={"meeting_ids": [m1, m2]})

    assert resp.status_code == 503
    assert "temporarily unavailable" in resp.json()["detail"]
    assert api_client.get("/tasks").json() == []


def test_generate_document_not_found(api_client):
    resp = api_client.post(f"/documents/generate/{uuid.uuid4()}")
    assert resp.status_code == 404
