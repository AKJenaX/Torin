"""Replay the offline Lite evidence. The pinned source comparison runs when available."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

LAB = Path(__file__).resolve().parents[1] / "lab"
sys.path.insert(0, str(LAB / "cluster"))
import lite

ROOT = LAB / ".runtime" / ("sregym-" + lite.PIN)
RECORD = json.loads((LAB / "cluster/lite-screen.json").read_text(encoding="utf8"))
CASES = RECORD["cases"]


class LiteTests(unittest.TestCase):
    def test_screen_has_no_live_credit(self):
        self.assertEqual(RECORD["blockers"], lite.blockers(RECORD["host"]))
        self.assertEqual(RECORD["mode"], "offline_simulation")
        self.assertEqual(RECORD["live_attempts"], 0)
        self.assertEqual(RECORD["verified_recoveries"], 0)
        self.assertEqual(RECORD["pin"], lite.PIN)
        self.assertEqual(RECORD["oracle_sha256"], lite.SHA)
        self.assertEqual(RECORD["scenario"], lite.SCENARIO)

    @unittest.skipUnless((ROOT / lite.SOURCE).is_file(), "Fetch pinned SREGym oracle to replay upstream")
    def test_source_replay(self):
        self.assertEqual(lite.evaluate(lite.load_oracle(ROOT)), CASES)

    def test_refuse_changed_module_before_loading(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / lite.SOURCE
            source.parent.mkdir(parents=True)
            source.write_text("raise AssertionError()")
            with self.assertRaises(ValueError):
                lite.load_oracle(Path(folder))

    def test_routing_and_probe_location(self):
        expected = {
            "baseline": (True, "healthy", True),
            "held": (False, "fault", False),
            "same_node_only": (False, "inconclusive", False),
            "restored": (True, "healthy", True),
            "full_local_coverage": (True, "healthy", True),
            "probe_failure": (False, "failed", True),
            "app_unhealthy": (False, "healthy", False),
            "missing_observation": (True, "inconclusive", True),
            "no_ready_endpoints": (True, "inconclusive", True),
        }
        self.assertEqual(CASES.keys(), expected.keys())
        for name, (success, route, probed) in expected.items():
            with self.subTest(case=name):
                case = CASES[name]
                self.assertEqual(case["upstream_branch"]["success"], success)
                self.assertEqual(case["upstream_branch"]["probe_nodes"], ["caller"] if probed else [])
                self.assertEqual(case["independent_route"], route)
                self.assertEqual(case["policy_restored"], case["policy"] == "Cluster")
        self.assertFalse(CASES["full_local_coverage"]["policy_restored"])


if __name__ == "__main__":
    unittest.main()
