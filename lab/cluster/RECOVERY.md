# Approval-gated PodChaos recovery

## Live results · 30 December 2026 UTC

**One verified intervention and one inconclusive intervention.** Each trial used a fresh namespace, pod and experiment on the same disposable Minikube profile. I exercised the proposer and approver roles separately on the same trusted lab host. Both decisions covered a reviewed revision. Both executor invocations returned HTTP 200 from Kubernetes. Repeating each invocation returned the same receipt. Each history has one claim and one receipt. The concurrent mock test counts actual DELETE attempts.

| Evidence | Baseline | Fault used for review | Delete receipt | Native recovery | Independent verdict |
| --- | --- | --- | --- | --- | --- |
| [Action 6](pod-delayed.json) | #56, 300/300 successful | #60, 31 refusals and 269 timeouts | 10:06:29 | 10:08:00 | Inconclusive at 10:07:53 |
| [Action 7](pod-recovery.json) | #70, 300/300 successful | #72, 30 refusals and 270 timeouts | 10:14:36 | 10:14:36 | Verified at 10:15:59 |

During action 6 the controller logged a lease renewal timeout and loss of leadership at 10:04:55. Kubernetes set the deletion timestamp, but finalization was delayed. Both eligible windows (#63 and #64) had 300 connection failures and unavailable snapshots while deletion was pending. Chaos Mesh later reported recovery and removed its finalizer. Windows #67–69 had 900 successful calls. The relay cleared the incident only after observing late health. The verification record remains inconclusive.

Before action 7 the operator upgraded the same pinned chart with the longer lease settings below. Chaos Mesh reported injection at 10:13:21 and recovery at 10:14:36, ahead of expected expiry at 10:23:20. The first two eligible windows (#75 and #76) had 600 successful calls, with p95 of 2.49 and 2.61 ms. Both confirmed the original pod UID and image, ready endpoint, unchanged Deployment and Service spec digest, and absent PodChaos. The controller had zero restarts at the native recovery check. A single repeat under changing host load cannot isolate the effect of the lease adjustment.

The [unscored pilot](pod-pilot.json) retains the two persisted observations from the earlier probe. The initial 750 ms connect timeout exceeded the 100 ms traffic interval. Only 76 attempts fit in the incomplete window. Other samples were lost during database timeouts. No proposal was made. Chaos Mesh recorded application at 09:49:45 and natural recovery at 10:01:23, 100 seconds after nominal expiry. The timer depends on a functioning controller. Treat it as a backstop and verify teardown.

Before and after each approval trial, 203 sorted resource names matched across namespaces, CRDs, cluster roles and bindings, validating and mutating webhooks, nodes, persistent volumes, storage classes and API services. The SHA-256 of each PowerShell inventory was `41f2cd93e64056dd5eb95d3c4c61395c50bed57686e2904722b42a8cd8ad1c72`. This compares names only. No PodChaos remained. The disposable profile, Docker node, volume and network were absent after teardown.

Run `python tests/test_pod_trials.py` offline to check both exports against the plan hashes, native events, evidence, receipt and independently recomputed windows. Native events were selected by experiment UID and appended to each export before namespace removal.

## Scope

Only `delete_podchaos` on `torin-probe/approved-failure` is eligible. The target must be a ten-minute, single-pod `pod-failure` on the disposable web fixture. There is no option for a command, arbitrary resource, rollout, pod deletion or restart. The Ad executor rejects Kubernetes plans and vice versa. The host operator creates the fault separately.

The read-only [observer](../../app/podobserver.py) sends 300 HTTP GETs at 10/s via NodePort 30080. It records connection refusals, connect timeouts, other failures, p95, the expected Nginx response and matched Kubernetes snapshots at both ends. A local connect budget of 80 ms leaves room in each 100 ms slot. Read timeout is 750 ms. A full fault window requires 300 failed connections with at least ten explicit refusals, the pause image, matching unready pod and EndpointSlice, and confirmed injection on the same UID-bound fixture. A timeout-only outage cannot qualify. A complete window spans 29–32 seconds.

The [operator relay](podtrial.py) sends an Alertmanager-format webhook for the measured window. This tests P1 ingestion using a lab-generated alert. Prometheus and Alertmanager do not detect this Kubernetes fault. The existing PostgreSQL worker copies the exact observer row by session and start time. A [deterministic rule](../../app/podpolicy.py) evaluates PodProbe evidence separately from Ad ranking. It identifies an injected outage within this controlled scenario. The support statements share a source and do not establish general diagnostic accuracy.

The [proposal](../../app/recovery.py) binds the evidence, report, incident, session, baseline and fault IDs, target state and approval deadline to a revision. Require a healthy reference under 12 minutes old, a matching latest fault within 45 seconds and at least 150 seconds left before expected expiry. Approval lasts at most 120 seconds from proposal creation. A rejection is final. The proposer cannot approve. The same host has access to both lab roles, so this tests software isolation only. Separate people would require separate credential custody.

The [executor](../../app/podexecutor.py) checks the approval, investigation and live state, persists a unique claim, then repeats the checks under the incident and investigation locks. A Kubernetes DELETE carries both UID and resourceVersion preconditions. A completed retry returns its existing receipt. After a crash with a durable claim, a retry only reads state. An absent experiment with matching fixture identity before the deadline permits reconciliation. Uncertain outcomes require investigation and block another proposal. There is no exactly-once network guarantee. The Kubernetes API can atomically check the experiment, but other objects can change between reads.

An applied or reconciled receipt starts a 15-second settling period. Only the observer can write a verification. The first two eligible windows must meet [P3 continuity rules](../../app/verification.py), have the same fixture identities and spec hash, the original image, one ready endpoint, no experiment, zero errors and p95 at most 500 ms. Receipt, alert clearance and natural expiry cannot prove success. Missing data or expiry during verification yields no credit. A reconciled receipt alone cannot establish who removed a fault.

## Reproduce on a trusted disposable host

The first approval used the default 15-second leader lease with 10 seconds to renew. To reproduce the second trial add `--set controllerManager.leaderElection.leaseDuration=90s --set controllerManager.leaderElection.renewDeadline=60s` to the Helm command. Wait for the new controller to hold the lease before injecting. These settings tolerate longer delays and can slow failover. They are specific to this single-node lab.

Use PowerShell 7 from the project root. Run `./lab/p1.ps1` to provision roles and images. Follow [the control setup](MINIKUBE.md#reproduce-the-control) through Helm installation and Deployment rollout only. Use a fresh profile, an isolated kubeconfig, the pinned chart, and a Docker network named after that profile. Record the namespace and cluster-scoped inventory before creating the fixture. Quote comma-separated resource lists when passing them through PowerShell functions.

```powershell
Invoke-LabKubectl -n torin-probe patch service web --type merge -p '{"spec":{"type":"NodePort","ports":[{"nodePort":30080,"port":80,"targetPort":80}]}}'
Invoke-LabKubectl create -f lab/cluster/recovery-rbac.yaml
$session = [guid]::NewGuid().ToString()
$lab = @{LabProfile=$name;ClusterUid=$uid}
./lab/cluster/run-role.ps1 @lab -Mode check
# Record $name, $uid and $session for the operator terminal.
./lab/cluster/run-role.ps1 @lab -Mode observe -Session $session
```

The observer stops after verification or 16 windows. In the second terminal restore the three identifiers, the dedicated kubeconfig and the Invoke-LabKubectl function. Require a healthy window and check cluster identity again before injection.

```powershell
$lab = @{LabProfile=$name;ClusterUid=$uid}
if ((Invoke-LabKubectl get ns kube-system -o 'jsonpath={.metadata.uid}') -ne $uid) { throw 'Wrong cluster' }
$obs=(Invoke-RestMethod http://127.0.0.1:18000/v1/observations/$session)[-1].sample
$record=$obs.final
if ($record.cluster -ne $uid -or !$record.ready -or $record.experiment -or $obs.calls -ne 300 -or $obs.errors -or $obs.other_errors) {throw 'no healthy baseline'}
if ((Invoke-LabKubectl get pod $record.pod -n torin-probe -o 'jsonpath={.metadata.uid}') -ne $record.pod_uid) {throw 'Pod drift'}
$trial=@{ apiVersion='chaos-mesh.org/v1alpha1';kind='PodChaos';metadata=@{name='approved-failure';namespace='torin-probe'};spec=@{action='pod-failure';mode='one';duration='10m';selector=@{pods=@{'torin-probe'=@($record.pod)}}}}
$trial | ConvertTo-Json -Depth 10 | kubectl --kubeconfig $env:KUBECONFIG --context $name create -f -
Invoke-LabKubectl wait -n torin-probe podchaos/approved-failure --for=condition=AllInjected --timeout=60s
```

Wait for a full `fault` window and run the two steps separately, allowing the worker to finish.

```powershell
python lab/cluster/podtrial.py fire $session
python lab/cluster/podtrial.py propose $session
Invoke-LabKubectl get podchaos approved-failure -n torin-probe -o json
```

Review the full plan, observed pod, experiment UID, resourceVersion, remaining duration, evidence and intended impact. The approver must enter the reviewed values explicitly. To decline, use the rejections endpoint and skip execution.

```powershell
$action = [long](Read-Host 'Reviewed action ID')
$revision = Read-Host 'Reviewed SHA-256 revision'
$url = "http://127.0.0.1:18000/v1/actions/$action"
$token = (Get-Content lab/.runtime/approver_token -Raw).Trim()
try {
    Invoke-RestMethod "$url/approvals" -Headers @{Authorization="Bearer $token"} -Method Post -ContentType application/json -Body (@{revision=$revision}|ConvertTo-Json)
} finally { Remove-Variable token }
```

Launch the executor separately with that exact ID and revision. Never mount the host kubeconfig in the application containers.

```powershell
./lab/cluster/run-role.ps1 @lab -Mode execute -Action $action -Revision $revision
Invoke-RestMethod $url
```

Wait for the observer. If interrupted, `-Mode finalize -Session $session` evaluates saved data and can record insufficient coverage after the P3 timeout. Only close after independent verification. For an unsuccessful verdict followed by late restoration, run the observer again on the same session with `-Windows 3`. Use `clear-late` instead of `close` only when the final two later windows are healthy. This resolves the alert without changing the action verdict. Export before teardown and review the JSON under ignored runtime storage before sharing it. Preserve native event times, reasons and messages separately using the approved experiment UID.

```powershell
python lab/cluster/podtrial.py close $session
python lab/cluster/podtrial.py export $session
$experiment = (Invoke-RestMethod $url).plan.resource.experiment.uid
Invoke-LabKubectl -n torin-probe get events --field-selector "involvedObject.uid=$experiment" -o 'custom-columns=AT:.lastTimestamp,REASON:.reason,MESSAGE:.message'
```

On failure preserve observations and inspect the native experiment. Let the safety duration expire if no intervention was approved. Never attribute automatic restoration to TORIN. Verify the disposable UID, remove the RBAC manifest with `Invoke-LabKubectl delete -f lab/cluster/recovery-rbac.yaml`, then follow the [control teardown](MINIKUBE.md) and compare inventories before profile deletion. Check the profile, Docker container, volume and network are absent afterwards.

## Reuse and cost

| Addition | Need and alternatives | Cost and justification |
| --- | --- | --- |
| Fixed Kubernetes reads and conditional DELETE using existing HTTPX | File replacement cannot stop PodChaos. A full SDK adds a dependency for a handful of stable lab paths. Shelling out from the executor would need a client binary and explicit context control. | Maintain pinned response fields, TLS and error handling. Revisit the official SDK if the resource set expands. |
| [Service accounts](recovery-rbac.yaml) and [role launcher](run-role.ps1) | The P3 file mount cannot represent object permissions. Ambient admin access would allow unrelated writes. | Two short-lived tokens issued separately, namespaced read permissions and named namespace identity reads. Only the executor can delete the named experiment. A trusted operator handles provisioning and cleanup. No Docker socket or admin credential enters either container. |
| NodePort probe and manual webhook relay | Ad gRPC and its alert rules cannot measure the web Service. A new in-cluster monitoring stack would duplicate the existing lab for a single fixture. | One lab port, bounded HTTP traffic and observation rows. Restrict to a private Docker network. A real routing and detection study would need additional telemetry. |

Run the isolated PostgreSQL tests with `Get-Content -Raw tests/pod_recovery.py | docker exec -i torin-p0-torin-api-1 python -`. They simulate Kubernetes responses, including a conflict and a lost response.
