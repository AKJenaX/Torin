"""Continuous external HTTP probe with independent read-only Kubernetes telemetry."""
import argparse
from datetime import datetime, timezone
import json
import time
from uuid import UUID

import httpx
from psycopg import OperationalError
from psycopg.types.json import Jsonb

import observer
from podclient import address, client, snapshot
from podpolicy import ACTION, VERSION, classify
from recovery import Conflict
from store import connect


def read(kube):
    try:
        return snapshot(kube)
    except (Conflict, httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, OSError) as exc:
        print("Telemetry unavailable", type(exc).__name__, flush=True)
        return None


def measure(kube, web):
    sample = dict(kind=VERSION, initial=read(kube), errors=0, connect_timeouts=0, other_errors=0, calls=0)
    url = f"http://{address()}:30080/"
    start = datetime.now(timezone.utc)
    clock = time.monotonic()
    elapsed = []
    for i in range(300):
        time.sleep(max(0, clock + i/10 - time.monotonic()))
        before = time.monotonic()
        if before-clock > 31:
            break
        try:
            response = web.get(url)
            if response.status_code != 200 or b"Welcome to nginx!" not in response.content:
                sample["other_errors"] += 1
        except httpx.ConnectTimeout:
            sample["connect_timeouts"] += 1
            sample["errors"] += 1
        except httpx.ConnectError as exc:
            if "Connection refused" in str(exc):
                sample["errors"] += 1
            else:
                sample["other_errors"] += 1
        except httpx.HTTPError:
            sample["other_errors"] += 1
        elapsed.append((time.monotonic()-before)*1000)
    sample.update(seconds=time.monotonic()-clock, calls=len(elapsed),
                  p95_ms=sorted(elapsed)[int(.95*(len(elapsed)-1))] if elapsed else None, final=read(kube))
    return start, datetime.now(timezone.utc), sample


def run(session, limit):
    # Keep the local connect budget below the 100 ms inter-request interval.
    with client() as kube, httpx.Client(timeout=httpx.Timeout(.75, connect=.08), trust_env=False) as web:
        for _ in range(limit):
            start, end, sample = measure(kube, web)
            try:
                with connect() as db:
                    row = db.execute("""INSERT INTO observations(session_id, started_at, ended_at, sample)
                        VALUES (%s,%s,%s,%s) RETURNING id""", (session, start, end, Jsonb(sample))).fetchone()
                    result = observer.verify(db, session, ACTION, classify)
            except OperationalError:
                print("Observation persistence uncertain", start.isoformat(), flush=True)
                continue
            print(json.dumps(dict(id=row["id"], state=classify(sample), errors=sample["errors"],
                                  other=sample["other_errors"], verification=result)), flush=True)
            if result:
                break


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("session", type=UUID)
    parser.add_argument("--windows", type=int, choices=range(1, 25), default=16)
    parser.add_argument("--finalize", action="store_true")
    args = parser.parse_args()
    if args.finalize:
        with connect() as db:
            print(observer.verify(db, args.session, ACTION, classify))
    else:
        run(args.session, args.windows)
