"""Measure direct Ad calls and retain trace IDs for backend correlation."""
import argparse
import json
import secrets
import time
from pathlib import Path

import grpc

lab = Path(__file__).parent
parser = argparse.ArgumentParser()
parser.add_argument("phase", choices=["healthy", "fault", "reset", "warmup"])
args = parser.parse_args()
count = 20 if args.phase == "warmup" else 300
records = []
with grpc.insecure_channel("127.0.0.1:19555") as channel:
    grpc.channel_ready_future(channel).result(timeout=30)
    get_ads = channel.unary_unary("/oteldemo.AdService/GetAds")
    start = time.monotonic()
    for index in range(count):
        time.sleep(max(0, start + index / 10 - time.monotonic()))
        trace_id = secrets.token_hex(16)
        parent = f"00-{trace_id}-{secrets.token_hex(8)}-01"
        sent = time.time()
        try:
            response = get_ads(b"", metadata=[("traceparent", parent)], timeout=2)
            status = "OK" if response else "EMPTY"
        except grpc.RpcError as exc:
            status = exc.code().name
        records.append({"time": sent, "trace": trace_id, "status": status})

summary = {
    "phase": args.phase,
    "start": records[0]["time"],
    "end": time.time(),
    "calls": count,
    "errors": sum(row["status"] != "OK" for row in records),
}
print(summary)
if args.phase != "warmup":
    output = lab / f"{args.phase}.json"
    output.write_text(json.dumps(dict(summary, requests=records), indent=2), encoding="utf-8")
