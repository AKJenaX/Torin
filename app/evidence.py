import base64
import re

import httpx

OPERATION = "oteldemo.AdService/GetAds"
METRICS = '{__name__=~"torin:ad_(calls:rate30s|error_ratio:30s|p95_ms:30s)"}'


def read(client, source, query, extract):
    try:
        response = client.request(**query)
        response.raise_for_status()
        data = extract(response.json())
        return source, "complete" if data else "empty", query, data
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError) as exc:
        return source, "unavailable", query, {"error": type(exc).__name__}


def metrics(data):
    return [{"name": row["metric"]["__name__"], "samples": row["values"]}
            for row in data["data"]["result"]]


def log_entries(data):
    if data.get("timed_out") or data["_shards"]["failed"]:
        raise ValueError("Incomplete log search")
    entries = []
    for hit in data["hits"]["hits"]:
        record = hit["_source"]
        # Only keep the message category and join keys from the lab.
        body = record["body"]
        message = "GetAds Failed" if body.startswith("GetAds Failed") else "Served ads"
        entries.append({"message": message, "time": record["@timestamp"],
                        "trace": record.get("traceId"), "span": record.get("spanId")})
    return entries


def server_spans(data, log):
    spans = []
    for resource in data["result"]["resourceSpans"]:
        service = next((a["value"].get("stringValue") for a in resource["resource"]["attributes"]
                        if a["key"] == "service.name"), None)
        if service != "ad":
            continue
        for scope in resource["scopeSpans"]:
            for span in scope["spans"]:
                if span["name"] != OPERATION:
                    continue
                span_id = span["spanId"]
                if len(span_id) != 16:
                    span_id = base64.b64decode(span_id).hex()
                if span_id != log["span"]:
                    continue
                rpc = next((a["value"]["intValue"] for a in span.get("attributes", [])
                            if a["key"] == "rpc.grpc.status_code"), None)
                spans.append({"trace": log["trace"], "span": span_id, "operation": OPERATION,
                              "start_ns": span["startTimeUnixNano"], "grpc_status": rpc,
                              "status": span.get("status", {})})
    return spans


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
