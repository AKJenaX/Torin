# Cluster adapters · feasibility and offline checks

The [SREGym-Lite evaluation](LITE.md) records the latest infrastructure screen and nine offline cases against the pinned routing oracle. Live benchmark results are pending.

The [roadmap](../../TORIN_DEVELOPMENT_ROADMAP.md) makes live cluster work conditional. [P4](../p4/REPORT.md) found zero errors in both CPU controls and verified both ordinary resets. That evidence gives no reason to increase workload limits. All four scored faults used the same Ad flag. The open coverage question is whether TORIN can distinguish an unreachable service from a healthy endpoint that only some callers can reach. Kubernetes node-local routing provides a concrete test that the single-host Compose lab cannot reproduce.

The [Minikube feasibility trial](MINIKUBE.md) exercised a real 90-second PodChaos failure and natural expiry. The [approval-gated runbook](RECOVERY.md) uses a separate, longer injection and scoped service accounts. The offline modules use the Python standard library. The original feasibility observer uses the dedicated kubeconfig and Docker CLI for probes.

## Reproduce

From the repository root run the following commands independently.

```powershell
python tests/test_cluster.py
python lab/p4/replay.py --check
python lab/cluster/readiness.py
```

The final command reads Docker engine information, local tool versions and workspace free space. Exit 1 indicates screening issues. The check neither contacts a Kubernetes API nor selects a context. A passing check only establishes local prerequisites.

The [pinned Lite guide](https://raw.githubusercontent.com/SREGym/SREGym/5fd8814c49042c8635bb5f908706bd44cf30e203/docs/SREGym-Lite.md) specifies a host with 8 vCPUs, 16 GB memory and 100 GB disk. Its [installation instructions](https://raw.githubusercontent.com/SREGym/SREGym/5fd8814c49042c8635bb5f908706bd44cf30e203/README.md) specify Python 3.12+, Helm 4+, kubectl, Docker, Kind for local use and uv 0.11.8+. The local check uses Docker-visible memory and workspace free space as conservative estimates for a fresh local run. These differ from total physical memory and disk capacity. A dedicated host or different Docker storage volume needs its own measurement.

| Local check | Observed |
| --- | --- |
| Linux engine | 16 CPUs, 7,975,669,760 bytes available to Docker |
| Host physical memory | 16,474,550,272 bytes |
| Workspace drive | 37,643,411,456 bytes free |
| Installed clients | Python 3.14.2, kubectl 1.36.1, uv 0.9.28 |
| Missing from PATH | Kind and Helm |

Five screening issues cover memory, free space, Kind, Helm and uv. An existing stopped Minikube profile belongs to the host owner. Both trials require explicitly disposable infrastructure. The Lite sizing guidance applies to the benchmark environment and does not establish minimum sizing for Chaos Mesh alone.

## Proposed trials

1. **Chaos Mesh v2.8.10 PodChaos**. Use [pod-failure](https://chaos-mesh.org/docs/simulate-pod-chaos-on-kubernetes/) against exactly one labelled, controller-managed pod in a dedicated namespace with a single backend. Capture the original controller spec, target UID, ready endpoints and baseline RPCs. Require injection confirmation and a failed independent call before proposing removal of that specific experiment. A time limit is a cleanup backstop. If expiry or controller replacement restores health before the approved intervention, record an unattributed recovery and withhold action credit. Check readiness and functional calls after removal. [Release](https://github.com/chaos-mesh/chaos-mesh/releases/tag/v2.8.10)
2. **SREGym-Lite** `internal_traffic_policy_local_astronomy_shop` at `5fd8814c49042c8635bb5f908706bd44cf30e203`. The [problem](https://raw.githubusercontent.com/SREGym/SREGym/5fd8814c49042c8635bb5f908706bd44cf30e203/sregym/conductor/problems/internal_traffic_policy_local.py) restricts the recommendation Service to local endpoints. Record the affected worker and probe from it before injection, during the fault and after mitigation. A successful same-node call can hide the fault. Compare ready EndpointSlice nodes with the worker set and require connectivity from the affected node. The [upstream oracle](https://raw.githubusercontent.com/SREGym/SREGym/5fd8814c49042c8635bb5f908706bd44cf30e203/sregym/conductor/oracles/internal_traffic_policy_mitigation.py) also allows full local coverage. TORIN's proposed action is narrower and restores only the captured Service policy. The harness separately resets placement and any other injection changes.

## Acceptance boundary

[oracle.py](oracle.py) checks normalized observations provided by the caller. It assumes the caller has already aligned the target, worker, timestamps and load. A healthy result requires a healthy baseline, an observed fault and two healthy follow-up samples. It reports cleanup independently using equality of the canonical desired spec and an explicitly empty residual resource list. Unknown probe results leave mitigation inconclusive. The [tests](../../tests/test_cluster.py) cover synthetic inputs and replay of the timed control.

For live acceptance preserve the existing PostgreSQL action history, exact revision approval, expiry, single claim and independent observer. Bind the cluster identity, run namespace, resource UID, resource version, allowed change and evidence to the approved plan. The isolated executor must reject drift, duplicate execution and ambient contexts. Keep the API and worker free of Kubernetes credentials. Record the native oracle result alongside two fresh, load-matched functional windows and telemetry. The observer must establish recovery independently of the executor receipt. Compare resource inventories before and after, including cluster-scoped objects, and verify namespace removal and disposal before the next trial. Keep the P3 Ad action restricted to its existing target.

## Reuse decision

| Candidate | Gap and alternatives | Cost and decision |
| --- | --- | --- |
| Read-only readiness and offline checks | P4 replay covers Ad flag state. It lacks node placement, EndpointSlice coverage and experiment residue. Existing Python and unittest suffice. | Maintain two small predicates and revisit upstream version assumptions when pins change. Useful now without deploying a service. |
| Disposable Kind and Helm | Compose cannot exercise per-node Service policy. Reusing the existing Minikube profile would mix lifecycle and ownership. | Multi-node capacity, pinned images, RBAC and teardown. Defer provisioning until a suitable disposable environment is available. |
| Chaos Mesh | Demo flags do not drive pod availability. Litmus is an alternative with a separate installation and probe contract. PodChaos exposes one scoped experiment resource. | Controller, daemon privileges, CRDs and cleanup checks. Limit to an isolated trial. |
| SREGym-Lite | Handwritten routing fixtures cannot establish performance against a published problem and oracle. The Lite suite includes the selected case. | External checkout, environment and workload setup, native oracle and reset validation. Defer live integration. Keep the deterministic investigator as baseline. |
