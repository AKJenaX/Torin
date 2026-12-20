"""Deterministic P0 Ad assessment. Only normalized observations enter scoring."""
import math
import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from topology import OPERATION, MAX_EDGES

VERSION = "ad-v1"
SOURCES = ("Prometheus", "OpenSearch", "Jaeger")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Finding(Strict):
    evidence: str
    observation: str
    points: int


class Hypothesis(Strict):
    service: str
    mechanism: Literal["GetAds unavailable", "Slow GetAds", "Downstream failure or delay"]
    score: int
    support: list[Finding]
    opposition: list[Finding]


class Report(Strict):
    outcome: Literal["ranked", "insufficient_evidence"]
    ranking: list[Hypothesis] = Field(max_length=14)
    gaps: list[str]
    checks: list[str]


def signal(rows, at):
    points = {}
    for row in rows:
        for ts, value in row["samples"]:
            value = float(value)
            if at - 15 <= ts <= at + 2 and math.isfinite(value) and value >= 0:
                points.setdefault(ts, {})[row["name"]] = value
    # Never combine observations from different evaluation ticks.
    for ts in sorted(points, reverse=True):
        sample = points[ts]
        rate = sample.get("torin:ad_calls:rate30s", 0)
        ratio = sample.get("torin:ad_error_ratio:30s")
        p95 = sample.get("torin:ad_p95_ms:30s")
        if rate >= 3 and ratio is not None and ratio <= 1 and p95 is not None:
            return ts, rate, ratio, p95
    return None


def join(logs, spans, at):
    for span in spans:
        if span["operation"] != OPERATION or not re.fullmatch("[0-9a-f]{32}", span["trace"]):
            continue
        start = int(span["start_ns"]) / 1e9
        if not at - 40 <= start <= at + 5 or not re.fullmatch("[0-9a-f]{16}", span["span"]):
            continue
        for log in logs:
            if (log["trace"], log["span"]) != (span["trace"], span["span"]):
                continue
            stamp = datetime.fromisoformat(log["time"])
            if (stamp.tzinfo and at - 40 <= stamp.timestamp() <= at + 5
                    and abs(stamp.timestamp() - start) <= 5):
                return log["message"], span
    return None


def assess(context):
    sources = context["sources"]
    gaps = [name + " " + sources.get(name, {}).get("state", "missing")
            for name in SOURCES if sources.get(name, {}).get("state") != "complete"]
    if (context["environment"], context["service"]) != ("p0", "ad"):
        gaps.append("Unsupported service scope")
    checks = ["Inspect additional requests and verify runtime flag values independently."]
    def abstain(reason):
        return Report(outcome="insufficient_evidence", ranking=[], gaps=gaps + [reason], checks=checks)

    if gaps:
        return abstain("All three signals are required.")
    try:
        at = context["start"]
        sample = signal(sources["Prometheus"]["snapshot"], at)
        pair = join(sources["OpenSearch"]["snapshot"], sources["Jaeger"]["snapshot"], at)
        if not sample or not pair:
            return abstain("No aligned metric sample under load or matching log and span.")
        ts, rate, ratio, p95 = sample
        message, span = pair
        topology = span.get("topology")
        if not topology:
            gaps.append("Legacy span lacks dependency data.")
        elif topology["truncated"]:
            gaps.append("Dependency traversal reached its limit.")
        elif not topology["edges"]:
            gaps.append("No downstream service observed in this trace.")
        edges = topology["edges"][:MAX_EDGES] if topology else []
        code = str(span["grpc_status"])
        failed = message == "GetAds Failed" and code == "14"
        served = message == "Served ads" and code == "0"
        if not (failed or served) or span.get("error", failed) != failed:
            return abstain("Log category and gRPC outcome are inconsistent or unsupported.")
        high_error, slow = ratio > .04, p95 > 500
        candidates = []

        def candidate(service, mechanism):
            h = Hypothesis(service=service, mechanism=mechanism, score=0, support=[], opposition=[])
            candidates.append(h)
            def vote(source, observation, weight):
                item = Finding(evidence=f"{context['event_id']}/{source}",
                               observation=observation, points=weight)
                (h.support if weight > 0 else h.opposition).append(item)
                h.score += weight
            return vote

        metric = f"{ts} at {rate:.2f}/s, errors {ratio:.2%}, p95 {p95:.2f} ms"
        for name, match, category in (("GetAds unavailable", high_error, failed),
                                      ("Slow GetAds", slow, served)):
            vote = candidate("ad", name)
            vote("Prometheus", metric, 3 if match else -3)
            vote("OpenSearch", message, 1 if category else -1)
            if name == "GetAds unavailable":
                vote("Jaeger", "GetAds gRPC " + code, 3 if failed else -3)
            elif "duration_ms" in span:
                ms = span["duration_ms"]
                vote("Jaeger", f"GetAds {ms:.2f} ms", 3 if ms > 500 else -3)
            else:
                gaps.append("No sampled GetAds duration.")

        dependencies = {}
        for edge in edges:
            # Require the child to finish within the sampled request.
            offset = (int(edge["start_ns"]) - int(span["start_ns"])) / 1e6
            if not 0 <= offset <= offset + edge["duration_ms"] <= span["duration_ms"] + .001:
                gaps.append("Excluded a child outside GetAds timing.")
                continue
            matches = (failed and high_error and edge["error"]) or (
                served and slow and edge["duration_ms"] > 500)
            # Multiple calls to one service in a single trace are correlated.
            # Keep its strongest matching observation and one counterexample.
            by_match = dependencies.setdefault(edge["target"], {})
            if matches not in by_match or edge["hop"] < by_match[matches]["hop"]:
                by_match[matches] = edge
        for target, observations in dependencies.items():
            dep = candidate(target, "Downstream failure or delay")
            dep("Prometheus", metric, 1 if high_error or slow else -1)
            for matches, edge in observations.items():
                desc = (f"{edge['source']} to {target} span {edge['span']}, "
                        f"{edge['duration_ms']:.2f} ms, error={edge['error']}")
                dep("Jaeger", desc, (8 - edge["hop"]) if matches else -4)
                if matches:
                    for h in candidates[:2]:
                        h.opposition.append(Finding(evidence=f"{context['event_id']}/Jaeger",
                                                    observation=desc, points=-2))
                        h.score -= 2
        if dependencies:
            checks.append("Compare child spans across other traces before attributing causality.")
        candidates.sort(key=lambda h: (-h.score, h.service, h.mechanism))
        decisive = candidates[0].score >= 6 and candidates[0].score > candidates[1].score
        if not decisive:
            gaps.append("Weak or tied evidence.")
        return Report(outcome="ranked" if decisive else "insufficient_evidence",
                      ranking=candidates, gaps=gaps, checks=checks)
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError, OSError):
        return abstain("Malformed or unsupported telemetry.")


def validate(context, proposal):
    report = Report.model_validate(proposal)
    # Recompute all votes, IDs, order and abstention from trusted run inputs.
    if report != assess(context):
        raise ValueError("Unsupported claim or evidence reference")
    return report
