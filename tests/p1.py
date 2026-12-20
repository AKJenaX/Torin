"""Run inside torin-api. All test data lives in a private PostgreSQL schema."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi.testclient import TestClient
from psycopg import sql

import api
import store
import worker

endpoint = "/v1/alerts/alertmanager"
headers = {"Authorization": "Bearer " + api.token}
error = dict(status="firing", fingerprint="a", startsAt="2026-01-01T00:00:00Z",
             labels=dict(environment="p0", service="ad", alertname="AdHighErrorRate"))
slow = dict(error, fingerprint="b", labels=dict(error["labels"], alertname="AdHighLatency"))


def resolved(alert):
    return dict(alert, status="resolved", endsAt="2026-01-01T00:02:00Z")


def exercise(client):
    def send(*alerts):
        response = client.post(endpoint, headers=headers, json={"alerts": alerts})
        assert response.status_code == 202, response.text
        return response.json()["accepted"]

    def detail():
        return client.get("/v1/incidents/1").json()

    assert client.post(endpoint, json={"alerts": [error]}).status_code == 401
    assert client.post(endpoint, headers=headers, json={"alerts": [error, {}]}).status_code == 422
    assert client.get("/v1/incidents").json() == []
    with ThreadPoolExecutor(6) as pool:
        assert sum(pool.map(send, [error] * 12)) == 1
    assert send(slow, resolved(error)) == 2
    assert not detail()["cleared_at"]
    assert send(resolved(slow)) == 1
    before = detail()
    assert before["cleared_at"] and len(before["events"]) == 4
    store.migrate()
    assert send(resolved(slow), resolved(error), slow, error) == 0
    assert detail() == before
    assert client.get("/incidents/1").status_code == 200

    later = dict(error, startsAt="2026-01-01T00:05:00Z")
    other = dict(later, labels=dict(error["labels"], environment="test"))
    assert send(later, other) == 2
    late = dict(error, fingerprint="c")
    assert send(resolved(late)) == send(late) == 1
    rows = client.get("/v1/incidents").json()
    assert len(rows) == 4 and sum(not row["cleared_at"] for row in rows) == 2
    history = client.get("/v1/incidents/4").json()
    assert history["cleared_at"]
    assert [e["status"] for e in history["events"]] == ["resolved", "firing"]
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()["count"] == 5

    job = worker.claim()
    trace = "a" * 32
    log = {"trace": trace, "span": "b" * 16}
    worker.save(job, [("OpenSearch", "complete", {}, [log]),
                      ("Jaeger", "unavailable", {}, {}),
                      ("Prometheus", "complete", {}, [{}])])
    with store.connect() as db:
        db.execute("UPDATE jobs SET due_at=now()-interval '1 hour' WHERE event_id=%s",
                   (job["event_id"],))
    retry = worker.claim()
    assert retry["attempts"] == 2 and retry["event_id"] == job["event_id"]
    worker.save(job, [("Jaeger", "complete", {}, ["stale"])])

    def unavailable(request):
        assert request.url.host == "jaeger" and request.url.path.endswith(trace)
        return httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(unavailable)) as transport:
        results = worker.collect(transport, retry)
        assert len(results) == 1 and results[0][:2] == ("Jaeger", "unavailable")
        worker.save(retry, results)
    assert {e["source"]: e["state"] for e in detail()["evidence"]} == {
        "OpenSearch": "complete", "Prometheus": "complete", "Jaeger": "unavailable"}


schema = "test_" + uuid.uuid4().hex
with store.connect() as db:
    db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
try:
    os.environ["PGOPTIONS"] = "-c search_path=" + schema
    with TestClient(api.app) as client:
        exercise(client)
finally:
    del os.environ["PGOPTIONS"]
    with store.connect() as db:
        db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
print("P1 ingestion, correlation, replay and evidence retry checks passed")
