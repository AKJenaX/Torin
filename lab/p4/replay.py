"""Re-evaluate saved trials, never connecting to the lab, database or model."""
import argparse
from collections import Counter
import csv
import io
import json
import math
from pathlib import Path
from statistics import mean
import sys

from common import CONFIG, CONTROL, HERE, LAB, ROOT, sha

sys.path[:0] = [str(ROOT/"app"), str(ROOT/"tests")]
import controls
from audit import check_probe, require, score
from comparison_cases import ABSTAIN

PUBLISHED = HERE / "results"


def fraction(n, d):
    return round(n / d, 5) if d else None


def stats(items):
    values = sorted(items)
    if not values:
        return dict(n=0, mean=None, p50=None, p95=None)
    require(all(math.isfinite(v) and v >= 0 for v in values), "Invalid timing")
    return dict(n=len(values), mean=round(mean(values), 3),
                p50=values[math.ceil(len(values)*.5)-1], p95=values[math.ceil(len(values)*.95)-1])


def profile(data):
    result = {}
    for mode in ("fixture", "enabled"):
        arm = data[mode]
        rows = arm["rows"]
        for r in rows:
            check_probe(r["load"])
        require([r["block"] for r in rows] == CONFIG["seeds"], "Incomplete load profile")
        latencies = [v for r in rows for v in r["load"]["ms"]]
        snapshots = [s["containers"] for r in rows for s in r["stats"]]
        expected = {n.lstrip("/") for n in data["provenance"]["images"]}
        if mode == "fixture":
            expected -= set(CONTROL)
        require(len(snapshots) == 3*len(rows) and all(set(s) == expected for s in snapshots),
                "Unmatched resource samples")
        def average(field):
            return round(mean(sum(c[field] for c in s.values()) for s in snapshots), 2)
        result[mode] = dict(samples=len(snapshots), cpu_percent=average("cpu"), rss_kib=average("rss_kib"),
                            latency_ms=stats(latencies), errors=sum(sum(r["load"]["errors"].values()) for r in rows),
                            rate=fraction(len(latencies), sum(r["load"]["seconds"] for r in rows)),
                            writable_growth=arm["after"]["writable_bytes"]-arm["before"]["writable_bytes"],
                            pg_growth=arm["after"]["postgres_bytes"]-arm["before"]["postgres_bytes"]
                            if mode == "enabled" else None)
    return result


def totals(all_rows):
    rows = [r for r in all_rows if r["valid"]]
    faults = [r for r in rows if r["positive"]]
    negative = [r for r in rows if not r["positive"]]
    healthy = [r for r in negative if r["case"] == "healthy"]
    tp, fp, fn, tn = (sum(r[k] for r in rows) for k in ("tp", "fp", "fn", "tn"))
    control_fp = sum(bool(r["fp"]) for r in negative)
    attempts = sum(r["attempted"] for r in faults)
    states = Counter(r["state"] for r in faults)
    verified = states["verified"]
    def total(field):
        return sum(r.get(field, 0) for r in faults)
    return dict(
        valid=len(rows), harness_failures=len(all_rows)-len(rows), faults=len(faults), controls=len(negative),
        by_scenario={case: dict(Counter(r["state"] for r in rows if r["case"] == case))
                     for case in CONFIG["scenarios"]},
        detection=dict(tp=tp, fp=fp, fn=fn, tn=tn, precision=fraction(tp, tp+fp), recall=fraction(tp, tp+fn),
                       control_fp=control_fp, fpr=fraction(control_fp, control_fp+tn),
                       healthy_incidents_per_hour=fraction(3600*sum(r["fp"] for r in healthy),
                                                          sum(r["exposure_s"] for r in healthy))),
        diagnosis=dict(reports=total("valid_report"), joined=total("joined"), claims=total("claims"),
                       opposition=total("opposition"), top1=total("top1"), top2=total("top2"),
                       abstained=sum(r.get("diagnosis") == ABSTAIN for r in faults),
                       missing=sum("diagnosis" not in r for r in faults),
                       wrong_ranked=sum("diagnosis" in r and r["diagnosis"] != ABSTAIN and not r["top1"]
                                        for r in faults)),
        recovery=dict(attempted=attempts, per_attempt=fraction(verified, attempts),
                      per_fault=fraction(verified, len(faults)), unresolved=len(faults)-verified,
                      expected=total("expected_outcome"), held_errors=total("held_errors"),
                      held_calls=total("held_calls"), verification_calls=total("verification_calls"),
                      verification_errors=total("verification_errors"), missing_metrics=total("missing_metrics"),
                      states={k: states[k] for k in sorted(set(states) | {"verified", "failed", "rejected",
                              "inconclusive", "expired", "blocked", "unknown", "no_action"})}),
        timings={k: stats(r[k] for r in faults if k in r) for k in
                 ("detection_s", "investigation_s", "approval_s", "decision_s",
                  "execution_to_verified_s", "recovery_s")},
        http={case: {k: sum(r[k] for r in rows if r["case"] == case)
                     for k in ("health", "webhooks", "other_v1")} for case in CONFIG["scenarios"]})


def provenance(meta):
    require(meta["demo"] == CONFIG["demo"] and meta["manifest"] ==
            sha((HERE/"manifest.json").read_bytes().replace(b"\r\n", b"\n")), "Scenario drift")
    locked = json.loads((LAB/"images.lock.json").read_text())["services"]
    images = {"/"+n: v["image"] for n, v in locked.items()}
    compose = (LAB/"compose.p1.yaml").read_text(encoding="utf-8")
    for name in CONTROL:
        actual = meta["images"]["/"+name]["image"]
        if name in CONTROL[:2]:
            require(actual == "torin-p1:local", "Unexpected TORIN image")
        else:
            require("@sha256:" in actual and "image: "+actual in compose, "Unexpected service digest")
        images["/"+name] = actual
    require({n: r["image"] for n, r in meta["images"].items()} == images, "Image pin mismatch")


def replay(paths, complete=False):
    results = dict(revision=CONFIG["revision"], inputs={}, rows=[])
    sessions = set()
    spans = []
    for path in sorted(paths, key=lambda p: p.name):
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        require(path.name not in results["inputs"], "Duplicate input")
        results["inputs"][path.name] = sha(raw)
        data = json.loads(raw)
        provenance(data["provenance"])
        if path.name.startswith("profile-"):
            require("profile" not in results, "Supply one matched resource profile")
            results["profile"] = profile(data)
            continue
        require(data["run"] == path.stem and data["session"] not in sessions, "Run identity mismatch")
        sessions.add(data["session"])
        results["rows"].append(score(data))
        if data["valid"]:
            spans.append((data["start"], data["finish"]))
    spans.sort()
    require(all(a[1] < b[0] for a, b in zip(spans, spans[1:])), "Overlapping trials")
    if complete:
        covered = {(r["case"], r["seed"]) for r in results["rows"] if r["valid"]}
        require("profile" in results and covered == {(c, s) for c in CONFIG["scenarios"] for s in CONFIG["seeds"]},
                "Missing scenario, seed or profile")
    results.update(summary=totals(results["rows"]), counterfactuals=controls.counterfactuals(),
                   held_out=controls.held_out(), paired=controls.paired())
    return results


def render(results):
    rows = results["rows"]
    stream = io.StringIO()
    keys = ["run", "case", "seed", "valid"]
    writer = csv.DictWriter(stream, keys+sorted(set().union(*(r.keys() for r in rows))-set(keys)),
                            lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return {"summary.json": json.dumps(results, allow_nan=False, sort_keys=True, indent=2)+"\n",
            "trials.csv": stream.getvalue()}


def export(results, directory, check=False):
    if not check:
        directory.mkdir(parents=True, exist_ok=False)
    for name, content in render(results).items():
        path = directory/name
        if check:
            require(path.read_text(encoding="utf-8") == content, f"Published {name} drift")
        else:
            with path.open("x", encoding="utf-8", newline="") as out:
                out.write(content)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path, help="Explicit trial or profile JSON files")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--out", type=Path, help="Create a fresh export directory")
    mode.add_argument("--check", action="store_true", help="Compare the full published corpus and exports")
    args = parser.parse_args()
    if args.files and args.check:
        parser.error("--check requires the published corpus")
    results = replay(args.files or (PUBLISHED/"raw").glob("*.json"), complete=not args.files)
    if args.out or args.check:
        export(results, args.out or PUBLISHED, args.check)
    print(json.dumps(results["summary"], indent=2))


if __name__ == "__main__":
    main()
