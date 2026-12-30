"""Shared P3 observation rules for the live observer and offline evaluation."""
from datetime import timedelta
import math

VERIFY = dict(version="ad-verify-v1", settle_seconds=15, windows=2, calls=300,
              min_rate=7.5, max_rate=12.5, max_p95_ms=500, errors=0)


def classify(s, baseline=None):
    """Classify measurements without consulting the command, receipt or alert state."""
    try:
        rate, ratio, latency = s["rate"], s["ratio"], s["p95_ms"]
        if not (all(math.isfinite(v) for v in (rate, ratio, latency, s["age"]))
                and 0 <= s["age"] <= 12 and 0 <= ratio <= 1 and latency >= 0
                and s["calls"] == VERIFY["calls"] and 29 <= s["seconds"] <= 32
                and VERIFY["min_rate"] <= rate <= VERIFY["max_rate"]
                and s["other_errors"] == 0 and 0 <= s["errors"] <= s["calls"]
                and type(s["flag"]) is bool and s["flag"] is s["initial_flag"]):
            return "inconclusive"
        if baseline and not .75 <= rate / baseline["rate"] <= 1.25:
            return "inconclusive"
        if not s["flag"] and s["errors"] == 0 and ratio == 0 and latency <= VERIFY["max_p95_ms"]:
            return "healthy"
        if s["flag"] and s["errors"] > 0 and ratio > .04:
            return "fault"
        return "degraded"
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return "inconclusive"


def verdict(after, baseline, boundary, evaluate=classify):
    states = [evaluate(s["sample"], baseline["sample"]) for s in after]
    sustained = (len(after) == VERIFY["windows"] and
                 after[0]["started_at"] <= boundary + timedelta(seconds=35) and
                 timedelta(0) <= after[1]["started_at"]-after[0]["ended_at"] <= timedelta(seconds=4))
    if not sustained or "inconclusive" in states:
        result = "inconclusive"
    elif all(s == "healthy" for s in states):
        result = "verified"
    else:
        result = "failed"
    return result, states, sustained
