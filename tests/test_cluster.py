"""Synthetic contract examples and offline replay of the disposable expiry trial."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"lab/cluster"))
from oracle import assess, pod_state, routing_state
from readiness import blockers
from expiry import replay


class TimedControl(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((Path(__file__).resolve().parents[1] / "lab/cluster/pod-expiry.json").read_bytes())

    def test_no_action_credit(self):
        self.assertEqual(replay(self.data), dict(mitigation="healthy", clean=True,
                                               attribution="timed expiry", approved_actions=0))

    def test_replacement(self):
        self.data["windows"][-1]["pod_uid"] = "other"
        with self.assertRaises(ValueError):
            replay(self.data)

    def test_missing_probe(self):
        self.data["windows"][-1]["calls"].pop()
        with self.assertRaises(ValueError):
            replay(self.data)

    def test_early_expiry(self):
        self.data["history"]["events"][1]["timestamp"] = self.data["windows"][2]["end"]
        with self.assertRaises(ValueError):
            replay(self.data)

    def test_incomplete_disposal(self):
        self.data["cleanup"]["profile_deleted"] = False
        self.assertFalse(replay(self.data)["clean"])


class ClusterContracts(unittest.TestCase):
    def test_reachable_local_caller_cannot_mask_uncovered_worker(self):
        workers = {"a", "b"}
        self.assertEqual(routing_state("Local", workers, {"a"}, "a", True), "failed")
        self.assertEqual(routing_state("Local", workers, {"a"}, "b", False), "fault")
        self.assertEqual(routing_state("Local", workers, workers, "b", True), "healthy")

    def test_restored_policy_needs_live_probe(self):
        for probe, expected in [(None, "inconclusive"), (False, "failed"), (True, "healthy")]:
            self.assertEqual(routing_state("Cluster", {"a", "b"}, {"a"}, "b", probe), expected)

    def test_pod_fault_and_recovery(self):
        self.assertEqual(pod_state(True, False, False), "fault")
        self.assertEqual(pod_state(False, True, None), "inconclusive")
        self.assertEqual(pod_state(False, True, False), "failed")
        self.assertEqual(pod_state(False, True, True), "healthy")

    def test_cleanup_is_independent(self):
        for spec, leftovers, clean in [("original", [], True), ("changed", [], False),
                                       ("original", ["PodChaos"], False), ("original", None, False)]:
            result = assess("healthy", "fault", ["healthy", "healthy"], original_spec="original",
                            restored_spec=spec, remaining_resources=leftovers)
            self.assertEqual(result, dict(mitigation="healthy", clean=clean))

    def test_noop_dropout_and_unobserved_fault(self):
        for held, after, expected in [("fault", ["healthy", "fault"], "failed"),
                                      ("fault", ["healthy"], "inconclusive"),
                                      ("fault", ["healthy", "inconclusive"], "inconclusive"),
                                      ("healthy", ["healthy", "healthy"], "inconclusive")]:
            result = assess("healthy", held, after, original_spec="a", restored_spec="a",
                            remaining_resources=[])
            self.assertEqual(result["mitigation"], expected)

    def test_capacity_and_versions(self):
        host = dict(engine="linux", cpus=8, memory_bytes=16_000_000_000,
                    workspace_free_bytes=100_000_000_000, python=[3, 12],
                    tools=dict(kind="0.30.0", helm="4.0.0", uv="0.11.8", kubectl="1.36.1"))
        self.assertEqual(blockers(host), [])
        host.update(memory_bytes=7_975_669_760, workspace_free_bytes=37_643_411_456,
                    tools=dict(uv="0.9.28", kubectl="1.36.1"))
        self.assertEqual(len(blockers(host)), 5)


if __name__ == "__main__":
    unittest.main()
