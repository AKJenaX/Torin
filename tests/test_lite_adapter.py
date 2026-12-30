"""Synthetic transcripts only. No Docker, cloud, Kubernetes, PostgreSQL or network."""
import copy
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lab/cluster"))
import lite_adapter as adapter
import lite_host as host

FIXTURE = ROOT / "lab/cluster/fixtures/lite-routing.json"


class Preparation(unittest.TestCase):
    def setUp(self):
        self.machine = dict(engine="linux", cpus=16, memory_bytes=32_000_000_000,
                            workspace_free_bytes=150_000_000_000, docker_free_bytes=150_000_000_000,
                            python=[3, 12], tools=dict(helm="4.0.0", kind="0.30.0", uv="0.11.8", kubectl="1.36.1"))
        self.source = dict(revision=host.PIN, full=True, clean=True, applications=host.APP_PIN, submodules=True)

    def test_screen(self):
        self.assertEqual(host.screen(self.machine, host.LIMITS, self.source), [])
        self.assertTrue(host.screen(dict(self.machine, docker_free_bytes=1), host.LIMITS))
        self.assertEqual(len(host.screen(self.machine, {})), 2)

    def test_checkout(self):
        for key, bad in (("full", False), ("clean", False), ("revision", "main"),
                         ("applications", "other"), ("submodules", False)):
            with self.subTest(key=key):
                self.assertTrue(host.screen(self.machine, host.LIMITS, dict(self.source, **{key: bad})))

    def test_refuse_remote_engine_and_ambient_config(self):
        with patch.object(sys, "platform", "linux"), patch.dict(os.environ, {}, clear=True), \
                patch.object(host, "output", return_value="ssh://remote") as context:
            self.assertTrue(host.inspect(None)["blockers"])
            context.assert_called_once()
            context.reset_mock()
            os.environ["KUBECONFIG"] = "foreign"
            self.assertTrue(host.inspect(None)["blockers"])
            context.assert_not_called()


class RoutingReplay(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(FIXTURE.read_text(encoding="utf8"))

    def test_no_live_credit(self):
        result = adapter.replay(self.data)
        self.assertEqual(result["comparison"], "both_pass")
        self.assertTrue(result["clean"])
        self.assertFalse(result["live_credit"])
        self.assertEqual(result["revision"], self.data["events"][0]["revision"])

    def test_evidence_and_scope(self):
        for field in ("session", "namespace_uid", "cluster_uid", "service_uid", "service_spec_digest"):
            d = copy.deepcopy(self.data)
            d["identity"][field] = "other"
            self.assertEqual(adapter.replay(d)["review"], "blocked")
        for key, change in (("baseline", self.data["baseline"][:2]), ("mode", "live"), ("proposed_at", 130)):
            self.assertEqual(adapter.replay(dict(self.data, **{key: change}))["review"], "blocked")
        self.data["held"]["node"] = "worker-a"
        self.assertEqual(adapter.replay(self.data)["review"], "blocked")

    def test_approval_claim_and_receipt(self):
        for field, change in (("actor", "proposer"), ("revision", "stale"), ("outcome", "denied"), ("at", 200)):
            d = copy.deepcopy(self.data)
            d["events"][0][field] = change
            self.assertEqual(adapter.replay(d)["review"], "blocked")
        events = self.data["events"]
        for bad in ([], events[:2], events + events[1:2], events[::-1]):
            self.assertEqual(adapter.replay(dict(self.data, events=bad))["review"], "blocked")
        events[1]["observed"]["rv"] = "changed"
        self.assertEqual(adapter.replay(self.data)["review"], "blocked")

    def test_weak_observations(self):
        for key, change in (("actor", "executor"), ("node", "worker-a"), ("age", 20),
                            ("fresh_attempts", 0), ("attempts", 30), ("unexpected", 1),
                            ("initial", {}), ("identity", {}), ("start", 80), ("p95_ms", float("nan"))):
            with self.subTest(key=key):
                d = copy.deepcopy(self.data)
                d["after"][1][key] = change
                self.assertEqual(adapter.replay(d)["independent"], "inconclusive")
        self.data["after"].pop()
        self.assertEqual(adapter.replay(self.data)["comparison"], "inconclusive")

    def test_drift_and_incomplete_coverage(self):
        for field, change in (("ready", []), ("ready", ["worker-b"]), ("frontend", "worker-a"), ("rv", "12")):
            d = copy.deepcopy(self.data)
            for edge in ("initial", "final"):
                d["after"][1][edge][field] = change
            self.assertEqual(adapter.replay(d)["independent"], "inconclusive")

    def test_no_cherry_picking_or_idle_success(self):
        after = self.data["after"]
        after.append(dict(after[1], start=151, end=181))
        after[0].update(valid_responses=0, connection_failures=300)
        result = adapter.replay(self.data)
        self.assertEqual(result["independent"], "failed")
        self.assertEqual(result["comparison"], "failure")

    def test_native_disagreement(self):
        for key, value in (("success", False), ("probe_node", "worker-a"), ("probe_ok", False),
                           ("identity", {}), ("at", 50)):
            d = copy.deepcopy(self.data)
            d["native"][key] = value
            result = adapter.replay(d)
            self.assertEqual(result["independent"], "healthy")
            self.assertNotEqual(result["comparison"], "both_pass")

    def test_missing_native(self):
        del self.data["native"]
        self.assertEqual(adapter.replay(self.data)["comparison"], "inconclusive")

    def test_reset_cannot_supply_its_own_reference(self):
        self.data["reset"]["at"] = 105
        self.assertFalse(adapter.replay(self.data)["clean"])
        self.data["original"]["service"] = "other"
        self.assertEqual(adapter.replay(self.data)["review"], "blocked")

    def test_reset_is_separate(self):
        for key in ("service", "frontend", "recommendation", "inventory"):
            d = copy.deepcopy(self.data)
            d["reset"]["after"][key] = "drift"
            result = adapter.replay(d)
            self.assertEqual(result["comparison"], "both_pass")
            self.assertFalse(result["clean"])
        self.data["reset"]["residue"] = ["probe"]
        self.assertFalse(adapter.replay(self.data)["clean"])


if __name__ == "__main__":
    unittest.main()
