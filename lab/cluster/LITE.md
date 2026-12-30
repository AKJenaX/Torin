# SREGym-Lite · Astronomy Shop routing evaluation

The [Linux preparation and offline replay guide](LITE-PREP.md) covers the future disposable host and the synthetic approval, verification and reset transcript. These checks do not run a benchmark.

**Live evaluation blocked at infrastructure screening.** [Screen and synthetic outcomes](lite-screen.json) were recorded on 30 December 2026 at 10:54:49 UTC. Zero live attempts, zero recovery credits. No cluster was created, no fault injected and no action registered.

## Infrastructure

The [pinned guide](https://github.com/SREGym/SREGym/blob/5fd8814c49042c8635bb5f908706bd44cf30e203/docs/SREGym-Lite.md) describes a four-node Kind cluster with one control plane and three workers. The [installation guide](https://github.com/SREGym/SREGym/blob/5fd8814c49042c8635bb5f908706bd44cf30e203/README.md) lists tool requirements.

| Check | Observed | Reference |
| --- | --- | --- |
| Docker | Linux, 16 CPUs | 8 CPUs minimum |
| Memory | Docker 7.98 GB, physical host 16.47 GB | 16 GB minimum on the Kind host |
| Disk | 26.11 GB free on the workspace drive | 100 GB host disk |
| Python and kubectl | 3.14.2 and 1.36.1 | Python 3.12+ and kubectl |
| Kind and Helm | Neither on PATH | Kind and Helm 4+ |
| uv | 0.9.28 | 0.11.8+ |

Both local Docker contexts reported the same memory ceiling. The workspace drive has about 511 GB total. TORIN uses free space as a conservative screen for a fresh installation. The upstream disk figure describes capacity. Verify actual Docker storage headroom separately. The prior single-node Minikube profile cannot represent a caller on a different worker. Its Helm 3 tool also falls below this pin's requirement. No host settings, global tools or existing Docker resources were changed.

## Offline findings

[The scenario](https://github.com/SREGym/SREGym/blob/5fd8814c49042c8635bb5f908706bd44cf30e203/sregym/conductor/problems/internal_traffic_policy_local.py) pins frontend and recommendation to different workers, sets the recommendation Service to Local and restarts the backend to break established connections. The [oracle](https://github.com/SREGym/SREGym/blob/5fd8814c49042c8635bb5f908706bd44cf30e203/sregym/conductor/oracles/internal_traffic_policy_mitigation.py) considers application health, ready endpoint coverage, routing policy and TCP connectivity from the affected worker.

[The exercise](lite.py) loads the SHA-256-checked upstream oracle module with simulated Kubernetes clients, base health, and TCP responses. Its policy branch, endpoint filtering and probe-node choice run from the pinned source. TORIN evaluates a separate synthetic routing observation. No network calls, benchmark workload, application health checks or native probe pods were exercised by these cases.

| Synthetic input | Upstream branch | TORIN route |
| --- | --- | --- |
| Baseline or restored Cluster policy | Pass | Healthy |
| Held Local fault on uncovered caller | Fail | Fault |
| Only a backend-node observation | Fail | Inconclusive |
| Local with all workers covered | Pass | Healthy, policy still changed |
| Failed TCP probe after policy reset | Fail | Failed |
| Unhealthy application with reachable route | Fail | Healthy |
| Missing independent probe or empty ready endpoint set with simulated TCP success | Pass | Inconclusive |

The last cases deliberately supply contradictory inputs. A reachable route cannot establish application health. Full endpoint coverage can satisfy the upstream mitigation check without restoring the captured policy. No row establishes an approved effect, reset or sustained recovery.

## Reproduce

Run `python lab/cluster/readiness.py` first. A blocked screen exits 1. To replay on a fresh checkout use PowerShell from the TORIN root. The sparse checkout stays in ignored runtime storage.

```powershell
$pin = '5fd8814c49042c8635bb5f908706bd44cf30e203'
$dir = "lab/.runtime/sregym-$pin"
if (Test-Path $dir) { throw 'Use the existing verified checkout or a fresh directory' }
git init -q $dir
git -C $dir remote add origin https://github.com/SREGym/SREGym.git
git -C $dir fetch --depth=1 --filter=blob:none origin $pin
git -C $dir sparse-checkout set --no-cone /docs/SREGym-Lite.md /kind/kind-config.yaml /sregym/conductor/oracles/internal_traffic_policy_mitigation.py /sregym/conductor/problems/internal_traffic_policy_local.py
git -C $dir -c core.autocrlf=false checkout --detach $pin
python lab/cluster/lite.py
python tests/test_lite.py -v
python lab/cluster/lite.py --screen --output "lab/.runtime/lite-$([guid]::NewGuid()).json"
```

The final command saves a new record even if the infrastructure screen exits 1. It never provisions a cluster. Without the upstream checkout the test suite skips the source comparison. The standard-library test harness reuses TORIN's routing predicate. Reimplementing upstream scoring would conceal future changes. Running the entire suite here would require a larger host, separate dependencies and privileged setup. The offline cost is maintaining a source digest and test doubles when upgrading the pin. No production dependencies were added.

## Live acceptance still required

1. Use a disposable host with adequate Docker resources, the pinned full checkout, dedicated kubeconfig and the guide's Linux inotify settings. Check all four nodes, worker identities and starting inventory. Keep existing TORIN services and credentials separate.
2. Run only `internal_traffic_policy_local_astronomy_shop`. Capture the original Service and both Deployment specs. Obtain baseline traffic from all workers so the eventual victim has a matched reference. Hold the fault and verify caller placement, uncovered EndpointSlices and failed fresh requests from that worker.
3. Before any intervention, implement and test a separate allowlisted policy restore through P3. Bind the cluster, namespace, Service UID, resource version, exact change and evidence to an expiring approval. Require a durable claim, drift checks and conditional mutation. Keep Kubernetes credentials out of the API and worker. The existing PodChaos executor is ineligible.
4. Require the native mitigation oracle plus an independent observer checking the same affected worker with fresh connections, expected RPC responses, readiness and two consecutive load-matched windows after settling. Withhold credit on missing evidence, placement drift, automatic restoration or dropped traffic. A receipt cannot verify recovery.
5. After scoring, separately run the harness reset and check both node selectors, original routing policy, application readiness, namespace and cluster-scoped inventories, probe removal and infrastructure disposal. Report unresolved residue separately.
