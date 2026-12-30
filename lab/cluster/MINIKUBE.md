# Single-node PodChaos feasibility · 30 December 2026

**A timed pod failure ran successfully on this host.** The disposable Docker-backed Minikube profile had two CPUs and 3 GiB RAM. Chaos Mesh reported successful application at 08:18:51 UTC and recovery at 08:20:21 UTC. There were zero TORIN approvals or executor calls. This establishes a timed control for later comparison.

| UTC window start | Ready endpoints | Successful requests | Chaos Mesh |
| --- | ---: | ---: | --- |
| 08:18:17 | 1 | 5/5 | No experiment |
| 08:18:53 | 0 | 0/5 | Injected |
| 08:19:21 | 0 | 0/5 | Injected |
| 08:20:40 | 1 | 5/5 | Recovered |
| 08:20:48 | 1 | 5/5 | Recovered |

[Recorded observations](pod-expiry.json) contain the native event history and five windows. Each successful curl returned the expected Nginx page via the Service cluster IP from the node. All ten failures returned curl exit 7 (connection failure). Each window contains five calls separated by one-second pauses, with readiness sampled after the calls. The Deployment, Service and pod retained their UIDs. The controller and Service spec digest stayed constant. Chaos Mesh substituted its default pause image, then restored the original image. The container restarted twice. The pause tag floats, so the evidence includes its resolved digest.

Docker stats sampled the node before workload creation, during injection and after recovery at 992.3, 987.5 and 996.8 MiB respectively. CPU was 34.55%, 84.56% and 35.00% on the Docker scale of 100% per core. These three spot samples do not measure peak utilization. The host's existing Compose stack was running throughout. The five namespace names and 23 CRD count matched before fixture creation and after namespace removal. No PodChaos objects remained. After profile deletion, the profile name was absent from the Minikube profile directory and Docker container, volume and network lists. Full cluster-wide object equivalence and repeated-run isolation remain untested.

## Reproduce the control

Offline from the repository root, run `python lab/cluster/expiry.py` and `python tests/test_cluster.py`. Replay recomputes the observations and checks identity, elapsed time, image restoration and the recorded cleanup checks. It reads no live resources.

For a new live trial use a fresh dedicated Docker-backed profile. The commands below assume PowerShell 7, Minikube 1.39.0, kubectl 1.36.1 and Helm 3.19.4. The original run used a checksum-verified Helm binary under ignored runtime storage. The [chart](https://charts.chaos-mesh.org/) installs a privileged daemon in the disposable node. Use the [namespace filter](https://chaos-mesh.org/docs/configure-enabled-namespace/) and scope the [PodChaos](https://chaos-mesh.org/docs/simulate-pod-chaos-on-kubernetes/) selector to exactly one pod.

```powershell
$name = 'torin-cm-' + [guid]::NewGuid().ToString('N').Substring(0,8)
$base = Join-Path $PWD "lab/.runtime/$name"
New-Item -ItemType Directory $base -ErrorAction Stop | Out-Null
$env:KUBECONFIG = Join-Path $base 'config'
$PSNativeCommandUseErrorActionPreference = $true
$ErrorActionPreference = 'Stop'
function Invoke-LabKubectl { kubectl --kubeconfig $env:KUBECONFIG --context $name @args }
minikube start -p $name --driver=docker --container-runtime=containerd --kubernetes-version=v1.37.0 --memory=3072mb --cpus=2 --keep-context --install-addons=false --wait=all --wait-timeout=240s
$uid = Invoke-LabKubectl get namespace kube-system -o 'jsonpath={.metadata.uid}'
if ((Invoke-LabKubectl get nodes -o name) -ne "node/$name") { throw 'Unexpected node' }
helm pull chaos-mesh --repo https://charts.chaos-mesh.org --version 2.8.10 --destination $base
$chart = Join-Path $base 'chaos-mesh-2.8.10.tgz'
$pin = Get-Content lab/cluster/pod-expiry.json -Raw | ConvertFrom-Json
if ((Get-FileHash $chart).Hash -ne $pin.chart_sha256) { throw 'Chart drift' }
helm install torin $chart --kubeconfig $env:KUBECONFIG --kube-context $name --namespace chaos-mesh --create-namespace --set controllerManager.replicaCount=1 --set controllerManager.enableFilterNamespace=true --set chaosDaemon.runtime=containerd --set chaosDaemon.socketPath=/run/containerd/containerd.sock --set dashboard.create=false --set dnsServer.create=false --wait --timeout 4m
Invoke-LabKubectl get ns,crd -o name
Invoke-LabKubectl create -f lab/cluster/fixture.yaml
Invoke-LabKubectl rollout status deployment/web -n torin-probe --timeout=90s
function Measure-TrialWindow([string]$phase) {
    $row = python lab/cluster/observe.py $name $uid
    $row | Out-File -NoClobber -Encoding utf8 "$base/$phase.json"
    $row | ConvertFrom-Json
}
$before = Measure-TrialWindow baseline
if ($before.state -ne 'healthy' -or $before.experiment) { throw 'Need healthy reference' }
if ((Invoke-LabKubectl get pod $before.pod -n torin-probe -o 'jsonpath={.metadata.uid}') -ne $before.pod_uid) { throw 'Pod changed' }
$trial = @{
    apiVersion='chaos-mesh.org/v1alpha1'
    kind='PodChaos'
    metadata=@{name='timed-failure';namespace='torin-probe'}
    spec=@{action='pod-failure';mode='one';duration='90s';selector=@{pods=@{'torin-probe'=@($before.pod)}}}
}
$trial | ConvertTo-Json -Depth 10 | kubectl --kubeconfig $env:KUBECONFIG --context $name create -f -
Invoke-LabKubectl wait -n torin-probe podchaos/timed-failure --for=condition=AllInjected --timeout=50s
Measure-TrialWindow held
Start-Sleep -Seconds 15
Measure-TrialWindow steady
Invoke-LabKubectl wait -n torin-probe podchaos/timed-failure --for=condition=AllRecovered --timeout=160s
Invoke-LabKubectl wait -n torin-probe "pod/$($before.pod)" --for=condition=Ready --timeout=90s
Start-Sleep -Seconds 15
Measure-TrialWindow after1
Measure-TrialWindow after2
Invoke-LabKubectl get podchaos timed-failure -n torin-probe -o 'jsonpath={.status.experiment.containerRecords}'
```

Clean up the dedicated profile even after an interrupted run. Verify its identity first. Keep observations under the new run directory. The recorded JSON combines the five observations with the native event, image, Docker stats and teardown measurements taken separately.

```powershell
if ($name -notmatch '^torin-cm-[a-f0-9]{8}$' -or !$uid -or (Invoke-LabKubectl get namespace kube-system -o 'jsonpath={.metadata.uid}') -ne $uid) { throw 'Check profile identity' }
Invoke-LabKubectl delete namespace torin-probe --ignore-not-found --timeout=90s
Invoke-LabKubectl get ns,crd -o name
Invoke-LabKubectl get podchaos -A
minikube delete -p $name
docker ps -a --format '{{.Names}}' | Select-String $name
docker volume ls --format '{{.Name}}' | Select-String $name
docker network ls --format '{{.Name}}' | Select-String $name
```

## Scope and cost

The existing Minikube binary and cached Kubernetes image enabled a single-node check without provisioning Kind. A digest-pinned Nginx fixture with a readiness probe isolates service reachability at low resource cost. It adds one disposable Deployment and Service and requires no application changes. The Ad fixture lacks Kubernetes EndpointSlices and could not exercise PodChaos on Compose. The Helm chart adds node privileges, image pulls and cluster-wide definitions, which justify keeping it on a disposable profile. Helm and curl are lab tools only. The TORIN application gains no dependencies.

A full adapter still needs the [approval, incident evidence, isolated execution and independent verification criteria](README.md#acceptance-boundary). A single node cannot test the multi-node SREGym case.
