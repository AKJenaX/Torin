"""Offline regression tests against the frozen P4 corpus."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"lab/p4"))
import replay
import audit
import common
from controls import counterfactuals, held_out
from common import CONFIG


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def incident(identity, at, service="ad"):
    event = dict(id=identity, status="firing", received_at=iso(at),
                 payload=dict(labels=dict(alertname="AdHighErrorRate")))
    return dict(id=identity, service=service, environment="p0", events=[event])


class Metrics(unittest.TestCase):
    def test_unknown_fixture_prevents_writes(self):
        with patch.object(common, "cmd", return_value="unrelated"), self.assertRaises(RuntimeError):
            common.preflight()

    def test_first_only_and_timeout(self):
        data = dict(case="restore", start=1000, end=1120, finish=1200,
                    incidents=[incident(1, 999), incident(2, 1091), incident(3, 1010, "other")])
        self.assertEqual(audit.match(data), (None, 1))
        data["incidents"].append(incident(4, 1090))
        event, extras = audit.match(data)
        self.assertEqual((event["id"], extras), (4, 1))
        data["incidents"][-1]["events"].append(event)
        self.assertEqual(audit.match(data)[1], 1)
        data["case"] = "confounder"
        self.assertEqual(audit.match(data), (None, 2))

    def test_miss_and_harness_failure(self):
        row = dict(valid=True, case="restore", positive=True, state="no_action",
                   attempted=False, tp=0, fp=0, fn=1, tn=0, health=0, webhooks=0, other_v1=0)
        totals = replay.totals([row, {"valid": False}])
        self.assertEqual(totals["harness_failures"], 1)
        self.assertEqual(totals["recovery"]["unresolved"], 1)
        self.assertEqual(totals["detection"]["recall"], 0)
        self.assertIsNone(totals["detection"]["precision"])
        self.assertIsNone(totals["recovery"]["per_attempt"])
        self.assertIsNone(totals["timings"]["recovery_s"]["p95"])

    def test_nearest_rank(self):
        self.assertEqual(replay.stats(range(1, 21)), {"n": 20, "mean": 10.5, "p50": 10, "p95": 19})
        with self.assertRaises(ValueError):
            replay.stats([float("nan")])

    def test_controls(self):
        self.assertEqual(counterfactuals(), CONFIG["offline_controls"])
        self.assertTrue(all(r["valid"] and r["correct"] for r in held_out()))


class Corpus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.paths = sorted((replay.PUBLISHED/"raw").glob("*.json"))
        cls.results = replay.replay(cls.paths, complete=True)
        cls.data = {p.stem: json.loads(p.read_bytes()) for p in cls.paths}

    def example(self, case="restore"):
        name = next(r["run"] for r in self.results["rows"] if r["valid"] and r["case"] == case)
        return deepcopy(self.data[name])

    def test_saved_exports_and_no_clobber(self):
        replay.export(self.results, replay.PUBLISHED, check=True)
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "example"
            replay.export(self.results, out)
            replay.export(self.results, out, check=True)
            with self.assertRaises(FileExistsError):
                replay.export(self.results, out)

    def test_provenance(self):
        for key in ("manifest", "demo", "images"):
            data = self.example()["provenance"]
            if key == "images":
                data[key]["/ad"]["image"] = "floating"
            else:
                data[key] = "drift"
            with self.subTest(key=key), self.assertRaises(ValueError):
                replay.provenance(data)

    def test_release_inventory(self):
        images = json.loads((replay.HERE/"inventory.json").read_bytes())["images"]
        self.assertEqual(len(images), 11)
        live = self.example()["provenance"]["images"]
        refs = {v["image"]: v["id"] for v in live.values()}
        for name, image in images.items():
            self.assertGreater(image["sbom"]["count"], 0)
            if name != "observer":
                self.assertEqual(refs[image["ref"]], image["id"])
        for name in ("app", "observer"):
            runtime = images[name]["runtime"]
            self.assertEqual(runtime["pip_check"], "passed")
            packages = {k.lower(): v[0] for k, v in runtime["packages"].items()}
            for pin in (replay.ROOT/"app/requirements.txt").read_text().splitlines():
                library, version = pin.split("==")
                self.assertEqual(packages[library.split("[")[0]], version)
        self.assertEqual(images["observer"]["runtime"]["packages"]["grpcio"][0], "1.86.1")

    def test_profile_requires_matched_load(self):
        data = deepcopy(next(v for v in self.data.values() if "fixture" in v))
        data["enabled"]["rows"][0]["load"]["ms"].pop()
        with self.assertRaises(ValueError):
            replay.profile(data)

    def test_negative_control_requires_observed_confounder(self):
        data = self.example("confounder")
        data["cpu_workers_started"] = False
        with self.assertRaises(ValueError):
            audit.score(data)

    def test_corpus_requires_coverage(self):
        with self.assertRaises(ValueError):
            replay.replay([], complete=True)
        with self.assertRaises(ValueError):
            replay.replay(self.paths[:1]*2)

    def test_aborted_attempt_is_preserved(self):
        note = json.loads((replay.PUBLISHED/"notes/supplement-restore-17.json").read_bytes())
        run = self.data[note["run"]]
        self.assertFalse(run["valid"])
        self.assertTrue(run["cleanup"])
        self.assertEqual(note["incident"]["actions"], [])
        windows = note["observations"]
        self.assertTrue(all(w["session_id"] == run["session"] for w in windows))
        self.assertEqual(audit.classify(windows[-1]["sample"]), "fault")
        self.assertEqual(audit.classify(windows[-1]["sample"], windows[0]["sample"]), "inconclusive")

    def test_citation_and_evidence_tampering(self):
        for target in ("finding", "source", "digest"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                data = self.example()
                run = data["incidents"][0]["investigations"][0]
                if target == "finding":
                    run["report"]["ranking"][0]["support"][0]["evidence"] = "123/Prometheus"
                elif target == "source":
                    run["inputs"]["sources"]["Jaeger"]["snapshot"] = []
                else:
                    data["action"]["plan"]["evidence_sha256"] = "0"*64
                    data["incidents"][0]["actions"][0] = data["action"]
                audit.score(data)

    def test_requires_matching_approval(self):
        for target in ("decision", "claim", "receipt"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                data = self.example()
                data["action"]["events"][target]["detail"]["revision"] = "0"*64
                data["incidents"][0]["actions"][0] = data["action"]
                audit.score(data)

    def test_rederive_independent_verdict(self):
        data = self.example()
        selected = data["action"]["events"]["verification"]["detail"]["windows"]
        w = next(w for w in data["observations"] if w["id"] == selected[1])
        for key, value in (("age", 100), ("rate", 0), ("errors", 1)):
            copy = deepcopy(data)
            copy["observations"][data["observations"].index(w)]["sample"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit.score(copy)

    def test_receipt_is_insufficient(self):
        data = self.example("dropout")
        row = audit.score(data)
        self.assertEqual(row["state"], "inconclusive")
        self.assertNotIn("recovery_s", row)
        data["action"]["state"] = "verified"
        data["action"]["events"]["verification"]["outcome"] = "verified"
        data["incidents"][0]["actions"][0] = data["action"]
        with self.assertRaises(ValueError):
            audit.score(data)


if __name__ == "__main__":
    unittest.main()
