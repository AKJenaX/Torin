"""One-shot executor. The only P3 process with write access to /fixture."""
import argparse
import hashlib
import os
from pathlib import Path
import tempfile

from recovery import LOCK, Conflict, event, get, now, recheck, require
from store import connect

TARGET = Path("/fixture/demo.flagd.json")
GOOD = Path("/known-good.json")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_target(path):
    require(not path.is_symlink() and path.is_file(), "Unexpected target")
    return sha(path.read_bytes())


def restore(path, good, plan, authorize):
    data = good.read_bytes()
    require(sha(data) == plan["after"], "Known-good fixture changed")
    require(read_target(path) == plan["before"], "Fixture revision changed")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    try:
        tmp.chmod(0o644)
        authorize()
        require(read_target(path) == plan["before"], "Fixture revision changed")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def execute(action, revision, path=TARGET, good=GOOD):
    # Session lock survives the durable claim commit. A lost session releases the lock,
    # but the unique claim prevents all subsequent callers from writing again.
    with connect() as db:
        db.execute("SELECT pg_advisory_lock(%s)", (LOCK,))
        p = get(db, action)
        require(p and p["revision"] == revision, "Unknown or stale revision")
        require(p["plan"]["action"] == "restore_ad_flag", "Wrong executor")
        decision = p["events"].get("decision")
        require(decision and decision["outcome"] == "approved" and decision["actor"] == "approver"
                and decision["detail"]["revision"] == revision, "Approval required")
        if "receipt" in p["events"]:
            return p["events"]["receipt"]["outcome"]
        plan = p["plan"]
        detail = dict(revision=revision)
        if "claim" in p["events"]:
            # After a crash we can report observed state, never infer who changed it.
            try:
                detail["observed"] = read_target(path)
            except (OSError, Conflict):
                detail["observed"] = None
            result = "reconciled" if detail["observed"] == plan["after"] else "unknown"
        else:
            try:
                recheck(db, p)
                require(read_target(path) == plan["before"], "Fixture revision changed")
                event(db, action, "claim", "executing", "executor", dict(detail, before=plan["before"]))
                db.commit()

                def authorize():
                    # Serialize against last-minute resolution or evidence changes.
                    db.execute("SELECT pg_advisory_xact_lock(78105)")
                    db.execute("SELECT pg_advisory_xact_lock(hashtext('p0'),hashtext('ad'))")
                    recheck(db, p)
                    require(now(db) < p["expires_at"], "Expired approval")

                restore(path, good, plan, authorize)
                detail["observed"] = read_target(path)
                result = "applied" if detail["observed"] == plan["after"] else "unknown"
            except Conflict as exc:
                result = "blocked"
                detail["reason"] = str(exc)
            except OSError as exc:
                result = "unknown"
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
