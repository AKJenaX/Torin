"""Replay only the timed PodChaos control. An expiry cannot earn action credit."""
from datetime import datetime, timedelta
import json
from pathlib import Path

from oracle import assess, pod_state


def classify_window(row):
    calls = row["calls"]
    if len(calls) != 5 or any(type(code) is not int for code in calls):
        return "inconclusive"
    reachable = None
    if all(code == 0 for code in calls):
        reachable = True
    elif all(code in (7, 22, 28) for code in calls):
        reachable = False
    conditions = row["conditions"]
    injected = False
    if row["experiment"]:
        injected = None
        if conditions.get("Selected") != "True":
            return "inconclusive"
        status = conditions.get("AllRecovered"), conditions.get("AllInjected")
        if status == ("True", "False"):
            injected = False
        elif status == ("False", "True"):
            injected = True
    return pod_state(injected, row["ready"] == [row["pod_uid"]], reachable)


def replay(data):
    baseline, first, held, post1, post2 = rows = data["windows"]
    for field in ("cluster", "namespace", "deployment", "service", "spec", "pod", "pod_uid"):
        if len({row[field] for row in rows}) != 1:
            raise ValueError(f"Changed {field}")
    if (baseline["experiment"] or not held["experiment"]
            or any(row["experiment"] != held["experiment"] for row in rows[1:])):
        raise ValueError("Unexpected experiment identity")
    times = [datetime.fromisoformat(row[k]) for row in rows for k in ("start", "end")]
    if any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError("Overlapping observations")
    history = data["history"]
    applied, recovered = history["events"]
    start, end = (datetime.fromisoformat(e["timestamp"]) for e in history["events"])
    if (applied["operation"] != "Apply" or recovered["operation"] != "Recover"
            or applied["type"] != "Succeeded" or recovered["type"] != "Succeeded"
            or end - start != timedelta(seconds=90)
            or not times[1] < start <= times[2] < times[5] < end
            or times[6] < end + timedelta(seconds=15)):
        raise ValueError("Unconfirmed timed expiry or misaligned samples")
    if (history["id"] != "torin-probe/" + baseline["pod"]
            or history["injectedCount"] != 1 or history["recoveredCount"] != 1):
        raise ValueError("Unexpected target or injection count")
    for row in rows:
        if classify_window(row) != row["state"]:
            raise ValueError("Window result mismatch")
    if first["state"] != "fault" or any(w["image"] != baseline["image"] for w in (post1, post2)):
        raise ValueError("Missing failure or unrestored image")
    result = assess(baseline["state"], held["state"], [post1["state"], post2["state"]],
                    original_spec=baseline["spec"], restored_spec=post2["spec"],
                    remaining_resources=data["residuals"])
    cleanup = data["cleanup"]
    result["clean"] = (result["clean"] and cleanup["profile_deleted"] is True
                       and cleanup["crds_before"] == cleanup["crds_after"]
                       and cleanup["remaining_podchaos"] == 0
                       and "torin-probe" not in cleanup["namespaces_before_and_after"]
                       and set(cleanup["docker_name_checks"]) == {"container", "network", "volume"}
                       and datetime.fromisoformat(cleanup["checked_at"]) > times[-1])
    return dict(result, attribution="timed expiry", approved_actions=0)


if __name__ == "__main__":
    evidence = Path(__file__).with_name("pod-expiry.json")
    print(json.dumps(replay(json.loads(evidence.read_bytes())), indent=2))
