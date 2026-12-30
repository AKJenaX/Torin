"""Policy for a single injected PodChaos experiment in the disposable lab."""
from datetime import datetime, timedelta
from uuid import UUID

ACTION = "delete_podchaos"
VERSION = "pod-failure-v1"
SOURCE = "PodProbe"
TARGET = "torin-probe/approved-failure"
IMAGE = "docker.io/library/nginx@sha256:30f1c0d78e0ad60901648be663a710bdadf19e4c10ac6782c235200619158284"
VERIFY = dict(version=VERSION, settle_seconds=15, windows=2, calls=300, max_p95_ms=500)
IDENTITY = ("cluster", "namespace", "deployment", "service", "pod", "pod_uid", "spec")


def session(environment):
    if environment.startswith("cm-"):
        try:
            return UUID(environment[3:])
        except ValueError:
            pass
    return None


def classify(sample, baseline=None):
    try:
        if (sample["kind"] != VERSION or sample["calls"] != VERIFY["calls"]
                or not 29 <= sample["seconds"] <= 32 or sample["other_errors"]
                or not 0 <= sample["connect_timeouts"] <= sample["errors"] <= sample["calls"]
                or not 0 <= sample["p95_ms"] < float("inf")
                or sample["initial"] != sample["final"]):
            return "inconclusive"
        state = sample["final"]
        if not all(state[k] for k in IDENTITY):
            return "inconclusive"
        if baseline and any(state[k] != baseline["final"][k] for k in IDENTITY):
            return "inconclusive"
        fault = state["experiment"]
        if (fault is None and state["image"] == IMAGE and state["ready"] is True
                and sample["errors"] == 0 and sample["p95_ms"] <= VERIFY["max_p95_ms"]):
            return "healthy"
        if (fault and fault["injected"] is True and fault["uid"] and fault["rv"]
                and state["image"] == "gcr.io/google-containers/pause:latest"
                and sample["errors"] - sample["connect_timeouts"] >= 10
                and state["ready"] is False and sample["errors"] == sample["calls"]):
            return "fault"
        return "degraded"
    except (KeyError, TypeError, ValueError):
        return "inconclusive"


def report(ctx):
    source = ctx["sources"].get(SOURCE, {})
    sample = source.get("snapshot", {})
    valid = (session(ctx["environment"]) and ctx["service"] == "web"
             and ctx["alert_name"] == "PodFailure" and source.get("state") == "complete"
             and classify(sample) == "fault")
    if not valid:
        return dict(outcome="insufficient_evidence", ranking=[], gaps=["Missing matched outage"], checks=[])
    ref = f"{ctx['event_id']}/{SOURCE}"
    votes = [dict(evidence=ref, observation=msg, points=1) for msg in (
        "PodChaos reports injection on the sole web pod", "No ready endpoint", "300 failed connections")]
    return dict(outcome="ranked", ranking=[dict(service="web", mechanism="Injected pod failure",
                score=len(votes), support=votes, opposition=[])], gaps=[],
                checks=["Recheck live pod identity, experiment revision and Service reachability."])


def measurements(samples, run, now, require):
    ctx = run["inputs"]
    source = ctx["sources"][SOURCE]
    saved = next((w for w in samples if w["id"] == source["query"]["observation"]), None)
    require(saved and saved["sample"] == source["snapshot"], "Unbound observer evidence")
    base = next((w for w in reversed(samples) if w["ended_at"] <= saved["started_at"]
                 and classify(w["sample"]) == "healthy"), None)
    require(base and now-base["started_at"] < timedelta(minutes=12), "Missing fresh pod baseline")
    last = samples[-1]
    require(timedelta(0) <= now-last["ended_at"] <= timedelta(seconds=45)
            and saved["started_at"] <= run["starts_at"] <= saved["ended_at"]
            and classify(saved["sample"], base["sample"]) == "fault"
            and classify(last["sample"], base["sample"]) == "fault"
            and last["sample"]["final"] == saved["sample"]["final"], "Stale or changed pod fault")
    require(safe_deadline(saved["sample"]["final"]) > now, "Insufficient time before automatic expiry")
    return base, saved


def safe_deadline(state):
    # Leave time for settling, two complete windows and observer scheduling.
    return datetime.fromisoformat(state["experiment"]["expires"]) - timedelta(seconds=150)
