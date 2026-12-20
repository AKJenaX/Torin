import json
import re
import time

import httpx

from topology import server_spans

MAX_BYTES = 512 * 1024
METRICS = '{__name__=~"torin:ad_(calls:rate30s|error_ratio:30s|p95_ms:30s)"}'


def read(client, source, query, extract):
    try:
        deadline = time.monotonic() + 5
        with client.stream(**query, headers={"Accept-Encoding": "identity"},
                           timeout=4, follow_redirects=False) as response:
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity") != "identity":
                raise ValueError("Unexpected compression")
            body = bytearray()
            for chunk in response.iter_bytes():
                if len(body) + len(chunk) > MAX_BYTES or time.monotonic() > deadline:
                    raise ValueError("Evidence budget exceeded")
                body.extend(chunk)
        data = extract(json.loads(body))
        return source, "complete" if data else "empty", query, data
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        return source, "unavailable", query, {"error": type(exc).__name__}


def metrics(data):
    rows = data["data"]["result"]
    if len(rows) > 3 or any(len(row["values"]) > 25 for row in rows):
        raise ValueError("Unexpected metric cardinality")
    return [{"name": row["metric"]["__name__"], "samples": row["values"]}
            for row in rows if row["metric"]["__name__"] in {
                "torin:ad_calls:rate30s", "torin:ad_error_ratio:30s", "torin:ad_p95_ms:30s"}]


def log_entries(data):
    if data.get("timed_out") or data["_shards"]["failed"]:
        raise ValueError("Incomplete log search")
    entries = []
    for hit in data["hits"]["hits"][:10]:
        record = hit["_source"]
        # Only keep the message category and join keys from the lab.
        body = record["body"]
        if not body.startswith(("GetAds Failed", "Served ")):
            continue
        message = "GetAds Failed" if body.startswith("GetAds Failed") else "Served ads"
        trace, span = record.get("traceId"), record.get("spanId")
        entries.append({"message": message, "time": record["@timestamp"],
                        "trace": trace if re.fullmatch("[0-9a-f]{32}", trace or "") else None,
                        "span": span if re.fullmatch("[0-9a-f]{16}", span or "") else None})
    return entries


def collect(client, job):
    if (job["environment"], job["service"]) != ("p0", "ad"):
        return [("scope", "unsupported", {}, {"reason": "No configured telemetry adapter"})]
    start = int(job["starts_at"].timestamp()) - 40
    end = int(job["received_at"].timestamp())
    end = min(end, start + 120)
    # Keep the original log sample as the trace anchor across retries.
    saved = job["saved"]
    results = []

    def fetch(source, query, extract):
        if source in saved:
            return saved[source]
        result = read(client, source, query, extract)
        results.append(result)
        return result[3] if result[1] == "complete" else []

    fetch("Prometheus", {
        "method": "GET", "url": "http://prometheus:9090/api/v1/query_range",
        "params": {"query": METRICS, "start": start, "end": end, "step": 5}
    }, metrics)
    failed = job["alert_name"] == "AdHighErrorRate"
    prefix = "GetAds Failed" if failed else "Served "
    logs = fetch("OpenSearch", {
        "method": "POST", "url": "http://opensearch:9200/otel-logs*/_search",
        "json": {
            "size": 10, "sort": [{"@timestamp": "desc"}],
            "_source": ["@timestamp", "body", "traceId", "spanId"],
            "query": {"bool": {"filter": [
                {"term": {"resource.service.name.keyword": "ad"}},
                {"range": {"@timestamp": {"gte": start * 1000, "lte": end * 1000}}},
                {"prefix": {"body.keyword": prefix}}
            ]}}
        }
    }, log_entries)
    for log in logs:
        if re.fullmatch("[0-9a-f]{32}", str(log["trace"])) and log["span"]:
            fetch("Jaeger", {
                "method": "GET", "url": "http://jaeger:16686/jaeger/ui/api/v3/traces/" + log["trace"]
            }, lambda data: server_spans(data, log))
            return results
    results.append(("Jaeger", "empty", {}, {"reason": "No matching log trace and span ID"}))
    return results
