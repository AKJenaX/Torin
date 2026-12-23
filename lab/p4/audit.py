"""Cross-check recorded P1/P2 inputs and replay P3 without a database or network."""
from datetime import datetime
import math
import random

from common import CONFIG
from controls import eligible, parse_windows
from compare import digest, key
from comparison_cases import ABSTAIN, ERROR
import ranking
from verification import VERIFY, classify, verdict


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    require(parsed.tzinfo is not None, "Missing timezone")
    return parsed.timestamp()


def check_probe(probe):
    n = CONFIG["calls"]
    require(probe["calls"] == len(probe["ms"]) == n and 0 < probe["seconds"]
            and all(math.isfinite(x) and x >= 0 for x in probe["ms"])
            and all(type(x) is int and x > 0 for x in probe["errors"].values())
            and sum(probe["errors"].values()) <= n, "Incomplete probe measurements")


def match(data):
    """One detection per new incident. Only the first in-scope match earns credit."""
    expect = CONFIG["scenarios"][data["case"]]["alert"]
    start = data["start"]
    deadline = min(data["end"], start + CONFIG["timeout_seconds"])
    candidates = []
    for incident in data["incidents"]:
        if (incident["environment"], incident["service"]) != ("p0", "ad"):
            continue
        firing = sorted((e for e in incident["events"] if e["status"] == "firing"),
                        key=lambda e: timestamp(e["received_at"]))
        if not firing:
            continue
        event = firing[0]
        at = timestamp(event["received_at"])
        if start <= at <= data["finish"]:
            candidates.append((at, incident["id"], event))
    for at, _, event in sorted(candidates, key=lambda item: item[:2]):
        if expect and at <= deadline and event["payload"]["labels"]["alertname"] == expect:
            return event, len(candidates)-1
    return None, len(candidates)


def evidence(incident, run):
    ctx = run["inputs"]
    event = next(e for e in incident["events"] if e["id"] == run["event_id"])
    labels = event["payload"]["labels"]
    require(run["version"] == ranking.VERSION and ctx["event_id"] == event["id"]
            and event["status"] == "firing" and ctx["alert_name"] == labels["alertname"]
            and ctx["service"] == incident["service"] == labels["service"]
            and ctx["environment"] == incident["environment"] == labels["environment"]
            and abs(ctx["start"] - timestamp(event["payload"]["startsAt"])) < .001,
            "Investigation event mismatch")
    rows = {r["source"]: r for r in incident["evidence"] if r["event_id"] == run["event_id"]}
    require(set(rows) == set(ctx["sources"]), "Source set changed")
    for source, saved in ctx["sources"].items():
        require(all(saved[k] == rows[source][k] for k in ("state", "snapshot", "query"))
                and timestamp(saved["collected_at"]) == timestamp(rows[source]["collected_at"]),
                "Evidence snapshot mismatch")
    report = ranking.validate(ctx, run["report"])
    findings = [f for h in report.ranking for f in h.support + h.opposition]
    refs = {f"{event['id']}/{s}" for s, row in rows.items() if row["state"] == "complete"}
    require(all(f.evidence in refs for f in findings), "Unbound evidence reference")
    joined = False
    if all(rows.get(s, {}).get("state") == "complete" for s in ranking.SOURCES):
        joined = bool(ranking.signal(rows["Prometheus"]["snapshot"], ctx["start"]) and
                      ranking.join(rows["OpenSearch"]["snapshot"], rows["Jaeger"]["snapshot"], ctx["start"]))
    order = [key(h) for h in report.ranking] if report.outcome != ABSTAIN else []
    return dict(diagnosis=order[0] if order else ABSTAIN, top1=order[:1] == [ERROR],
                top2=ERROR in order[:2], joined=joined, claims=len(findings),
                opposition=sum(f.points < 0 for f in findings), valid_report=True,
                investigation_s=round(timestamp(run["created_at"]) - timestamp(event["received_at"]), 3))


def action_audit(data, runs):
    action = data["action"]
    plan, events, revision = action["plan"], action["events"], action["revision"]
    run = runs[action["investigation_id"]]
    require(digest(plan) == revision and plan["verify"] == VERIFY
            and (plan["actor"], plan["expected"], plan["desired"]) == ("proposer", "on", "off")
            and plan["session"] == action["session_id"] == data["session"]
            and plan["event"] == run["event_id"] and plan["investigation"] == run["id"]
            and plan["request_id"] == action["request_id"] and plan["incident"] == action["incident_id"]
            and plan["evidence_sha256"] == digest(run["inputs"])
            and plan["report_sha256"] == digest(run["report"])
            and plan["target"] == "p0/ad/adFailure" and plan["action"] == "restore_ad_flag"
            and plan["before"] == data["fixture_test"] and plan["after"] == data["fixture_before"]
            and plan["expires"] == timestamp(action["expires_at"]), "Proposal binding failed")
    windows = parse_windows(data)
    by_id = {s["id"]: s for s in windows}
    base, fault = by_id[plan["baseline"]], by_id[plan["fault"]]
    require(len(by_id) == len(windows) and all(s["session_id"] == data["session"] for s in windows)
            and all(s["started_at"] < s["ended_at"] for s in windows)
            and 0 <= timestamp(action["created_at"])-fault["ended_at"].timestamp() <= 45
            and plan["baseline"] == action["baseline_id"] and plan["fault"] == action["fault_id"]
            and classify(base["sample"]) == "healthy" and classify(fault["sample"], base["sample"]) == "fault"
            and base["ended_at"].timestamp() <= data["start"] <= fault["started_at"].timestamp()
            and all(a["ended_at"] <= b["started_at"] for a, b in zip(windows, windows[1:])),
            "Missing or mismatched independent observations")
    held = [w["sample"] for w in windows if data["start"] <= w["started_at"].timestamp()
            and w["id"] <= fault["id"]]
    require(len(held) >= 2 and all(classify(s) == "fault" for s in held[-2:]), "Missing held control")
    result = dict(held_errors=sum(s["errors"] for s in held[-2:]),
                  observer_windows=len(windows),
                  held_calls=sum(s["calls"] for s in held[-2:]), attempted="claim" in events)
    prior = timestamp(action["created_at"])
    state = "pending"
    for stage, actor in (("decision", "approver"), ("claim", "executor"),
                         ("receipt", "executor"), ("verification", "observer")):
        if stage not in events:
            continue
        event = events[stage]
        at = timestamp(event["recorded_at"])
        require(event["actor"] == actor and event["action_id"] == action["id"]
                and event["stage"] == stage and prior <= at
                and (stage == "verification" or event["detail"]["revision"] == revision),
                "Invalid event sequence or revision")
        if stage == "decision":
            require(event["outcome"] in ("approved", "rejected"), "Invalid decision")
            result["approval_s"] = round(at-prior, 3)
        elif stage == "claim":
            require(state == "approved" and at <= plan["expires"] and event["outcome"] == "executing"
                    and event["detail"]["before"] == plan["before"], "Unapproved execution")
        elif stage == "receipt":
            require((state == "executing" and event["outcome"] in ("applied", "unknown", "reconciled", "blocked"))
                    or (state == "approved" and event["outcome"] in ("blocked", "unknown")),
                    "Out-of-sequence receipt")
            if event["outcome"] == "applied":
                require(event["detail"]["observed"] == plan["after"] and data["end"] == at
                        and not data.get("cleanup"), "Unconfirmed fixture revision")
        else:
            require(state in ("applied", "reconciled"), "Unconfirmed execution")
            after, boundary = eligible(windows, events["receipt"])
            status, states, sustained = verdict(after, base, boundary)
            detail = dict(fault=fault["id"], baseline=base["id"], windows=[s["id"] for s in after],
                          sustained=sustained, classifications=states)
            require(event["detail"] == detail and event["outcome"] == status
                    and all(s["ended_at"].timestamp() <= at for s in after)
                    and (len(after) == VERIFY["windows"] or at >= boundary.timestamp()+120),
                    "Observer verdict mismatch")
            result["verification_calls"] = sum(w["sample"]["calls"] for w in after)
            result["verification_errors"] = sum(w["sample"]["errors"] + w["sample"]["other_errors"] for w in after)
            result["missing_metrics"] = sum("telemetry_error" in w["sample"] for w in after)
            result["decision_s"] = round(at-prior, 3)
            if status == "verified":
                result.update(recovery_s=round(at-data["start"], 3), execution_to_verified_s=round(at-prior, 3))
        state, prior = event["outcome"], at
    if state in ("pending", "approved") and data["finish"] >= plan["expires"]:
        state = "expired"
    require(state == action["state"], "Incorrect terminal state")
    return dict(result, state=state)


def score(data):
    scenario = CONFIG["scenarios"][data["case"]]
    require(data["seed"] in CONFIG["seeds"] and data["jitter"] ==
            random.Random(data["seed"]).randint(*CONFIG["onset_jitter_seconds"]), "Scenario seed mismatch")
    row = dict(run=data["run"], case=data["case"], seed=data["seed"], valid=data["valid"])
    if not data["valid"]:
        return dict(row, harness_error=data["harness_error"])
    check_probe(data["post"])
    require(data["start"] < data["end"] <= data["finish"]
            and data["fixture_before"] == data["fixture_after"]
            and (data["fixture_before"] == data["fixture_test"]) == (scenario["flag"] is None),
            "Invalid timing or fixture reset")
    positive = bool(scenario["alert"])
    event, fp = match(data)
    row.update(positive=positive, tp=int(bool(event)), fp=fp, tn=int(not positive and not fp),
               fn=int(positive and not event), state="no_action" if positive else "control",
               attempted=False, db_growth=data["db_after"]-data["db_before"], **data["http"],
               exposure_s=round(data["finish"]-data["start"], 3),
               post_errors=sum(data["post"]["errors"].values()))
    if not positive:
        check_probe(data["load"])
        row.update(ad_cpu=data["ad_cpu"], errors=sum(data["load"]["errors"].values()))
        if data["case"] == "confounder":
            require(data["cpu_workers_started"], "Unconfirmed CPU confounder")
    if event:
        row["detection_s"] = round(timestamp(event["received_at"])-data["start"], 3)
        row["collection_attempts"] = event["attempts"]
    runs = {}
    for incident in data["incidents"]:
        for run in sorted(incident["investigations"], key=lambda r: r["id"]):
            outcome = evidence(incident, run)
            runs[run["id"]] = run
            if event and run["event_id"] == event["id"] and "diagnosis" not in row:
                row.update(outcome)
    if "action" in data:
        action = data["action"]
        require(positive and any(i["id"] == action["incident_id"] and action in i["actions"]
                                 and runs[action["investigation_id"]] in i["investigations"]
                                 for i in data["incidents"]), "Unbound action")
        row.update(action_audit(data, runs))
    if positive:
        row["expected_outcome"] = row["state"] == scenario["expected"]
    if "policy_conflict" in data:
        row["policy_conflict"] = data["policy_conflict"]
    return row
