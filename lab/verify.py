"""Read backend evidence for completed, isolated P0 probe windows."""
import base64
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

lab = Path(__file__).parent
metric = 'traces_span_metrics_calls_total{service_name="ad",span_kind="SPAN_KIND_SERVER",span_name="oteldemo.AdService/GetAds"}'


def fetch(path, body=None):
    payload = json.dumps(body).encode() if body is not None else None
    req = Request("http://127.0.0.1:" + path, data=payload, headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=15) as response:
        return json.load(response)


def counters(at):
    query = urlencode({"query": metric, "time": at})
    series = fetch("19090/api/v1/query?" + query)["data"]["result"]
    totals = {}
    for row in series:
        code = row["metric"]["status_code"]
        totals[code] = totals.get(code, 0) + int(row["value"][1])
    return totals


def as_hex(value):
    return value if len(value) in (16, 32) else base64.b64decode(value).hex()


def verify(phase):
    run = json.loads((lab / f"{phase}.json").read_text())
    start, end = run["start"], run["end"]
    before = counters(start - 0.1)
    after = counters(end + 20)
    changes = {key: val - before.get(key, 0) for key, val in after.items()}
    print(phase, before, after, changes)
    requests = {r["trace"]: r["status"] for r in run["requests"]}
    errors = {key for key, value in requests.items() if value == "UNAVAILABLE"}
    hits = fetch("19200/otel-logs*/_search", {
        "size": 1500, "_source": ["traceId", "spanId", "body", "@timestamp", "severity"],
        "query": {"range": {"@timestamp": {"gte": int((start-2)*1000), "lte": int((end+2)*1000)}}}
    })["hits"]["hits"]
    logs = {r["traceId"]: r for hit in hits if (r := hit["_source"]).get("traceId") in requests
            and r["body"].startswith(("Served ", "GetAds Failed"))}
    failed = {key for key, r in logs.items() if "GetAds Failed" in r["body"]}
    print("Matched logs", len(logs), "warnings", len(failed))
    example = next(r for r in requests if r in errors or not errors)
    trace = fetch("16686/jaeger/ui/api/v3/traces/" + example)
    server = next(s for resource in trace["result"]["resourceSpans"]
                  for scope in resource["scopeSpans"] for s in scope["spans"]
                  if s["name"] == "oteldemo.AdService/GetAds")
    rpc = next(a["value"]["intValue"] for a in server["attributes"] if a["key"] == "rpc.grpc.status_code")
    log = logs[example]
    print(example, server["spanId"], rpc, log)
    assert len(requests) == 300 and 29 <= end - start <= 32
    assert set(requests.values()) <= {"OK", "UNAVAILABLE"}
    if phase in ("healthy", "fault", "reset"):
        assert bool(errors) == (phase == "fault")
    assert sum(changes.values()) == 300 and changes.get("STATUS_CODE_ERROR", 0) == len(errors)
    assert logs.keys() == requests.keys() and failed == errors
    assert as_hex(server["traceId"]) == example and as_hex(server["spanId"]) == log["spanId"]
    assert int(rpc) == (14 if errors else 0)
    assert start - 2 <= int(server["startTimeUnixNano"]) / 1e9 <= end + 2
    return {
        "phase": phase, "start_utc": datetime.fromtimestamp(start, timezone.utc).isoformat(),
        "duration_seconds": end-start, "calls": len(requests), "unavailable": len(errors),
        "counter_before": before, "counter_after": after, "delta": changes,
        "matched_logs": len(logs), "failed_logs": len(failed), "example_log": log,
        "example_span": {"traceId": example, "spanId": as_hex(server["spanId"]),
                         "operation": server["name"], "status": server["status"],
                         "grpc_code": rpc, "startTimeUnixNano": server["startTimeUnixNano"]},
    }


phases = ["healthy", "fault"]
for extra in ("reset-early", "reset-delayed"):
    if (lab / f"{extra}.json").exists():
        phases.append(extra)
results = [verify(phase) for phase in [*phases, "reset"]]
(lab / "evidence.json").write_text(json.dumps({"metric": metric, "windows": results}, indent=2))
