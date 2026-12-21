# Run with PowerShell 7. Paths in Compose are relative to the sibling Demo.
$ErrorActionPreference = 'Stop'
$demo = Join-Path $PSScriptRoot '../../opentelemetry-demo'
$runtime = Join-Path $PSScriptRoot '.runtime'
if ((git -C $demo rev-parse HEAD) -ne 'a099e92e31106ccd7466378655365bcafbfd5ccf') {
    throw 'P1 requires the pinned P0 checkout'
}
New-Item -ItemType Directory -Force $runtime | Out-Null
foreach ($name in 'db_password','webhook_token','proposer_token','approver_token','executor_db','observer_db','worker_db','api_db') {
    $path = Join-Path $runtime $name
    if (!(Test-Path $path)) {
        $bytes = [Security.Cryptography.RandomNumberGenerator]::GetBytes(32)
        [IO.File]::WriteAllText($path, [Convert]::ToHexString($bytes))
    }
}
$config = Get-Content -Raw "$demo/src/prometheus/prometheus-config.yaml"
$config += @"

rule_files: [/etc/prometheus/torin.yaml]
alerting:
  alertmanagers:
    - static_configs:
        - targets: ['torin-alertmanager:9093']
"@
[IO.File]::WriteAllText("$runtime/prometheus.yaml", $config)
$env:DEMO_VERSION = '3.2.0'
$compose = @('compose','--parallel','1','-p','torin-p0',
    '-f',"$demo/compose.yaml",'-f',"$demo/compose.observability.yaml",
    '-f',"$PSScriptRoot/compose.p0.yaml",'-f',"$PSScriptRoot/images.lock.json",
    '-f',"$PSScriptRoot/compose.p1.yaml")
if ($args.Count) {
    docker @compose @args
} else {
    docker @compose build torin-api torin-observer
    if ($LASTEXITCODE) { throw 'API build failed' }
    docker @compose up -d --no-build --wait torin-db
    if ($LASTEXITCODE) { throw 'Lab startup failed' }
    $roles = @{}
    foreach ($role in 'api','executor','observer','worker') {
        $roles[$role] = [IO.File]::ReadAllText("$runtime/${role}_db").Trim()
    }
    $roles | ConvertTo-Json -Compress | docker @compose run --rm --no-deps -T torin-init
    if ($LASTEXITCODE) { throw 'P3 database grants failed' }
    docker @compose up -d --no-build --wait ad prometheus torin-alertmanager torin-worker
}
if ($LASTEXITCODE) { throw 'P1 Compose command failed' }
