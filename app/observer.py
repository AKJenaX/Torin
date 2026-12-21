"""Independent load and verification. No fixture mount, executor calls or approval credentials."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import secrets
import time
from uuid import UUID

import httpx
from psycopg.types.json import Jsonb

from evidence import METRICS
from recovery import VERIFY, classify, event, windows
from store import connect

FLAG = "http://flagd:8013/flagd.evaluation.v1.Service/ResolveBoolean"
PROM = "http://prometheus:9090/api/v1/query"
FRESH = ('max(timestamp(traces_span_metrics_calls_total{service_name="ad",'
         'span_kind="SPAN_KIND_SERVER",span_name="oteldemo.AdService/GetAds"}))')


def flag(client):
    try:
        r = client.post(FLAG, json={"flagKey": "adFailure", "context": {}})
        r.raise_for_status()
        data = r.json()
        return data["value"] if data["reason"] == "STATIC" else None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None


def telemetry(client, sample, end):
    def query(expr):
        response = client.get(PROM, params={"query": expr, "time": end})
        response.raise_for_status()
        return response.json()["data"]["result"]

    try:
        rows = query(METRICS)
        latest, = query(FRESH)
        values = {r["metric"]["__name__"]: float(r["value"][1]) for r in rows}
        sample.update(rate=values["torin:ad_calls:rate30s"], ratio=values["torin:ad_error_ratio:30s"],
                      p95_ms=values["torin:ad_p95_ms:30s"], age=end-float(latest["value"][1]))
        json.dumps(sample, allow_nan=False)
    except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError) as exc:
        for key in ("rate", "ratio", "p95_ms", "age"):
            sample.pop(key, None)
        sample["telemetry_error"] = type(exc).__name__
        if isinstance(exc, KeyError):
            sample["missing"] = str(exc)[:80]


def measure(client, call):
    import grpc
    sample = dict(initial_flag=flag(client), calls=0, errors=0, other_errors=0)
    start = datetime.now(timezone.utc)
    clock = time.monotonic()
    for i in range(VERIFY["calls"]):
        time.sleep(max(0, clock + i/10 - time.monotonic()))
        if time.monotonic() - clock > 31:
            break
        trace = secrets.token_hex(16)
        metadata = (("traceparent", f"00-{trace}-{secrets.token_hex(8)}-01"),)
        sample["calls"] += 1
        sample.setdefault("example_trace", trace)
        try:
            if not call(b"", metadata=metadata, timeout=2):
                sample["other_errors"] += 1
                sample["last_error"] = "EMPTY"
        except grpc.RpcError as exc:
            if exc.code() == grpc.StatusCode.UNAVAILABLE:
                sample["errors"] += 1
                sample.setdefault("error_trace", trace)
            else:
                sample["other_errors"] += 1
                sample["last_error"] = exc.code().name
    end = datetime.now(timezone.utc)
    sample.update(seconds=time.monotonic()-clock, flag=flag(client))
    telemetry(client, sample, end.timestamp())
    return start, end, sample


def verify(db, session):
    db.execute("SELECT pg_advisory_xact_lock(78104)")
    row = db.execute("""
        SELECT p.id, p.baseline_id,p.fault_id,r.recorded_at,clock_timestamp() AS current_time
        FROM proposals p JOIN action_events r ON r.action_id=p.id
        WHERE p.session_id=%s AND r.stage='receipt' AND r.outcome IN ('applied','reconciled')
          AND NOT EXISTS (SELECT 1 FROM action_events v WHERE v.action_id=p.id AND v.stage='verification')
    """, (session,)).fetchone()
    if not row:
        return None
    samples = windows(db, session)
    baseline = next(s for s in samples if s["id"] == row["baseline_id"])
    boundary = row["recorded_at"] + timedelta(seconds=VERIFY["settle_seconds"])
    after = [s for s in samples if s["started_at"] >= boundary][:VERIFY["windows"]]
    if len(after) < VERIFY["windows"] and row["current_time"] < boundary + timedelta(seconds=120):
        return None
    states = [classify(s["sample"], baseline["sample"]) for s in after]
    sustained = (len(after) == VERIFY["windows"] and
                 after[0]["started_at"] <= boundary + timedelta(seconds=35) and
                 timedelta(0) <= after[1]["started_at"]-after[0]["ended_at"] <= timedelta(seconds=4))
    if not sustained or "inconclusive" in states:
        result = "inconclusive"
    elif all(s == "healthy" for s in states):
        result = "verified"
    else:
        result = "failed"
    event(db, row["id"], "verification", result, "observer",
          dict(baseline=row["baseline_id"], fault=row["fault_id"],
               windows=[s["id"] for s in after], classifications=states, sustained=sustained))
    return result


def run(session, limit):
    import grpc
    with httpx.Client(timeout=1, trust_env=False) as client, grpc.insecure_channel("ad:9555") as channel:
        call = channel.unary_unary("/oteldemo.AdService/GetAds")
        grpc.channel_ready_future(channel).result(timeout=30)
        # Match the P0 warm-up, keeping cold connections outside scored windows.
        for _ in range(20):
            try:
                call(b"", timeout=2)
            except grpc.RpcError:
                pass
            time.sleep(.1)
        for _ in range(limit):
            start, end, sample = measure(client, call)
            with connect() as db:
                row = db.execute("""INSERT INTO observations(session_id, started_at, ended_at, sample)
                    VALUES (%s,%s,%s,%s) RETURNING id""", (session, start, end, Jsonb(sample))).fetchone()
                result = verify(db, session)
            print(json.dumps(dict(session=str(session), id=row["id"], start=start.isoformat(),
                                  state=classify(sample), sample=sample, verification=result)))
            if result:
                break


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("session", type=UUID)
    parser.add_argument("--windows", type=int, choices=range(1, 25), default=18)
    parser.add_argument("--finalize", action="store_true", help="Reconcile expired observation deadline")
    args = parser.parse_args()
    if args.finalize:
        with connect() as db:
            print(verify(db, args.session))
    else:
        run(args.session, args.windows)
