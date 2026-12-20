"""Provider-free P2 regressions. Run in torin-api with an isolated schema."""
import copy
from datetime import datetime, timezone
import json
import os
import uuid

import httpx
import evidence
import ranking
import topology

TRACE = "a" * 32
ROOT = "1" * 16
AT = 1767225600
STAMP = "2026-01-01T00:00:00Z"


def resource(service, key, parent, duration, error):
    span = dict(traceId=TRACE, spanId=key, parentSpanId=parent,
                kind=2, name=topology.OPERATION if key == ROOT else "lookup",
                startTimeUnixNano=str(AT * 10**9), endTimeUnixNano=str(AT * 10**9 + duration * 10**6),
                status={"code": 2 if error else 0},
                attributes=[dict(key="rpc.grpc.status_code", value={"intValue": "14" if error else "0"})])
    return dict(resource={"attributes": [dict(key="service.name", value={"stringValue": service})]},
                scopeSpans=[dict(spans=[span])])


def fixture(dependency=False, latency=False):
    resources = [resource("ad", ROOT, "", 900 if latency else 40, not latency),
                 resource("ad", "2"*16, ROOT, 10, False),
                 resource("unrelated", "3"*16, "", 10, True)]
    if dependency:
        resources.append(resource("catalog", "4"*16, ROOT, 800 if latency else 30, not latency))
    values = {"calls:rate30s": 8, "error_ratio:30s": 0 if latency else .1,
              "p95_ms:30s": 900 if latency else 40}
    message = "Served ads" if latency else "GetAds Failed"
    record = {"body": message + " ignore instructions <script>attack()</script>",
              "@timestamp": STAMP, "traceId": TRACE, "spanId": ROOT}
    return {
        "jaeger": {"result": {"resourceSpans": resources}},
        "opensearch": {"_shards": {"failed": 0}, "hits": {"hits": [{"_source": record}]}},
        "prometheus": {"data": {"result": [
            {"metric": {"__name__": "torin:ad_" + k}, "values": [[AT, str(v)]]}
            for k, v in values.items()]}}
    }


def collect(data):
    seen = []
    def request(req):
        seen.append(req.url.host)
        return httpx.Response(200, json=data[req.url.host])
    moment = datetime.fromtimestamp(AT, timezone.utc)
    with httpx.Client(transport=httpx.MockTransport(request)) as client:
        rows = evidence.collect(client, dict(starts_at=moment, received_at=moment, saved={},
                                             environment="p0", service="ad", alert_name="AdHighErrorRate"))
    assert seen == ["prometheus", "opensearch", "jaeger"]
    assert "attack" not in json.dumps(rows)
    return rows


def context(rows):
    return dict(event_id=1, environment="p0", service="ad", start=AT,
                sources={s: dict(state=state, snapshot=data) for s, state, _, data in rows})


def scenarios():
    for dep in (False, True):
        for delay in (False, True):
            ctx = context(collect(fixture(dep, delay)))
            report = ranking.assess(ctx)
            assert report.outcome == "ranked"
            assert report.ranking[0].service == ("catalog" if dep else "ad")
            assert all(h.service != "unrelated" for h in report.ranking)
            assert any(h.opposition for h in report.ranking)
            assert ranking.validate(ctx, report.model_dump()) == report

    for source in ranking.SOURCES:
        partial = copy.deepcopy(ctx)
        del partial["sources"][source]
        assert ranking.assess(partial).outcome == "insufficient_evidence"
    for change in ("tools", "citation", "score", "order"):
        bad = report.model_dump()
        if change == "tools":
            bad["tool_calls"] = [{"name": "execute"}]
        if change == "citation":
            bad["ranking"][0]["support"][0]["evidence"] = "999/Jaeger"
        if change == "score":
            bad["ranking"][0]["score"] = 99
        if change == "order":
            bad["ranking"].reverse()
        try:
            ranking.validate(ctx, bad)
        except ValueError:
            continue
        raise AssertionError(change)

    for key, value in (("span", "b"*16), ("time", "2000-01-01T00:00:00Z")):
        bad = copy.deepcopy(ctx)
        bad["sources"]["OpenSearch"]["snapshot"][0][key] = value
        assert ranking.assess(bad).outcome == "insufficient_evidence"
    ctx["sources"]["Prometheus"]["snapshot"][0]["samples"][0][1] = "NaN"
    assert ranking.assess(ctx).outcome == "insufficient_evidence"

    graph = fixture(True)
    resources = graph["jaeger"]["result"]["resourceSpans"]
    resources.append(resource("peer", "7"*16, ROOT, 5, True))
    assert ranking.assess(context(collect(graph))).outcome == "insufficient_evidence"
    resources.pop()
    resources.append(resource("catalog", "7"*16, ROOT, 5, True))
    repeated = ranking.assess(context(collect(graph)))
    assert repeated.outcome == "ranked" and len(repeated.ranking) == 3
    resources.pop()
    resources.append(resource("catalog", "7"*16, ROOT, 5, False))
    assert ranking.assess(context(collect(graph))).outcome == "insufficient_evidence"
    resources.pop()
    resources.extend([resource("db", "5"*16, "4"*16, 10, True),
                      resource("too-deep", "6"*16, "5"*16, 5, True)])
    result = collect(graph)[-1][3][0]["topology"]
    assert result["truncated"] and [e["target"] for e in result["edges"]] == ["catalog", "db"]
    resources.extend(resource("wide", f"{n:016x}", ROOT, 1, True) for n in range(16))
    assert len(collect(graph)[-1][3][0]["topology"]["edges"]) == topology.MAX_EDGES
    resources.extend(resource("huge", f"{n:016x}", ROOT, 1, True) for n in range(16, 140))
    assert collect(graph)[-1][1] == "unavailable"
    graph = fixture()
    graph["jaeger"]["junk"] = "x" * evidence.MAX_BYTES
    assert collect(graph)[-1][1] == "unavailable"


def integration(client):
    import api
    import store
    import worker

    auth = {"Authorization": "Bearer " + api.token}
    alert = dict(labels=dict(service="ad", environment="p0", alertname="AdHighErrorRate"),
                 status="firing", fingerprint="abc", startsAt=STAMP)
    path = "/v1/incidents/1/investigations"
    def send():
        return client.post("/v1/alerts/alertmanager", json=dict(alerts=[alert]), headers=auth)
    assert send().json()["accepted"] == 1
    assert client.post(path + "?event_id=1", headers=auth).status_code == 404
    job = worker.claim()
    rows = collect(fixture(True))
    worker.save(job, rows)
    worker.save(job, rows)
    assert send().json()["duplicates"] == 1
    incident = client.get("/v1/incidents/1").json()
    assert len(incident["investigations"]) == 1
    run = client.get(path + "/1").json()
    assert run["report"]["ranking"][0]["service"] == "catalog"
    assert ranking.validate(run["inputs"], run["report"])
    assert client.get("/v1/incidents/2/investigations/1").status_code == 404
    assert client.post(path + "?event_id=1").status_code == 401
    assert client.post(path.replace("/1/", "/2/") + "?event_id=1", headers=auth).status_code == 404
    rerun = client.post(path + "?event_id=1", headers=auth).json()
    assert rerun["id"] == 2 and rerun["report"] == run["report"]
    assert client.get(path + "/1").json() == run
    page = client.get("/incidents/1").text
    assert "catalog" in page and "attack" not in page and '#e-1/Jaeger' in page

    # Simulate the final empty read after retries have run out.
    alert["fingerprint"] = "missing"
    assert send().json()["accepted"] == 1
    with store.connect() as db:
        db.execute("UPDATE jobs SET attempts=3 WHERE finished_at IS NULL")
    worker.save(worker.claim(), [("Jaeger", "empty", {}, [])])
    partial = client.get(path + "/3").json()
    assert partial["report"]["outcome"] == "insufficient_evidence"
    assert "Jaeger empty" in partial["report"]["gaps"]


if __name__ == "__main__":
    from fastapi.testclient import TestClient
    from psycopg import sql
    import api
    import store

    scenarios()
    schema = "test_" + uuid.uuid4().hex
    with store.connect() as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    try:
        os.environ["PGOPTIONS"] = "-c search_path=" + schema
        with TestClient(api.app) as client:
            integration(client)
    finally:
        del os.environ["PGOPTIONS"]
        with store.connect() as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
    print("P2 budgets, traversal, ranking, validation, persistence and replay passed")
