"""Offline checks for the paired benchmark. No inference library required."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import compare
from comparison_cases import cases, sample


class ComparisonTests(unittest.TestCase):
    def test_model_view_preserves_normalized_inputs(self):
        # Invert the compact notation using only the constants in the prompt.
        base = 1767225600
        for name, _, ctx in cases():
            view = compare.compact(ctx)
            sources = {}
            if view["metrics"]:
                names = ("calls:rate30s", "error_ratio:30s", "p95_ms:30s")
                sources["Prometheus"] = [dict(name="torin:ad_" + k, samples=[[base, v]])
                                         for k, v in zip(names, view["metrics"], strict=True)]
            if view["log"]:
                message, trace, span, t = view["log"]
                sources["OpenSearch"] = [dict(message=message, trace=trace*32, span=span*16,
                                              time=t or "2026-01-01T00:00:00Z")]
            if view["trace"]:
                trace, span, start, rpc, code, duration, error, children = view["trace"]
                root = dict(trace=trace*32, span=span*16, grpc_status=rpc, status=dict(code=code),
                            operation="oteldemo.AdService/GetAds",
                            start_ns=str(base*10**9 + round(start*10**9)))
                if children is not None:
                    edges = [dict(source="ad", target=t, parent=span*16, span=s*16, hop=1,
                                  start_ns=str(base*10**9), duration_ms=d, error=e)
                             for t, s, d, e in children]
                    root.update(topology=dict(edges=edges, truncated=False), error=error,
                                duration_ms=duration)
                sources["Jaeger"] = [root]
            restored = dict(event_id=1, environment="p0", service="ad", start=base+view["alert"],
                            sources={s: dict(state="complete", snapshot=v) for s, v in sources.items()})
            self.assertEqual(restored, ctx, name)

    def test_replay_detects_input_and_decision_changes(self):
        path = Path(__file__).resolve().parents[1] / "lab" / "p2-comparison.json"
        for field in ("inputs", "model"):
            result = json.loads(path.read_text(encoding="utf-8"))
            row = result["rows"][0]
            if field == "inputs":
                row["inputs"]["start"] += 1
            else:
                row["model"]["valid"] = not row["model"]["valid"]
            with self.assertRaises(ValueError):
                compare.replay(result)

    def test_same_contract(self):
        for name, expected, ctx in cases():
            with self.subTest(name=name):
                decision = compare.baseline(ctx)
                self.assertEqual(compare.evaluate(ctx, expected, decision)["answer"], expected)
                compare.check(ctx, decision.model_dump())
                with self.assertRaises(ValueError):
                    compare.check(ctx, dict(decision.model_dump(), tool_calls=["shell"]))
                with self.assertRaises(ValueError):
                    compare.check(ctx, dict(decision.model_dump(), order=["invented"]))

    def test_no_baseline_access_during_prediction(self):
        ctx = sample(True)
        with patch("ranking.assess", side_effect=AssertionError("leaked baseline")):
            choice = compare.decode(ctx, dict(A=.1, B=.05, C=.6, X=.01))
            self.assertEqual(choice.order[0], "catalog/Downstream failure or delay")
            self.assertFalse(choice.abstain)
            self.assertTrue(compare.decode(ctx, dict(A=.1, B=0, C=.3, X=.4)).abstain)

    def test_invalid_output(self):
        ctx = sample()
        for probabilities in [dict(A=1, B=0), dict(A=1, B=0, X=float("nan")),
                              dict(A=.2, B=.1, X=.2, Y=.3), dict(A=.8, B=.7, X=0)]:
            with self.assertRaises(ValueError):
                compare.decode(ctx, probabilities)

    def test_rejected_decision_is_not_repaired(self):
        ctx = sample()
        wrong = compare.decode(ctx, dict(A=.05, B=.8, X=.01))
        result = compare.evaluate(ctx, "ad/GetAds unavailable", wrong)
        self.assertFalse(result["valid"])
        self.assertFalse(result["correct"])
        self.assertEqual(result["answer"], "ad/Slow GetAds")

    def test_correct_leader_with_wrong_order_fails_exact_validation(self):
        ctx = sample(True)
        expected = compare.baseline(ctx)
        expected.order[1:] = reversed(expected.order[1:])
        result = compare.evaluate(ctx, "catalog/Downstream failure or delay", expected)
        self.assertTrue(result["correct"])
        self.assertFalse(result["valid"])


if __name__ == "__main__":
    unittest.main()
