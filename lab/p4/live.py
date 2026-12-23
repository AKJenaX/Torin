"""One bounded, isolated lab trial. The operator approves separately, never here."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import random
import subprocess
import sys
import time
from urllib.error import HTTPError
from uuid import uuid4

import grpc

from common import (CONFIG, CONTROL, FLAG, HERE, LAB, ROOT, api, cmd, database_size,
                    preflight, probe, provenance, save, sha, stamp)

sys.path.insert(0, str(ROOT/"app"))
from verification import classify


def switched(good, key):
    if not key:
        return good
    head, sep, tail = good.partition(f'"{key}":'.encode())
    changed = head + sep + tail.replace(b'"off"', b'"on"', 1)
    desired = json.loads(good)
    desired["flags"][key]["defaultVariant"] = "on"
    if json.loads(changed) != desired or not sep:
        raise ValueError("Unexpected fixture format")
    return changed


def change(before, after):
    if FLAG.is_symlink() or FLAG.read_bytes() != before:
        raise RuntimeError("Unexpected external fixture change")
    if before != after:
        FLAG.write_bytes(after)
    return time.time()


def prepare(data, good, test):
    time.sleep(data["jitter"])
    data["start"] = change(good, test)
    print("Started", data["case"], data["start"], flush=True)


def active_cases(previous):
    return [i for i in api("incidents") if i["id"] not in previous and
            (i["environment"], i["service"]) == ("p0", "ad")]


def control(data, good, test, call):
    probe(call, 20)
    prepare(data, good, test)
    with ThreadPoolExecutor(1) as pool:
        load = pool.submit(probe, call, CONFIG["calls"])
        time.sleep(12)
        data["ad_cpu"] = float(cmd("docker", "stats", "--no-stream", "--format",
                                    "{{.CPUPerc}}", "ad").rstrip("%"))
        data["load"] = load.result()
    data["end"] = change(test, good)
    if data["case"] == "confounder":
        logs = subprocess.run(["docker","logs","--since",str(int(data["start"])),"ad"],
                              capture_output=True, text=True, timeout=15, check=True)
        data["cpu_workers_started"] = "workers to simulate high CPU load" in logs.stdout + logs.stderr


def observe(data, good, test, previous):
    session = data["session"]
    args = ["pwsh", "-NoProfile", "-File", "lab/p1.ps1", "run", "-T", "--rm", "--no-deps"]
    if data["case"] == "dropout":
        args.extend(["-v", f"{HERE/'dropout.py'}:/app/p4_dropout.py:ro",
                     "torin-observer", "python", "-u", "p4_dropout.py", session])
    else:
        args.extend(["torin-observer", "python", "-u", "observer.py", session, "--windows", "16"])
    log = LAB / ".runtime" / (session+".log")
    with log.open("x") as f:
        child = subprocess.Popen(args, cwd=ROOT, stdout=f, stderr=f)
    try:
        monitor(data, good, test, previous, child, log)
    finally:
        if child.poll() is None:
            names = cmd("docker", "ps", "--filter", "name=torin-p0-torin-observer-run-", "--format", "{{.Names}}")
            for name in names.splitlines():
                if session in json.loads(cmd("docker", "inspect", "-f", "{{json .Config.Cmd}}", name)):
                    cmd("docker", "stop", name)


def monitor(data, good, test, previous, child, log):
    session = data["session"]
    deadline = time.monotonic()+480
    action = None
    seen = 0
    while time.monotonic() < deadline:
        windows = api("observations/"+session)
        if len(windows) > seen:
            seen = len(windows)
            latest = windows[-1]["sample"]
            print("Window", windows[-1]["id"], classify(latest), latest["errors"], flush=True)
            # The first scrape may still include idle time. Wait for steady traffic.
            if ("start" not in data and classify(latest) == "healthy"
                    and .9 * CONFIG["rate"] <= latest["rate"] <= 1.1 * CONFIG["rate"]):
                prepare(data, good, test)
            elif "start" in data and action is None and len(windows) >= 3 and all(
                    classify(w["sample"]) == "fault" for w in windows[-2:]):
                matches = active_cases(previous)
                if len(matches) == 1:
                    incident = api("incidents/"+str(matches[0]["id"]))
                    runs = incident["investigations"]
                    if runs and runs[0]["report"]["outcome"] == "ranked":
                        try:
                            action = api(f"incidents/{incident['id']}/actions",
                                         dict(session_id=session, request_id=str(uuid4()),
                                              investigation_id=runs[0]["id"], before=sha(test)))
                        except HTTPError as exc:
                            if exc.code != 409:
                                raise
                            data["policy_conflict"] = json.load(exc)["detail"]
                            print("Policy conflict", data["policy_conflict"], flush=True)
                            break
                        print("Review", action["id"], action["revision"], action["plan"], flush=True)
        if action:
            data["action"] = api("actions/"+str(action["id"]))
            state = data["action"]["state"]
            if state in ("verified","inconclusive","failed","expired","rejected","blocked","unknown"):
                break
        if child.poll() is not None:
            if child.returncode:
                raise RuntimeError(f"Observer failed. Inspect {log.name}")
            break
        time.sleep(2)
    if action:
        data["action"] = api("actions/"+str(action["id"]))
    data["observations"] = api("observations/"+session)
    if child.poll() is None and data.get("action", {}).get("state") in ("verified","inconclusive","failed"):
        child.wait(timeout=30)
    receipt = data.get("action", {}).get("events", {}).get("receipt")
    if receipt and receipt["outcome"] == "applied" and FLAG.read_bytes() == good:
        from datetime import datetime
        data["end"] = datetime.fromisoformat(receipt["recorded_at"]).timestamp()
    print("Outcome", data.get("action",{}).get("state","no action"), flush=True)


def capture(data, previous):
    data["incidents"] = [api("incidents/"+str(i["id"])) for i in active_cases(previous)]
    for incident in data["incidents"]:
        incident["investigations"] = [
            api(f"incidents/{incident['id']}/investigations/{r['id']}")
            for r in incident["investigations"]]
    data["db_after"] = database_size()
    logs = cmd("docker", "logs", "--since", str(data["start"]), "--until", str(data["finish"]), CONTROL[1])
    data["http"] = dict(health=logs.count('GET /health '),
                        webhooks=logs.count('POST /v1/alerts/alertmanager '),
                        other_v1=logs.count(' /v1/') - logs.count('POST /v1/alerts/alertmanager '))


def exercise(case, seed):
    good = preflight()
    test = switched(good, CONFIG["scenarios"][case]["flag"])
    run_id = stamp()+"-"+case+"-"+str(seed)
    path = LAB / ".runtime" / (run_id+".json")
    data = dict(run=run_id, case=case, seed=seed, session=str(uuid4()), provenance=provenance(),
                jitter=random.Random(seed).randint(*CONFIG["onset_jitter_seconds"]),
                valid=False, fixture_before=sha(good), fixture_test=sha(test))
    print(run_id, data["session"], flush=True)
    previous = {i["id"] for i in api("incidents")}
    data["db_before"] = database_size()
    try:
        with grpc.insecure_channel("127.0.0.1:19555") as channel:
            grpc.channel_ready_future(channel).result(timeout=20)
            call = channel.unary_unary("/"+CONFIG["scope"]["rpc"])
            if case in ("healthy","confounder"):
                control(data, good, test, call)
            else:
                observe(data, good, test, previous)
            if "start" not in data:
                raise RuntimeError("No healthy baseline")
            if "end" not in data:
                data["cleanup"] = True
                data["end"] = change(test, good)
            # A cleanup can never count as a verified recovery.
            data["post"] = probe(call, CONFIG["calls"])
            data["finish"] = time.time()
            capture(data, previous)
            data["fixture_after"] = sha(FLAG.read_bytes())
            data["valid"] = True
    except BaseException as exc:
        data["harness_error"] = type(exc).__name__
        raise
    finally:
        try:
            if test != good and FLAG.read_bytes() == test:
                data["cleanup"] = True
                data["end"] = change(test, good)
        finally:
            save(path, data)
            print("Saved", path, flush=True)
    if data["post"]["errors"] or data["fixture_after"] != sha(good):
        raise RuntimeError("Post-check failed. Stop and inspect before any subsequent injection.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=CONFIG["scenarios"])
    parser.add_argument("seed", type=int, choices=CONFIG["seeds"])
    args = parser.parse_args()
    exercise(args.case, args.seed)
