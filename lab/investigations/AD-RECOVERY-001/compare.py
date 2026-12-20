"""Join diagnostic hooks to the paired traffic and cross-check the P0 backends."""
import base64
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

root = Path(__file__).parent


def fetch(path, body=None):
    data = json.dumps(body).encode() if body else None
    request = Request("http://127.0.0.1:" + path, data, {"Content-Type": "application/json"})
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def counts(mode, at):
    query = ('traces_span_metrics_calls_total{service_name="ar001-' + mode +
             '",span_kind="SPAN_KIND_SERVER",span_name="oteldemo.AdService/GetAds"}')
    result = fetch("19090/api/v1/query?" + urlencode({"query": query, "time": at}))
    return {s["metric"]["status_code"]: int(s["value"][1]) for s in result["data"]["result"]}


def evaluations(mode):
    result = {}
    for line in (root / (mode + ".log")).read_text(encoding="utf-8-sig").splitlines():
        if " EVAL " in line:
            timestamp, _, trace, value, reason = line.split()
            assert trace not in result
            result[trace] = (value, reason)
    return result


def check(rows, mode, hooks, logs):
    calls = {r[mode]["trace"]: r[mode]["status"] for r in rows}
    assert len(calls) == 300 and set(calls.values()) <= {"OK", "UNAVAILABLE"}
    errors = [t for t in calls if calls[t] == "UNAVAILABLE"]
    observed = Counter(" ".join(hooks[t]) for t in calls)
    mismatch = sum(hooks[r[mode]["trace"]][0] != str(r["flagd"]["value"]).lower() for r in rows)
    assert all(hooks[t][0] == "true" for t in errors)
    assert all(t in logs and logs[t]["body"].startswith("GetAds Failed" if t in errors else "Served ")
               for t in calls)
    before = counts(mode, rows[0]["time"] - 0.1)
    after = counts(mode, rows[-1]["time"] + 13)
    delta = {key: val - before.get(key, 0) for key, val in after.items()}
    assert sum(delta.values()) == 300 and delta.get("STATUS_CODE_ERROR", 0) == len(errors)
    trace = (errors or list(calls))[0]
    data = fetch("16686/jaeger/ui/api/v3/traces/" + trace)
    span = next(s for resource in data["result"]["resourceSpans"] for scope in resource["scopeSpans"]
                for s in scope["spans"] if s["name"] == "oteldemo.AdService/GetAds")
    rpc = next(a["value"]["intValue"] for a in span["attributes"] if a["key"] == "rpc.grpc.status_code")
    span_id = span["spanId"]
    if len(span_id) != 16:
        span_id = base64.b64decode(span_id).hex()
    assert int(rpc) == (14 if errors else 0) and span_id == logs[trace]["spanId"]
    print(mode, observed, mismatch, len(errors), delta)
    return dict(hook=observed, mismatches=mismatch, errors=len(errors), prometheus=delta,
                matched_logs=len(calls), example=logs[trace], grpc_code=rpc)


modes = ("lru", "disabled")
hooks = {mode: evaluations(mode) for mode in modes}
results = {}
for path in sorted(root.glob("*/requests.jsonl")):
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if len(rows) != 300:
        raise ValueError(f"Wait for 300 complete pairs in {path}")
    start, end = rows[0]["time"], rows[-1]["time"]
    print(path.parent.name, end - start)
    hits = fetch("19200/otel-logs*/_search", {
        "size": 3000, "_source": ["traceId", "spanId", "body", "@timestamp"],
        "query": {"range": {"@timestamp": {"gte": int((start-2)*1000), "lte": int((end+2)*1000)}}}
    })["hits"]["hits"]
    logs = {r["traceId"]: r for hit in hits if (r := hit["_source"]).get("traceId")
            and str(r.get("body")).startswith(("Served ", "GetAds Failed"))}
    direct = Counter(r["flagd"]["variant"] for r in rows)
    assert len(direct) == 1 and all(r["flagd"]["reason"] == "STATIC" for r in rows)
    results[path.parent.name] = dict(direct=direct, seconds=end-start,
        arms={mode: check(rows, mode, hooks[mode], logs) for mode in modes})
(root / "comparison.json").write_text(json.dumps(results, indent=2))
