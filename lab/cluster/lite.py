"""Offline SREGym-Lite contract exercise. No cluster, credentials or action credit."""
import argparse
import contextlib
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace as Obj
from unittest.mock import patch
from uuid import uuid4

from oracle import routing_state
from readiness import blockers, inspect_host

PIN = "5fd8814c49042c8635bb5f908706bd44cf30e203"
SCENARIO = "internal_traffic_policy_local_astronomy_shop"
SOURCE = "sregym/conductor/oracles/internal_traffic_policy_mitigation.py"
SHA = "0c4e248e04beee8e287f791a2c6c9fc539398ef8be6035a6ca1e2867d9cf5419"
WORKERS = ("backend", "caller", "third")
VICTIM = "caller"


class Base:
    """Test double for the upstream application-level health check."""
    def __init__(self, problem):
        self.problem = problem

    def evaluate(self):
        return {"success": self.problem.app_ok}

    def fail(self, reason, **fields):
        return {"success": False, "reason": reason}


def load_oracle(root):
    source = root / SOURCE
    if hashlib.sha256(source.read_bytes()).hexdigest() != SHA:
        raise ValueError("Unexpected oracle source. Use the pinned LF checkout.")
    # Only the exact reviewed module is loaded. Supply inert clients and base checks.
    doubles = {
        "kubernetes": Obj(client=Obj(CoreV1Api=Obj, DiscoveryV1Api=Obj)),
        "kubernetes.client.rest": Obj(ApiException=RuntimeError),
        "sregym.conductor.oracles.failure": Obj(FailureClass=Obj(AMBIGUOUS="ambiguous")),
        "sregym.conductor.oracles.mitigation": Obj(MitigationOracle=Base),
    }
    with patch.dict(sys.modules, doubles):
        return runpy.run_path(str(source))["InternalTrafficPolicyMitigationOracle"]


def upstream(cls, policy, ready, tcp, app_ok):
    problem = Obj(FAULTY_SERVICE="recommendation", SERVICE_PORT=8080, namespace="offline",
                  worker_nodes=lambda: list(WORKERS), victim_node=VICTIM, app_ok=app_ok)
    oracle = cls(problem)
    oracle.core_v1.read_namespaced_service = lambda *args: Obj(spec=Obj(internal_traffic_policy=policy))
    endpoints = [Obj(node_name=n, conditions=Obj(ready=n in ready)) for n in WORKERS]
    oracle.discovery_v1.list_namespaced_endpoint_slice = lambda *a, **kw: Obj(items=[Obj(endpoints=endpoints)])
    probes = []

    def probe(node):
        probes.append(node)
        return tcp

    oracle._connectivity_probe = probe
    with contextlib.redirect_stdout(io.StringIO()):
        result = oracle.evaluate()
    return dict(success=result["success"], probe_nodes=probes)


def evaluate(cls):
    # Each row describes one synthetic observation, never an approval or live run.
    cases = [
        ("baseline", "Cluster", WORKERS[:1], True, True, VICTIM, True),
        ("held", "Local", WORKERS[:1], False, True, VICTIM, False),
        ("same_node_only", "Local", WORKERS[:1], False, True, "backend", True),
        ("restored", "Cluster", WORKERS[:1], True, True, VICTIM, True),
        ("full_local_coverage", "Local", WORKERS, True, True, VICTIM, True),
        ("probe_failure", "Cluster", WORKERS[:1], False, True, VICTIM, False),
        ("app_unhealthy", "Cluster", WORKERS[:1], True, False, VICTIM, True),
        ("missing_observation", "Cluster", WORKERS[:1], True, True, VICTIM, None),
        ("no_ready_endpoints", "Cluster", (), True, True, VICTIM, True),
    ]
    results = {}
    for name, policy, ready, tcp, app_ok, node, reachable in cases:
        native = upstream(cls, policy, ready, tcp, app_ok)
        route = routing_state(policy, set(WORKERS), set(ready), node, reachable)
        if node != VICTIM:
            route = "inconclusive"
        results[name] = dict(policy=policy, ready_nodes=list(ready), simulated_tcp=tcp,
                             simulated_app_health=app_ok, probe_node=node, reachable=reachable,
                             upstream_branch=native, independent_route=route,
                             policy_restored=policy == "Cluster")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1]/".runtime"/("sregym-"+PIN))
    parser.add_argument("--screen", action="store_true", help="Include read-only host capacity checks")
    parser.add_argument("--output", type=Path, help="Create a new result file, refusing overwrite")
    args = parser.parse_args()
    host = inspect_host() if args.screen else None
    issues = blockers(host) if host else None
    result = dict(run_id=str(uuid4()), timestamp_utc=datetime.now(timezone.utc).isoformat(),
                  mode="offline_simulation", pin=PIN, scenario=SCENARIO, oracle_sha256=SHA,
                  host=host, blockers=issues, live_attempts=0, verified_recoveries=0,
                  cases=evaluate(load_oracle(args.source)))
    data = json.dumps(result, indent=2)
    if args.output:
        with args.output.open("x", encoding="utf8") as stream:
            print(data, file=stream)
    else:
        print(data)
    if issues:
        sys.exit(1)
