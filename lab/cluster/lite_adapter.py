"""Evaluate synthetic Lite transcripts. No client, database, approval or mutation capability."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import sys

from lite import PIN, SCENARIO
from oracle import routing_state

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app"))
from verification import VERIFY, verdict

EPOCH = datetime(2000, 1, 1, tzinfo=timezone.utc)
VERSION = "lite-routing-offline-v1"


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def require(condition):
    if not condition:
        raise ValueError("Missing or inconsistent transcript evidence")


def number(value):
    require(type(value) in (float, int) and math.isfinite(value) and value >= 0)
    return value


def window(row, identity, node):
    start, end = number(row["start"]), number(row["end"])
    require(29 <= end-start <= 32 and row["actor"] == "observer" and row["node"] == node)
    require(row["identity"] == identity and row["initial"] == row["final"])
    require(row["attempts"] == row["fresh_attempts"] == VERIFY["calls"]
            and row["unexpected"] == 0 and number(row["age"]) <= 12)
    latency = number(row["p95_ms"])
    ok, dropped = row["valid_responses"], row["connection_failures"]
    require(type(ok) is int and type(dropped) is int and min(ok, dropped) >= 0 and ok+dropped == VERIFY["calls"])
    state = row["final"]
    require(isinstance(state["rv"], str) and state["rv"] and state["policy"] in ("Cluster", "Local"))
    workers = set(identity["workers"])
    require(isinstance(state["ready"], list))
    ready = set(state["ready"])
    require(ready and ready <= workers and state["frontend"] in workers)
    route = routing_state(state["policy"], workers, ready, node, ok > 0)
    if route == "healthy" and ok == VERIFY["calls"] and latency <= VERIFY["max_p95_ms"]:
        return "healthy"
    if route == "fault" and dropped == VERIFY["calls"]:
        return "fault"
    return "failed"


def proposal(data):
    require(data["mode"] == "offline_simulation" and data["pin"] == PIN and data["scenario"] == SCENARIO)
    identity = data["identity"]
    for key in ("session", "cluster_uid", "namespace", "namespace_uid", "service_uid",
                "frontend_uid", "backend_uid", "service_spec_digest"):
        require(isinstance(identity[key], str) and identity[key].strip())
    require(identity["service"] == "recommendation" and identity["port"] == 8080)
    require(isinstance(identity["workers"], list))
    workers = sorted(set(identity["workers"]))
    require(len(workers) == len(identity["workers"]) == 3 and all(isinstance(w, str) and w for w in workers))
    backend, victim, _ = workers
    held = data["held"]
    before = data["baseline"]
    require(len(before) == 3 and {w["node"] for w in before} == set(workers))
    for row in before:
        require(window(row, identity, row["node"]) == "healthy" and row["final"]["policy"] == "Cluster"
                and row["end"] <= held["start"] and row["final"] == before[0]["final"])
    require(window(held, identity, victim) == "fault")
    fault = held["final"]
    require(fault["frontend"] == victim and fault["ready"] == [backend]
            and fault["rv"] != before[0]["final"]["rv"])
    created = number(data["proposed_at"])
    require(0 <= created-held["end"] <= 45 and created-min(w["start"] for w in before) <= 720)
    original = data["original"]
    for key in ("service", "frontend", "recommendation", "inventory"):
        require(isinstance(original[key], str) and original[key].strip())
    return dict(version=VERSION, pin=PIN, scenario=SCENARIO, identity=identity, victim=victim,
                verification={k: VERIFY[k] for k in ("calls", "windows", "settle_seconds", "max_p95_ms")},
                original=digest(original),
                field="spec.internalTrafficPolicy", expected="Local", restore="Cluster",
                resource_version=fault["rv"], evidence=digest([before, held]),
                created=created, expires=created+120)


def receipt(data, plan):
    revision = digest(plan)
    events = data["events"]
    require(len(events) == 3)
    last = plan["created"]
    for event, actor, outcome in zip(events, ("approver", "executor", "executor"),
                                     ("approved", "claimed", "applied")):
        require(event["actor"] == actor and event["outcome"] == outcome and event["revision"] == revision)
        last_time = number(event["at"])
        require(last <= last_time < plan["expires"] and last_time-data["held"]["end"] <= 45)
        last = last_time
    require(events[1]["observed"] == data["held"]["final"] and events[1]["identity"] == plan["identity"])
    return last


def independent(rows, plan, applied):
    # Evaluate the first two eligible windows. Never search for a later passing pair.
    identity, victim = plan["identity"], plan["victim"]
    boundary = applied + VERIFY["settle_seconds"]
    require([r["start"] for r in rows] == sorted(r["start"] for r in rows))
    selected = [r for r in rows if number(r["start"]) >= boundary][:VERIFY["windows"]]
    after = []
    for row in selected:
        state = window(row, identity, victim)
        require(row["end"] <= boundary+120)
        snapshot = row["final"]
        require(snapshot["frontend"] == victim and snapshot["ready"] == [min(identity["workers"])])
        if snapshot["policy"] != plan["restore"]:
            state = "failed"
        else:
            require(snapshot["rv"] != plan["resource_version"])
        after.append(dict(started_at=EPOCH+timedelta(seconds=row["start"]),
                          ended_at=EPOCH+timedelta(seconds=row["end"]), sample=state))
    first = EPOCH+timedelta(seconds=boundary)
    result, _, _ = verdict(after, {"sample": None}, first, lambda state, _: state)
    return {"verified": "healthy"}.get(result, result)


def replay(data):
    result = dict(mode="offline_simulation", live_credit=False, review="blocked",
                  independent="inconclusive", native="inconclusive", clean=False, comparison="inconclusive")
    try:
        plan = proposal(data)
        result["revision"] = digest(plan)
        result["proposed_change"] = {k: plan[k] for k in ("field", "expected", "restore", "resource_version")}
        result["diagnosis"] = "Local policy leaves the frontend worker without a ready recommendation endpoint"
        applied = receipt(data, plan)
        result["review"] = "consistent"
    except (ValueError, TypeError, KeyError, OverflowError, IndexError):
        return result
    try:
        result["independent"] = independent(data["after"], plan, applied)
    except (ValueError, TypeError, KeyError, OverflowError):
        pass
    try:
        native = data["native"]
        require(native["actor"] == "upstream" and native["identity"] == plan["identity"]
                and applied < number(native["at"]) <= applied+135 and type(native["success"]) is bool)
        if native["success"]:
            require(native["probe_node"] == plan["victim"] and native["probe_ok"] is True)
        result["native"] = "pass" if native["success"] else "fail"
    except (ValueError, TypeError, KeyError, OverflowError):
        pass
    if result["independent"] == "healthy" and result["native"] == "pass":
        result["comparison"] = "both_pass"
    elif result["independent"] == "failed" or result["native"] == "fail":
        result["comparison"] = "failure"
    try:
        reset = data["reset"]
        require(reset["identity"] == plan["identity"] and reset["disposed"] is True and reset["ready"] is True)
        require(number(reset["at"]) > max([data["native"]["at"]] + [r["end"] for r in data["after"]]))
        require(digest(reset["after"]) == plan["original"])
        result["clean"] = reset["residue"] == []
    except (ValueError, TypeError, KeyError, OverflowError):
        pass
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript", type=Path)
    args = parser.parse_args()
    result = replay(json.loads(args.transcript.read_text(encoding="utf8")))
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["comparison"] == "both_pass" and result["clean"] else 1)
