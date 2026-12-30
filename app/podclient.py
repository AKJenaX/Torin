"""Fixed paths and scoped service-account credentials for the disposable node."""
from datetime import datetime, timedelta
from ipaddress import IPv4Address
from pathlib import Path
import ssl

import httpx

from recovery import digest, require

SCOPE = "/namespaces/torin-probe"
CORE = "/api/v1" + SCOPE
FAULT = "/apis/chaos-mesh.org/v1alpha1" + SCOPE + "/podchaos/approved-failure"
FILES = Path("/run/cluster")


def address():
    ip = IPv4Address((FILES/"node").read_text().strip())
    require(ip.is_private and not ip.is_loopback, "Invalid local node address")
    return str(ip)


def client():
    token = (FILES/"token").read_text().strip()
    return httpx.Client(base_url=f"https://{address()}:8443", timeout=3, trust_env=False,
                        verify=ssl.create_default_context(cafile=str(FILES/"ca.crt")),
                        headers={"Authorization": "Bearer " + token})


def experiment(obj, name):
    meta, spec = obj["metadata"], obj["spec"]
    require(not meta.get("deletionTimestamp") and spec["action"] == "pod-failure"
            and spec["mode"] == "one" and spec["duration"] == "10m"
            and spec["selector"]["pods"] == {"torin-probe": [name]}, "Unexpected PodChaos")
    conditions = {c["type"]: c["status"] for c in obj["status"]["conditions"]}
    injected = (conditions.get("AllInjected") == "True" and conditions.get("AllRecovered") == "False"
                and conditions.get("Selected") == "True" and conditions.get("Paused") == "False")
    record, = obj["status"]["experiment"]["containerRecords"]
    require(record["id"] == "torin-probe/" + name, "Wrong pod")
    expires = datetime.fromisoformat(meta["creationTimestamp"]) + timedelta(minutes=10)
    return dict(uid=meta["uid"], rv=meta["resourceVersion"], spec=digest(spec),
                injected=injected, expires=expires.isoformat())


def snapshot(kube):
    def get(path):
        return kube.get(path).raise_for_status().json()

    cluster = get("/api/v1/namespaces/kube-system")["metadata"]["uid"]
    namespace = get(CORE)["metadata"]["uid"]
    deploy = get("/apis/apps/v1" + SCOPE + "/deployments/web")
    service = get(CORE + "/services/web")
    pod, = get(CORE + "/pods")["items"]
    name, uid = pod["metadata"]["name"], pod["metadata"]["uid"]
    require(deploy["spec"]["replicas"] == 1 and service["spec"]["ports"][0]["nodePort"] == 30080
            and service["spec"]["selector"] == {"app": "torin-probe"}
            and pod["metadata"]["labels"]["app"] == "torin-probe"
            and not pod["metadata"].get("deletionTimestamp"), "Unexpected lab workload")
    slices = get("/apis/discovery.k8s.io/v1" + SCOPE + "/endpointslices?labelSelector=kubernetes.io/service-name%3Dweb")
    part, = slices["items"]
    endpoint, = part["endpoints"]
    require(endpoint["targetRef"]["uid"] == uid, "Endpoint identity changed")
    ready = endpoint["conditions"]["ready"]
    condition, = [c for c in pod["status"]["conditions"] if c["type"] == "Ready"]
    require(type(ready) is bool and condition["status"] == str(ready), "Readiness disagreement")
    response = kube.get(FAULT)
    fault = None if response.status_code == 404 else experiment(response.raise_for_status().json(), name)
    return dict(cluster=cluster, namespace=namespace, deployment=deploy["metadata"]["uid"],
                service=service["metadata"]["uid"], pod=name, pod_uid=uid,
                spec=digest([deploy["spec"], service["spec"]]), ready=ready,
                image=pod["spec"]["containers"][0]["image"], experiment=fault)
