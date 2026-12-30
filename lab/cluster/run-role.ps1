# Run from PowerShell 7 on the trusted lab host. Only a single namespaced service account enters each container.
param(
    [Parameter(Mandatory)][ValidatePattern('^torin-cm-[a-z0-9-]+$')][string]$LabProfile,
    [Parameter(Mandatory)][guid]$ClusterUid,
    [Parameter(Mandatory)][ValidateSet('observe','execute','finalize','check')][string]$Mode,
    [guid]$Session,
    [ValidateRange(1,16)][int]$Windows = 16,
    [long]$Action,
    [ValidatePattern('^[a-f0-9]{64}$')][string]$Revision
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$runtime = (Resolve-Path "$PSScriptRoot/../.runtime").Path
$folder = Join-Path $runtime $LabProfile
$config = Join-Path $folder 'config'
function Invoke-TrialKubectl {
    kubectl --kubeconfig $config --context $LabProfile @args
}
if ((Invoke-TrialKubectl get ns kube-system -o 'jsonpath={.metadata.uid}') -ne $ClusterUid.ToString()) {
    throw 'Wrong cluster UID'
}
if ((Invoke-TrialKubectl get nodes -o name) -ne "node/$LabProfile") { throw 'Wrong node' }
$role = 'observer'
if ($Mode -eq 'execute') {
    if (!$Action -or !$Revision) { throw 'Supply the reviewed action and revision' }
    $role = 'executor'
    $command = @('podexecutor.py', $Action, $Revision)
} elseif ($Mode -eq 'check') {
    $command = @('-c','from podclient import client,snapshot; print(snapshot(client()))')
} else {
    if (!$Session -or $Session -eq [guid]::Empty) { throw 'Supply a unique observation session' }
    $command = @('podobserver.py', $Session.ToString(), '--windows', $Windows)
    if ($Mode -eq 'finalize') { $command += '--finalize' }
}
$mount = Join-Path $folder ([guid]::NewGuid().ToString())
New-Item -ItemType Directory $mount | Out-Null
try {
    $ca = Invoke-TrialKubectl config view --raw --flatten --minify -o 'jsonpath={.clusters[0].cluster.certificate-authority-data}'
    [IO.File]::WriteAllBytes("$mount/ca.crt", [Convert]::FromBase64String($ca))
    $node = Invoke-TrialKubectl get nodes -o 'jsonpath={.items[0].status.addresses[?(@.type=="InternalIP")].address}'
    [IO.File]::WriteAllText("$mount/node", $node)
    $credential = Invoke-TrialKubectl -n torin-probe create token "torin-$role" --duration=20m
    [IO.File]::WriteAllText("$mount/token", $credential)
    docker run --rm --read-only --cap-drop ALL --security-opt no-new-privileges:true `
        --network $LabProfile --network torin-p0_state `
        -e PGHOST=torin-db -e PGDATABASE=torin -e "PGUSER=torin_$role" `
        --mount "type=bind,source=$mount,target=/run/cluster,readonly" `
        --mount "type=bind,source=$runtime/${role}_db,target=/run/secrets/db_password,readonly" `
        torin-p1:local python -u @command
} finally {
    foreach ($leaf in 'token','node','ca.crt') {
        $file = Join-Path $mount $leaf
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
    }
    [IO.Directory]::Delete($mount)
}
