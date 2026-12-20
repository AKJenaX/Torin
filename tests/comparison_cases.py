"""Frozen P2 labels describe observed failure mechanisms, never inferred flag values."""
from p2 import AT, ROOT, collect, context, fixture, resource

ERROR = "ad/GetAds unavailable"
SLOW = "ad/Slow GetAds"
DEPENDENCY = "catalog/Downstream failure or delay"
ABSTAIN = "insufficient_evidence"


def sample(dependency=False, latency=False):
    return context(collect(fixture(dependency, latency)))


def cases():
    # These are expected answers fixed by fixture construction, independent of assess().
    yield "ad-error", ERROR, sample()
    yield "dependency-error", DEPENDENCY, sample(True)
    yield "ad-slow", SLOW, sample(False, True)
    yield "dependency-slow", DEPENDENCY, sample(True, True)

    for source in ("OpenSearch", "Jaeger", "Prometheus"):
        ctx = sample()
        del ctx["sources"][source]
        yield "missing-" + source, ABSTAIN, ctx
    for name, key, value in (("wrong-span", "span", "b"*16),
                             ("stale-log", "time", "2000-01-01T00:00:00Z")):
        ctx = sample()
        ctx["sources"]["OpenSearch"]["snapshot"][0][key] = value
        yield name, ABSTAIN, ctx
    ctx = sample()
    ctx["sources"]["Prometheus"]["snapshot"][0]["samples"][0][1] = "NaN"
    yield "invalid-rate", ABSTAIN, ctx
    for name, service, error in (("tied-peers", "peer", True),
                                 ("repeat-child", "catalog", True),
                                 ("mixed-child", "catalog", False)):
        data = fixture(True)
        data["jaeger"]["result"]["resourceSpans"].append(resource(service, "7"*16, ROOT, 5, error))
        yield name, DEPENDENCY if name == "repeat-child" else ABSTAIN, context(collect(data))

    # Additional controls. A healthy request and sparse traffic cannot justify a diagnosis.
    ctx = sample(False, True)
    ctx["sources"]["Prometheus"]["snapshot"][2]["samples"][0][1] = "40"
    ctx["sources"]["Jaeger"]["snapshot"][0]["duration_ms"] = 40
    yield "healthy", ABSTAIN, ctx
    ctx = sample()
    ctx["sources"]["Prometheus"]["snapshot"][0]["samples"][0][1] = "1"
    yield "low-volume", ABSTAIN, ctx

    # Incident 1, run 1. Shift UTC time and replace identifiers. Retain only the
    # aligned metric tick, matched log and legacy span. No inferred topology.
    ctx = sample()
    ctx["start"] = AT + .222
    sources = ctx["sources"]
    values = ["6.111019101910191", "0.09671367280220895", "3.6511300592424827"]
    for row, value in zip(sources["Prometheus"]["snapshot"], values, strict=True):
        row["samples"] = [[AT, value]]
    sources["OpenSearch"]["snapshot"][0]["time"] = "2026-01-01T00:00:00.562287749Z"
    span = sources["Jaeger"]["snapshot"][0]
    for key in ("duration_ms", "error", "topology"):
        del span[key]
    span["start_ns"] = str(AT * 10**9 + 561791266)
    yield "p1-observed", ERROR, ctx
