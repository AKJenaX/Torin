"""Run in torin-api against a disposable schema and temporary files only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

import api
import executor
import observer
import recovery
import store
import worker

healthy = dict(initial_flag=False, flag=False, errors=0, other_errors=0, calls=300,
               seconds=30, rate=10, ratio=0, p95_ms=4, age=3)
fault = dict(healthy, initial_flag=True, flag=True, errors=30, ratio=.1)
good_bytes, bad_bytes = b"test-good", b"test-fault"
before = executor.sha(bad_bytes)


def auth(role):
    token = Path("/run/secrets/" + role + "_token").read_text().strip()
    return {"Authorization": "Bearer " + token}


def record(session, start, sample):
    with store.connect() as db:
        db.execute("""INSERT INTO observations(session_id,started_at,ended_at,sample)
            VALUES (%s,%s,%s,%s)""", (session, start, start+timedelta(seconds=30), Jsonb(sample)))


def scenario(client, folder, case):
    session = str(uuid4())
    path, good = folder / "flag", folder / "good"
    path.write_bytes(bad_bytes)
    good.write_bytes(good_bytes)
    at = datetime.now(timezone.utc) - timedelta(seconds=15)
    alert = dict(status="firing", fingerprint=case, startsAt=at.isoformat(),
                 labels=dict(service="ad", environment="p0", alertname="AdHighErrorRate"))
    def send():
        assert client.post("/v1/alerts/alertmanager", headers=auth("webhook"),
                           json={"alerts": [alert]}).json()["accepted"] == 1
    send()
    job = worker.claim()
    ids = dict(trace="a"*32, span="b"*16)
    rows = [dict(name="torin:ad_" + key, samples=[[at.timestamp(), value]]) for key, value in
            [("calls:rate30s", 10), ("error_ratio:30s", .1), ("p95_ms:30s", 5)]]
    worker.save(job, [
        ("Prometheus", "complete", {}, rows),
        ("OpenSearch", "complete", {}, [dict(ids, time=at.isoformat(), message="GetAds Failed")]),
        ("Jaeger", "complete", {}, [dict(ids, start_ns=str(int(at.timestamp()*1e9)),
                                         operation="oteldemo.AdService/GetAds", grpc_status=14)])])
    incident = client.get("/v1/incidents").json()[0]["id"]
    url = f"/v1/incidents/{incident}"
    run = client.get(url).json()["investigations"][0]
    body = dict(request_id=str(uuid4()), session_id=session, investigation_id=run["id"], before=before)
    def propose(role="proposer"):
        return client.post(url+"/actions", json=body, headers=auth(role))
    assert propose("webhook").status_code == 403
    assert propose().status_code == 409
    record(session, at-timedelta(seconds=50), healthy)
    record(session, at-timedelta(seconds=16), fault)
    response = propose()
    assert response.status_code == 201, response.text
    p = response.json()
    action, rev = p["id"], p["revision"]
    assert propose().json()["id"] == action
    assert client.get(f"/incidents/{incident}").status_code == 200
    def decide(kind="approvals", role="approver", revision=rev):
        return client.post(f"/v1/actions/{action}/{kind}", headers=auth(role), json=dict(revision=revision))
    def execute():
        return executor.execute(action, rev, path, good)
    def forbidden():
        try:
            execute()
        except recovery.Conflict:
            return
        raise AssertionError("Unapproved execution")
    forbidden()
    assert decide(role="proposer").status_code == 403
    assert decide(revision="0"*64).status_code == 409
    if case == "deny":
        assert decide("rejections").status_code == 200
        assert decide().status_code == 409
        forbidden()
    elif case == "expired":
        with patch.object(recovery, "now", return_value=at+timedelta(seconds=180)):
            assert decide().status_code == 409
        assert decide("rejections").status_code == 200
    else:
        with ThreadPoolExecutor(3) as pool:
            assert all(r.status_code == 200 for r in pool.map(lambda _: decide(), range(3)))
        assert decide("rejections").status_code == 409
        if case == "stale":
            path.write_bytes(b"external edit")
            assert execute() == "blocked" and path.read_bytes() == b"external edit"
        elif case == "new-run":
            assert client.post(url+"/investigations", params=dict(event_id=job["event_id"]),
                               headers=auth("webhook")).status_code == 201
            assert execute() == "blocked"
        elif case == "late":
            with patch.object(recovery, "now", return_value=at+timedelta(seconds=180)):
                assert execute() == "blocked"
        elif case == "resolved":
            alert.update(status="resolved", endsAt=datetime.now(timezone.utc).isoformat())
            send()
            assert execute() == "blocked"
        else:
            if case == "crash":
                replace = os.replace
                def crash(src, dst):
                    replace(src, dst)
                    raise SystemExit("simulated crash")
                with patch.object(os, "replace", crash):
                    try:
                        execute()
                    except SystemExit:
                        pass
                with patch.object(os, "replace", side_effect=AssertionError("repeated mutation")):
                    assert execute() == "reconciled"
            else:
                with patch.object(os, "replace", wraps=os.replace) as write:
                    with ThreadPoolExecutor(2) as pool:
                        assert list(pool.map(lambda _: execute(), range(2))) == ["applied"]*2
                    assert write.call_count == 1
            assert path.read_bytes() == good_bytes
            receipt = client.get(f"/v1/actions/{action}").json()
            assert receipt["state"] in ("applied", "reconciled")
            start = datetime.fromisoformat(receipt["events"]["receipt"]["recorded_at"])+timedelta(seconds=20)
            record(session, start, healthy)
            with store.connect() as db:
                assert observer.verify(db, session) is None
            sample, verdict = {
                "dropout": (dict(healthy, age=100), "inconclusive"),
                "idle": (dict(healthy, rate=0), "inconclusive"),
                "ineffective": (dict(healthy, errors=26, ratio=.09), "failed"),
                "crash": (healthy, "verified"),
            }[case]
            record(session, start+timedelta(seconds=30), sample)
            with store.connect() as db:
                assert observer.verify(db, session) == verdict
                assert observer.verify(db, session) is None
            assert client.get(f"/v1/actions/{action}").json()["state"] == verdict
    if case in ("deny", "expired", "new-run", "late", "resolved"):
        assert path.read_bytes() == bad_bytes
    if case != "resolved":
        alert.update(status="resolved", endsAt=datetime.now(timezone.utc).isoformat())
        send()
    print(case, "passed")


schema = "test_" + uuid4().hex
with store.connect() as db:
    db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
try:
    os.environ["PGOPTIONS"] = "-c search_path=" + schema
    with TestClient(api.app) as client, tempfile.TemporaryDirectory() as folder, patch.dict(
            recovery.REVISIONS, {before: executor.sha(good_bytes)}):
        for case in ("deny", "expired", "stale", "new-run", "late", "resolved",
                     "crash", "dropout", "idle", "ineffective"):
            scenario(client, Path(folder), case)
        try:
            with store.connect() as db:
                db.execute("UPDATE proposals SET revision='changed'")
        except psycopg.errors.RaiseException:
            pass
        else:
            raise AssertionError("Proposal changed")
finally:
    del os.environ["PGOPTIONS"]
    with store.connect() as db:
        db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
