"""Pipe into the API test container. Real PostgreSQL, simulated Kubernetes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
from psycopg import sql
from psycopg.types.json import Jsonb

import api
import observer
import podclient
import podexecutor
import podpolicy as policy
import recovery
import store
import worker


def headers(role):
    return {"Authorization": "Bearer " + Path("/run/secrets/" + role + "_token").read_text().strip()}


def scenario(client, case):
    session = str(uuid4())
    now = datetime.now(timezone.utc)
    start = now - timedelta(seconds=34)
    state = dict.fromkeys(policy.IDENTITY, "fixture")
    state.update(image=policy.IMAGE, ready=True, experiment=None)
    fault = dict(state, image="gcr.io/google-containers/pause:latest", ready=False,
                 experiment=dict(uid=str(uuid4()), rv="13", injected=True, spec="fixture",
                                 expires=(now+timedelta(minutes=9)).isoformat()))
    if case == "near-expiry":
        fault["experiment"]["expires"] = (now + timedelta(seconds=145)).isoformat()
    healthy = dict(kind=policy.VERSION, calls=300, seconds=30, errors=0, connect_timeouts=0,
                   other_errors=0, p95_ms=5, initial=state, final=state)
    outage = dict(healthy, errors=300, connect_timeouts=260, initial=fault, final=fault)
    assert policy.classify(dict(outage, connect_timeouts=300)) != "fault"
    assert policy.classify(dict(outage, calls=76)) == "inconclusive"
    assert policy.classify(dict(healthy, initial=None)) == "inconclusive"

    def record(at, sample):
        with store.connect() as db:
            db.execute("""INSERT INTO observations(session_id,started_at,ended_at,sample)
                VALUES (%s,%s,%s,%s)""", (session, at, at+timedelta(seconds=30), Jsonb(sample)))

    record(start-timedelta(seconds=40), healthy)
    record(start, outage)
    alert = dict(status="firing", fingerprint=session, startsAt=start.isoformat(),
                 labels=dict(environment="cm-"+session, service="web", alertname="PodFailure"))
    assert client.post("/v1/alerts/alertmanager", headers=headers("webhook"),
                       json=dict(alerts=[alert])).json()["accepted"] == 1
    job = worker.claim()
    worker.save(job, worker.gather(None, job))
    incident = client.get("/v1/incidents").json()[0]["id"]
    url = f"/v1/incidents/{incident}"
    run = client.get(url).json()["investigations"][0]
    body = dict(session_id=session, request_id=str(uuid4()), investigation_id=run["id"],
                before=recovery.digest(fault))

    def propose(**changes):
        return client.post(url+"/actions", headers=headers("proposer"), json=dict(body, **changes))

    assert propose(before="0"*64).status_code == 409
    assert propose(session_id=str(uuid4())).status_code == 409
    response = propose()
    if case == "near-expiry":
        assert response.status_code == 409 and "expiry" in response.text
        return
    assert response.status_code == 201, response.text
    p = response.json()
    action, rev = p["id"], p["revision"]
    assert propose().json()["id"] == action
    path = f"/v1/actions/{action}"

    def decide(role="approver", revision=rev, decision="approvals"):
        return client.post(path+"/"+decision, headers=headers(role), json=dict(revision=revision))

    def execute():
        return podexecutor.execute(action, rev)

    def forbidden():
        try:
            execute()
        except recovery.Conflict:
            return
        raise AssertionError("Unapproved execution")

    forbidden()
    assert decide("proposer").status_code == 403
    assert decide(revision="0"*64).status_code == 409
    if case == "deny":
        assert decide(decision="rejections").status_code == 200
        assert decide().status_code == 409
        forbidden()
        return
    assert decide().status_code == decide().status_code == 200
    requests = []

    def transport(req):
        assert req.method == "DELETE" and req.url.path == podclient.FAULT
        assert json.loads(req.content)["preconditions"] == dict(uid=fault["experiment"]["uid"],
                                                               resourceVersion="13")
        requests.append(req)
        if case == "crash":
            raise SystemExit()
        if case == "timeout":
            raise httpx.ReadTimeout("uncertain")
        return httpx.Response(409 if case == "conflict" else 202)

    def kube():
        return httpx.Client(base_url="https://fixture", transport=httpx.MockTransport(transport))

    with patch.object(podexecutor, "client", kube), patch.object(podexecutor, "snapshot", return_value=fault) as read:
        if case == "late":
            with patch.object(recovery, "now", return_value=now+timedelta(minutes=3)):
                assert execute() == "blocked" and not requests
            return
        if case == "drift":
            read.side_effect = [fault, dict(fault, pod_uid="replacement")]
            assert execute() == execute() == "blocked" and not requests
            return
        if case == "crash":
            try:
                execute()
            except SystemExit:
                pass
            read.return_value = state
            assert execute() == "reconciled"
        else:
            expected = {"conflict": "blocked", "timeout": "unknown"}.get(case, "applied")
            with ThreadPoolExecutor(2) as pool:
                assert list(pool.map(lambda _: execute(), range(2))) == [expected]*2
        assert len(requests) == 1
        if case in ("timeout", "conflict"):
            return

    receipt = client.get(path).json()["events"]["receipt"]
    first = datetime.fromisoformat(receipt["recorded_at"])+timedelta(seconds=20)
    record(first, healthy)
    with store.connect() as db:
        assert observer.verify(db, session, policy.ACTION, policy.classify) is None
    record(first+timedelta(seconds=30), {"missing": dict(healthy, final=None),
                                        "relapse": outage}.get(case, healthy))
    with store.connect() as db:
        assert observer.verify(db, session) is None
        verdict = observer.verify(db, session, policy.ACTION, policy.classify)
        assert verdict == {"missing": "inconclusive", "relapse": "failed"}.get(case, "verified")
        assert observer.verify(db, session, policy.ACTION, policy.classify) is None


schema = "test_" + uuid4().hex
with store.connect() as db:
    db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
try:
    os.environ["PGOPTIONS"] = "-c search_path=" + schema
    with TestClient(api.app) as client:
        for case in ("near-expiry", "deny", "late", "drift", "conflict", "crash",
                     "missing", "relapse", "success", "timeout"):
            scenario(client, case)
            print(case, "passed")
finally:
    del os.environ["PGOPTIONS"]
    with store.connect() as db:
        db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
