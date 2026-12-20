"""Paired read-only requests against the isolated AD-RECOVERY-001 services."""
import json
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

import grpc

run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + sys.argv[1]
out = Path(__file__).parent / run_id
out.mkdir()
direct = Request("http://127.0.0.1:18013/flagd.evaluation.v1.Service/ResolveBoolean",
                 data=b'{"flagKey":"adFailure","context":{}}',
                 headers={"Content-Type": "application/json"})
calls = {}
for mode, port in (("lru", 19556), ("disabled", 19557)):
    channel = grpc.insecure_channel(f"127.0.0.1:{port}")
    grpc.channel_ready_future(channel).result(timeout=10)
    calls[mode] = channel.unary_unary("/oteldemo.AdService/GetAds")

errors = dict.fromkeys(calls, 0)
start = time.monotonic()
with (out / "requests.jsonl").open("x") as file:
    for i in range(300):
        time.sleep(max(0, start + i / 10 - time.monotonic()))
        row = {"time": time.time()}
        with urlopen(direct, timeout=3) as response:
            row["flagd"] = json.load(response)
        futures = {}
        for mode, call in calls.items():
            trace = secrets.token_hex(16)
            row[mode] = {"trace": trace, "time": time.time()}
            header = f"00-{trace}-{secrets.token_hex(8)}-01"
            futures[mode] = call.future(b"", metadata=[("traceparent", header)], timeout=2)
        for mode, future in futures.items():
            status = future.code().name
            row[mode]["status"] = status
            errors[mode] += status != "OK"
        file.write(json.dumps(row) + "\n")
print(run_id, row["flagd"], errors, time.monotonic() - start)
