"""Offline consistency checks for the recorded PodChaos actions."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import podpolicy
from verification import verdict


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class RecordedTrials(unittest.TestCase):
    def check_run(self, filename, expected):
        data = json.loads((ROOT / "lab/cluster" / filename).read_text())
        action, = data["incident"]["actions"]
        plan, events = action["plan"], action["events"]
        self.assertEqual(plan["action"], podpolicy.ACTION)
        self.assertEqual(plan["target"], podpolicy.TARGET)
        self.assertEqual(plan["verify"], podpolicy.VERIFY)
        self.assertEqual(action["revision"], digest(plan))
        self.assertEqual(plan["before"], digest(plan["resource"]))
        self.assertEqual(plan["report_sha256"], digest(data["investigation"]["report"]))
        self.assertEqual(plan["evidence_sha256"], digest(data["investigation"]["inputs"]))
        self.assertEqual(events["decision"]["outcome"], "approved")
        for stage in ("decision", "claim", "receipt"):
            self.assertEqual(events[stage]["detail"]["revision"], action["revision"])
        self.assertEqual(events["receipt"]["outcome"], "applied")
        experiment = plan["resource"]["experiment"]
        for key in ("uid", "rv"):
            self.assertEqual(events["receipt"]["detail"][key], experiment[key])
        native = {e["reason"]: datetime.fromisoformat(e["lastTimestamp"]) for e in data["native"]
                  if e["experiment"] == experiment["uid"]}
        receipt = datetime.fromisoformat(events["receipt"]["recorded_at"])
        self.assertLess(native["Applied"], receipt)
        self.assertLess(native["Recovered"], datetime.fromisoformat(experiment["expires"]))
        rows = data["observations"]
        for row in rows:
            self.assertEqual(row["session_id"], plan["session"])
            for key in ("started_at", "ended_at"):
                row[key] = datetime.fromisoformat(row[key])
        by_id = {r["id"]: r for r in rows}
        baseline = by_id[plan["baseline"]]
        self.assertEqual(podpolicy.classify(baseline["sample"]), "healthy")
        fault = by_id[plan["fault"]]["sample"]
        self.assertEqual(fault["final"], plan["resource"])
        self.assertEqual(podpolicy.classify(fault, baseline["sample"]), "fault")
        boundary = receipt + timedelta(seconds=plan["verify"]["settle_seconds"])
        after = [r for r in rows if r["started_at"] >= boundary][:2]
        verification = events["verification"]
        self.assertEqual([r["id"] for r in after], verification["detail"]["windows"])
        self.assertEqual(verdict(after, baseline, boundary, podpolicy.classify)[0], expected)
        self.assertEqual(verification["outcome"], expected)
        self.assertEqual(verification["actor"], "observer")
        self.assertEqual(action["state"], expected)

    def test_late_controller(self):
        self.check_run("pod-delayed.json", "inconclusive")

    def test_recovery(self):
        self.check_run("pod-recovery.json", "verified")


if __name__ == "__main__":
    unittest.main()
