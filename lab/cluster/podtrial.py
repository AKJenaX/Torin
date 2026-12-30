"""Lab operator: relay an observed incident and request a review. No approval credential."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from urllib.request import Request, urlopen
from uuid import UUID, uuid5

BASE = "http://127.0.0.1:18000/v1/"
RUNTIME = Path(__file__).resolve().parents[1] / ".runtime"
sys.path.insert(0, str(RUNTIME.parents[1] / "app"))
import podpolicy


def api(path, role=None, body=None):
    request = Request(BASE+path)
    if role:
        token = (RUNTIME/(role+"_token")).read_text().strip()
        request.add_header("Authorization", "Bearer "+token)
        request.add_header("Content-Type", "application/json")
        request.data = json.dumps(body).encode()
    with urlopen(request, timeout=12) as response:
        return json.load(response)


def relay(session, row, resolved=False):
    alert = dict(status="resolved" if resolved else "firing", fingerprint=str(session),
                 startsAt=row["started_at"], labels=dict(environment="cm-"+str(session),
                 service="web", alertname="PodFailure", severity="warning"))
    if resolved:
        alert["endsAt"] = datetime.now(timezone.utc).isoformat()
    return api("alerts/alertmanager", "webhook", dict(alerts=[alert]))


def trial(mode, session):
    rows = api("observations/"+str(session))
    if mode == "fire":
        row = rows[-1]
        sample = row["sample"]
        if podpolicy.classify(sample) != "fault":
            raise ValueError("Wait for a full outage window")
        if any(i["environment"] == "cm-"+str(session) for i in api("incidents")):
            raise ValueError("Session already reported")
        return relay(session, row)
    incident, = [i for i in api("incidents") if i["environment"] == "cm-"+str(session)]
    path = f"incidents/{incident['id']}"
    detail = api(path)
    event, = [e for e in detail["events"] if e["status"] == "firing"]
    row, = [w for w in rows if w["started_at"] == event["payload"]["startsAt"]
            or datetime.fromisoformat(w["started_at"]) == datetime.fromisoformat(event["payload"]["startsAt"])]
    if mode == "close":
        if not any(a["state"] == "verified" and a["plan"]["session"] == str(session)
                   for a in detail["actions"]):
            raise ValueError("Independent verification required")
        return relay(session, row, True)
    if mode == "clear-late":
        action, = [a for a in detail["actions"] if a["plan"]["session"] == str(session)]
        if action["state"] not in ("failed", "inconclusive"):
            raise ValueError("Requires an unsuccessful verification")
        end = datetime.fromisoformat(action["events"]["verification"]["recorded_at"])
        baseline, = [w["sample"] for w in rows if w["id"] == action["baseline_id"]]
        latest = rows[-2:]
        gap = (datetime.fromisoformat(latest[1]["started_at"]) -
               datetime.fromisoformat(latest[0]["ended_at"])).total_seconds()
        if (datetime.fromisoformat(latest[0]["started_at"]) <= end or not 0 <= gap <= 4
                or not all(podpolicy.classify(w["sample"], baseline) == "healthy" for w in latest)):
            raise ValueError("Need two later independent healthy windows")
        return relay(session, row, True)
    run = detail["investigations"][0]
    if mode == "propose":
        target = json.dumps(row["sample"]["final"], sort_keys=True, separators=(",", ":")).encode()
        body = dict(session_id=str(session), request_id=str(uuid5(session, "delete_podchaos")),
                    investigation_id=run["id"], before=hashlib.sha256(target).hexdigest())
        proposal = api(path+"/actions", "proposer", body)
        return dict(id=proposal["id"], state=proposal["state"], revision=proposal["revision"], plan=proposal["plan"])
    evidence = dict(incident=detail, investigation=api(path+f"/investigations/{run['id']}"), observations=rows)
    output = RUNTIME / f"pod-{session}.json"
    with output.open("x", encoding="utf-8") as f:
        json.dump(evidence, f, indent=2, allow_nan=False)
    return dict(output=output.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["fire", "propose", "close", "clear-late", "export"])
    parser.add_argument("session", type=UUID)
    args = parser.parse_args()
    print(json.dumps(trial(args.mode, args.session), indent=2))
