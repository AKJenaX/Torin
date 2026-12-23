"""Matched healthy load with four TORIN containers off/on. Never remove volumes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import time

import grpc

from common import CONFIG, CONTROL, FIXTURE, LAB, cmd, database_size, preflight, probe, provenance, save, stamp


def capacity(names):
    result = cmd("docker", "inspect", "--size", "-f", "{{.Name}} {{.SizeRw}}", *names)
    return dict(writable_bytes=sum(int(row.split()[1]) for row in result.splitlines()),
                postgres_bytes=database_size() if CONTROL[-1] in names else None)


def rss(name):
    result = cmd("docker", "top", name, "-eo", "pid,rss")
    return sum(int(line.split()[-1]) for line in result.splitlines()[1:])


def sample(names):
    with ThreadPoolExecutor(4) as pool:
        reads = {n: pool.submit(rss, n) for n in names}
        raw = cmd("docker", "stats", "--no-stream", "--format", "{{json .}}", *names)
        data = {row["Name"]: dict(cpu=float(row["CPUPerc"].rstrip("%")),
                                  rss_kib=reads[row["Name"]].result(), net_io=row["NetIO"])
                for row in map(json.loads, raw.splitlines())}
        if set(data) != set(names):
            raise RuntimeError("Missing container sample")
        return data


def measure(mode):
    names = FIXTURE if mode == "fixture" else FIXTURE + CONTROL
    with grpc.insecure_channel("127.0.0.1:19555") as channel, ThreadPoolExecutor(1) as pool:
        grpc.channel_ready_future(channel).result(timeout=20)
        call = channel.unary_unary("/" + CONFIG["scope"]["rpc"])
        probe(call, 20)
        start = capacity(names)
        rows = []
        for seed in CONFIG["seeds"]:
            begin = time.time()
            load = pool.submit(probe, call, CONFIG["calls"])
            snapshots = []
            for offset in (4, 14, 24):
                time.sleep(max(0, begin+offset-time.time()))
                snapshot = sample(names)
                snapshots.append(dict(elapsed=time.time()-begin, containers=snapshot))
            rows.append(dict(start=begin, block=seed, load=load.result(), stats=snapshots))
            print(mode, seed, rows[-1]["load"]["errors"], flush=True)
        return dict(before=start, after=capacity(names), rows=rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cycle-idle-lab", action="store_true", required=True)
    parser.parse_args()
    preflight()
    path = LAB / ".runtime" / ("profile-"+stamp()+".json")
    data = dict(provenance=provenance())
    try:
        cmd("docker", "stop", *CONTROL, timeout=100)
        data["fixture"] = measure("fixture")
    finally:
        cmd("docker", "start", CONTROL[-1])
        cmd("docker", "start", *CONTROL[:-1])
    time.sleep(12)
    preflight()
    data["enabled"] = measure("enabled")
    save(path, data)
    print(path)


if __name__ == "__main__":
    main()
