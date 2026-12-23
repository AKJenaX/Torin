# Lab operator only. Supply the exact revision from the reviewed proposal.
param(
    [Parameter(Mandatory)][long]$Action,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{64}$')][string]$Revision
)
$ErrorActionPreference = 'Stop'
$base = "http://127.0.0.1:18000/v1/actions/$Action"
$proposal = Invoke-RestMethod $base
if ($proposal.revision -cne $Revision -or $proposal.plan.target -ne 'p0/ad/adFailure' -or
    $proposal.plan.action -ne 'restore_ad_flag' -or $proposal.state -ne 'pending') {
    throw 'No matching pending Ad reset'
}
$token = (Get-Content -Raw "$PSScriptRoot/../.runtime/approver_token").Trim()
$decision = Invoke-RestMethod "$base/approvals" -Method Post -ContentType 'application/json' `
    -Headers @{Authorization="Bearer $token"} -Body (@{revision=$Revision} | ConvertTo-Json)
if ($decision.state -ne 'approved') {throw 'Not approved'}
& "$PSScriptRoot/../p1.ps1" run --rm --no-deps torin-executor python executor.py $Action $Revision
Invoke-RestMethod $base | Select-Object id,state,revision
