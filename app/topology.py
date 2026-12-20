"""Extract a bounded downstream graph from one Jaeger v3 trace."""
import base64
from collections import defaultdict, deque
import re

OPERATION = "oteldemo.AdService/GetAds"
MAX_SPANS, MAX_HOPS, MAX_EDGES = 128, 2, 12


def identifier(value, size):
    if not re.fullmatch(f"[0-9a-f]{{{size}}}", value):
        value = base64.b64decode(value, validate=True).hex()
    if len(value) != size:
        raise ValueError("Malformed ID")
    return value


def downstream(root, nodes, children):
    queue = deque([(root, 0)])
    seen = {root}
    edges = []
    truncated = False
    while queue:
        parent, depth = queue.popleft()
        for child in sorted(children[parent]):
            if child in seen:
                truncated = True
                continue
            seen.add(child)
            origin, target = nodes[parent]["service"], nodes[child]["service"]
            hop = depth + (origin != target)
            if hop > MAX_HOPS or len(edges) >= MAX_EDGES:
                truncated = True
                continue
            if origin != target:
                edges.append(dict(source=origin, target=target, parent=parent, span=child,
                                  hop=hop, **nodes[child]["timing"]))
            queue.append((child, hop))
    return {"edges": edges, "truncated": truncated}


def server_spans(data, log):
    nodes = {}
    children = defaultdict(list)
    for resource in data["result"]["resourceSpans"]:
        service = next((a["value"].get("stringValue") for a in resource["resource"]["attributes"]
                        if a["key"] == "service.name"), None)
        for scope in resource["scopeSpans"]:
            for span in scope["spans"]:
                if identifier(span["traceId"], 32) != log["trace"]:
                    continue
                if not service or not re.fullmatch(r"[\w.:-]{1,80}", service):
                    raise ValueError("Unknown service")
                key = identifier(span["spanId"], 16)
                if len(nodes) >= MAX_SPANS or key in nodes:
                    raise ValueError("Oversized or ambiguous trace")
                if span.get("parentSpanId"):
                    children[identifier(span["parentSpanId"], 16)].append(key)
                start, end = int(span["startTimeUnixNano"]), int(span["endTimeUnixNano"])
                if end < start:
                    raise ValueError("Invalid duration")
                timing = dict(start_ns=str(start), duration_ms=(end-start)/1e6,
                              error=span.get("status", {}).get("code") == 2)
                nodes[key] = dict(service=service, timing=timing, raw=span)
    root = log["span"]
    if root not in nodes or nodes[root]["service"] != "ad":
        return []
    span = nodes[root]["raw"]
    if span["name"] != OPERATION or span["kind"] != 2:
        return []
    rpc = next((a["value"]["intValue"] for a in span.get("attributes", [])
                if a["key"] == "rpc.grpc.status_code"), None)
    return [dict(trace=log["trace"], span=root, operation=OPERATION, grpc_status=rpc,
                 status={"code": span.get("status", {}).get("code", 0)},
                 topology=downstream(root, nodes, children), **nodes[root]["timing"])]
