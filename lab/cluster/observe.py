"""Read-only observations of the single-node PodChaos expiry trial."""
import argparse
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import time

from expiry import classify_window


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def observe(profile, uid):
    if not re.fullmatch(r"torin-cm-[a-z0-9-]+", profile):
        raise ValueError("Expected a dedicated torin-cm profile")
    config = Path(__file__).resolve().parents[1] / ".runtime" / profile / "config"
    kubectl = ["kubectl", "--kubeconfig", str(config), "--context", profile,
               "--request-timeout=8s", "-n", "torin-probe", "get"]

    def get(*args):
        return json.loads(subprocess.check_output([*kubectl, *args, "-o", "json"], timeout=15))

    if get("namespace", "kube-system")["metadata"]["uid"] != uid:
        raise ValueError("Unexpected cluster")
    node, = get("nodes")["items"]
    if node["metadata"]["name"] != profile:
        raise ValueError("Unexpected node")
    deployment = get("deploy", "web")
    service = get("svc", "web")
    ip = ipaddress.ip_address(service["spec"]["clusterIP"])
    if not ip.is_private or deployment["spec"]["replicas"] != 1:
        raise ValueError("Unexpected fixture")
    pod, = get("pods", "-l", "app=torin-probe")["items"]
    name = pod["metadata"]["name"]
    start = now()
    calls = []
    for i in range(5):
        response = subprocess.run(
            ["docker", "exec", profile, "curl", "--noproxy", "*", "--max-time", "2",
             "-sf", f"http://{ip}/"], capture_output=True, timeout=8)
        calls.append(response.returncode)
        if response.returncode == 0 and b"Welcome to nginx!" not in response.stdout:
            raise ValueError("Unexpected HTTP response")
        if i < 4:
            time.sleep(1)
    ready = [e["targetRef"]["uid"] for part in get("endpointslices", "-l",
             "kubernetes.io/service-name=web")["items"] for e in part.get("endpoints", [])
             if e.get("conditions", {}).get("ready") is True]
    if get("pod", name)["metadata"]["uid"] != pod["metadata"]["uid"]:
        raise ValueError("Pod replacement")
    experiments = get("podchaos")["items"]
    conditions = {}
    experiment = None
    if experiments:
        fault, = experiments
        experiment = fault["metadata"]["uid"]
        if (fault["spec"]["action"] != "pod-failure" or
                fault["spec"]["selector"].get("pods") != {"torin-probe": [name]}):
            raise ValueError("Unexpected experiment")
        conditions = {c["type"]: c["status"] for c in fault.get("status", {}).get("conditions", [])}
    pod_uid = pod["metadata"]["uid"]
    row = dict(start=start, end=now(), cluster=uid, namespace=get("namespace", "torin-probe")["metadata"]["uid"],
               deployment=deployment["metadata"]["uid"], service=service["metadata"]["uid"],
               spec=digest([deployment["spec"], service["spec"]]), pod=name, pod_uid=pod_uid,
               image=pod["spec"]["containers"][0]["image"], ready=ready, calls=calls,
               experiment=experiment, conditions=conditions)
    return dict(row, state=classify_window(row))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile")
    parser.add_argument("cluster_uid")
    args = parser.parse_args()
    print(json.dumps(observe(args.profile, args.cluster_uid)))
