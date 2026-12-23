"""Offline P2 paired comparison, held-out topology and P3 counterfactuals."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from math import ceil

import compare
from comparison_cases import ABSTAIN, ERROR
import p2
import ranking
from verification import VERIFY, classify, verdict

from common import CONFIG, LAB


def paired():
    run = json.loads((LAB/"p2-comparison.json").read_text(encoding="utf-8"))
    compare.replay(run)
    results = {}
    for method in ("baseline", "model"):
        rows = run["rows"]
        labeled = [r for r in rows if r["expected"] != ABSTAIN]
        elapsed = sorted(r[method]["ms"] for r in rows)
        results[method] = dict(
            **run["summary"][method], labeled=len(labeled),
            p50_ms=elapsed[ceil(len(rows)*.5)-1], p95_ms=elapsed[ceil(len(rows)*.95)-1],
            wrong_ranked=sum(not r[method]["correct"] and r[method]["answer"] != ABSTAIN for r in rows),
            missed_rank=sum(r[method]["answer"] == ABSTAIN for r in labeled),
            top1=sum(r[method]["correct"] for r in labeled),
            top2=sum(not r[method]["decision"]["abstain"] and
                     r["expected"] in r[method]["decision"]["order"][:2] for r in labeled),
            tokens=sum(r[method].get("tokens", 0) for r in rows),
            cached=sum(r[method].get("cached", 0) for r in rows))
    return results


def held_out():
    # An unseen second service hop, a benign second hop and indistinguishable siblings.
    results = []
    for case, targets, expected in [
        ("leaf", [("inventory", True)], "inventory/Downstream failure or delay"),
        ("benign", [("inventory", False)], ERROR),
        ("ambiguous", [("inventory", True), ("pricing", True)], ABSTAIN),
    ]:
        data = p2.fixture()
        nodes = data["jaeger"]["result"]["resourceSpans"]
        nodes.append(p2.resource("catalog", "4"*16, p2.ROOT, 30, False))
        for i, (service, error) in enumerate(targets, 5):
            nodes.append(p2.resource(service, str(i)*16, "4"*16, 20, error))
        ctx = p2.context(p2.collect(data))
        prediction = compare.evaluate(ctx, expected, compare.baseline(ctx))
        results.append(dict(case=case, expected=expected, input_sha256=compare.digest(ctx), **prediction))
    return results


def parse_windows(data):
    return [dict(w, started_at=datetime.fromisoformat(w["started_at"]),
                 ended_at=datetime.fromisoformat(w["ended_at"])) for w in data["observations"]]


def eligible(windows, receipt):
    boundary = datetime.fromisoformat(receipt["recorded_at"]) + timedelta(seconds=VERIFY["settle_seconds"])
    return [w for w in windows if w["started_at"] >= boundary][:VERIFY["windows"]], boundary


def counterfactuals():
    saved = json.loads((LAB/"p3-acceptance.json").read_text(encoding="utf-8"))
    action = saved["action"]
    windows = parse_windows(saved)
    base, fault = (next(w for w in windows if w["id"] == action[key]) for key in ("baseline_id", "fault_id"))
    after, boundary = eligible(windows, action["events"]["receipt"])
    results = {"healthy": classify(base["sample"]),
               "outage": classify(dict(fault["sample"], errors=300, ratio=1), base["sample"])}
    for case in ("noop", "probe_error", "load_drop", "telemetry_loss", "stale", "restore", "missing_window"):
        trial = deepcopy(after)
        if case == "missing_window":
            trial.pop()
        for w in trial:
            sample = w["sample"]
            if case == "noop":
                w["sample"] = fault["sample"]
            elif case == "probe_error":
                sample.update(other_errors=1)
            elif case == "load_drop":
                sample.update(rate=1)
            elif case == "telemetry_loss":
                sample.pop("ratio")
            elif case == "stale":
                sample.update(age=60)
        results[case] = verdict(trial, base, boundary)[0]
    if results != CONFIG["offline_controls"]:
        raise ValueError(f"Verification regression {results}")
    return results
