"""One-shot PodChaos deletion with Kubernetes UID and resourceVersion preconditions."""
import argparse

import httpx

from podclient import FAULT, client, snapshot
from podpolicy import ACTION, IDENTITY
from recovery import Conflict, LOCK, event, get, now, recheck, require
from store import connect

READ_ERRORS = (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, OSError)


def remove(kube, target):
    fault = target["experiment"]
    conditions = {"uid": fault["uid"], "resourceVersion": fault["rv"]}
    response = kube.request("DELETE", FAULT, json={"apiVersion": "v1", "kind": "DeleteOptions",
                                                 "preconditions": conditions})
    if response.status_code in (403, 404, 409, 422):
        raise Conflict(f"Deletion refused ({response.status_code})")
    response.raise_for_status()
    require(response.status_code in (200, 202), "Unexpected Kubernetes response")
    return response.status_code


def execute(action, revision):
    with connect() as db:
        db.execute("SELECT pg_advisory_lock(%s)", (LOCK,))
        p = get(db, action)
        require(p and p["revision"] == revision and p["plan"]["action"] == ACTION, "Wrong proposal")
        decision = p["events"].get("decision")
        require(decision and decision["actor"] == "approver" and decision["outcome"] == "approved"
                and decision["detail"]["revision"] == revision, "Approval required")
        if "receipt" in p["events"]:
            return p["events"]["receipt"]["outcome"]
        target = p["plan"]["resource"]
        detail = dict(revision=revision, uid=target["experiment"]["uid"], rv=target["experiment"]["rv"])
        result = "unknown"
        try:
            with client() as kube:
                if "claim" in p["events"]:
                    current = snapshot(kube)
                    if (all(current[k] == target[k] for k in IDENTITY) and current["experiment"] is None
                            and now(db) < p["expires_at"]):
                        result = "reconciled"
                else:
                    recheck(db, p)
                    require(snapshot(kube) == target, "Live target drift")
                    event(db, action, "claim", "executing", "executor", detail)
                    db.commit()
                    db.execute("SELECT pg_advisory_xact_lock(78105)")
                    db.execute("SELECT pg_advisory_xact_lock(hashtext(%s),hashtext('web'))",
                               ("cm-" + p["plan"]["session"],))
                    recheck(db, p)
                    require(snapshot(kube) == target, "Target changed after claim")
                    require(now(db) < p["expires_at"], "Approval expired")
                    detail["http_status"] = remove(kube, target)
                    result = "applied"
        except Conflict as exc:
            if "claim" not in p["events"]:
                result = "blocked"
            detail["reason"] = str(exc)
        except READ_ERRORS as exc:
            detail["reason"] = type(exc).__name__
        event(db, action, "receipt", result, "executor", detail)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", type=int)
    parser.add_argument("revision")
    args = parser.parse_args()
    try:
        outcome = execute(args.action, args.revision)
    except Conflict as exc:
        parser.error(str(exc))
    print(outcome)
    if outcome not in ("applied", "reconciled"):
        raise SystemExit(1)
