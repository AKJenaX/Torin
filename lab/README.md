# TORIN P0 Â· Ad service experiment

Run from the Torin directory in PowerShell with Git, Python 3.14, Docker Desktop in Linux container mode and Compose supporting !override. The test targets the real Demo Ad gRPC service directly. It exercises the core and observability Compose layers with seven services. The storefront, background load generator and Kafka are outside this experiment. The overlay keeps the Ad and telemetry ports on localhost, mounts a private flag directory and limits Collector receivers to the required signals. The host filesystem and Docker socket are unnecessary for this measurement.

## Prepare a clean machine

```powershell
git clone --depth 1 --branch 3.2.0 https://github.com/open-telemetry/opentelemetry-demo.git ../opentelemetry-demo
if ((git -C ../opentelemetry-demo rev-parse HEAD) -ne 'a099e92e31106ccd7466378655365bcafbfd5ccf') { throw 'Unexpected Demo revision' }
New-Item -ItemType Directory -Force lab/flags
Copy-Item ../opentelemetry-demo/src/flagd/demo.flagd.json lab/flags/
$env:PYTHONPATH = Join-Path $env:TEMP 'torin-p0-grpc'
python -m pip install --only-binary=:all: --target $env:PYTHONPATH grpcio==1.86.1
$env:DEMO_VERSION = '3.2.0'
$compose = @('compose','--parallel','1','-p','torin-p0','-f','../opentelemetry-demo/compose.yaml','-f','../opentelemetry-demo/compose.observability.yaml','-f','lab/compose.p0.yaml','-f','lab/images.lock.json')
docker @compose up -d --no-build --wait ad prometheus
```

Use the sibling names Torin and opentelemetry-demo for relative mounts. Docker reported 7.43 GiB of engine memory on the test host. The minimum was not measured. Use serial pulls on resource-constrained hosts. Loopback ports are 19555 for Ad gRPC, 19090 for Prometheus, 16686 and 16685 for Jaeger and 19200 for OpenSearch.

## Measurement protocol

Warm up once. Use 300 unary requests per window with empty protobuf AdRequest bodies and sampled W3C trace parents at a target of 10 calls/s. Wait at least 20 seconds for exports between phases. Check that the baseline and reset have zero errors, the active fault produces UNAVAILABLE, and all three windows have comparable request volume and duration. The pinned [Ad source](https://github.com/open-telemetry/opentelemetry-demo/blob/a099e92e31106ccd7466378655365bcafbfd5ccf/src/ad/src/main/java/oteldemo/AdService.java#L238) injects failures probabilistically. Reruns will have different error counts and trace IDs.

The operator enables adFailure only in lab/flags/demo.flagd.json, then manually restores the original file. Always restore the file if a run is interrupted. Capture backend evidence before shutting down because Jaeger uses memory storage. Each probe rerun replaces the corresponding local phase JSON.

## Observed run on 20 December 2026

The pinned checkout was clean after testing. The seven image digests are recorded in [images.lock.json](images.lock.json). The [evidence summary](run-2026-12-20/evidence.json) includes the actual metric selector, before/after counters, per-window example server span and matched log. Each phase file in the same directory contains every probe trace ID, timestamp and outcome.

| UTC start | Intervention | Calls | Client UNAVAILABLE | Prometheus error delta | OpenSearch failures | Example Jaeger gRPC code |
|---|---|---:|---:|---:|---:|---:|
| 13:45:37 | Healthy | 300 | 0 | 0 | 0 | 0 |
| 13:46:58 | adFailure on | 300 | 31 | 31 | 31 | 14 |
| 13:47:48 | Flag restored, flagd restarted | 300 | 29 | 29 | 29 | 14 |
| 13:48:47 | Delayed recheck | 300 | 41 | 41 | 41 | 14 |
| 13:50:30 | Ad restarted with flag off | 300 | 0 | 0 | 0 | 0 |

All windows lasted about 29.9 seconds. The verifier matched each probe to a log by trace ID and checked one representative server span per window against the log's span ID. It compared server counters at the start and 20 seconds after sending ended. The Prometheus metric derives from spans, so the independent client outcomes are important corroboration. The sampled parent IDs came from the probe, which does not export client spans.

Resetting the file and restarting flagd left the fault visible in two windows. The mounted file matched the original SHA-256 (0CB894E0DF03C8827F84DD9B4C6FAD2AB04F71090A051D6D01CBAC9C6BE84ACB). Recovery was verified after an additional Ad restart. The cause of the stale behavior remains unresolved. The first startup warmup had a transient error and an initial trial lacked Collector data because of host path validation. Both were excluded before the recorded baseline. The overlay now sets the inactive host receiver's root to the container root.

## Repeat the experiment

Use these steps after startup in a quiet lab. The verifier assumes no competing Ad traffic, no Collector restarts and at least 20 seconds of export time after each window. Run promptly while the backends retain the samples. The archived measurements stay in their dated folder.

~~~powershell
python lab/probe.py warmup
Start-Sleep -Seconds 25
python lab/probe.py healthy
Start-Sleep -Seconds 25

$flagPath = 'lab/flags/demo.flagd.json'
$flags = Get-Content -Raw $flagPath | ConvertFrom-Json
$flags.flags.adFailure.defaultVariant = 'on'
$flags | ConvertTo-Json -Depth 50 | Set-Content $flagPath -Encoding utf8
docker @compose restart flagd
Start-Sleep -Seconds 6
python lab/probe.py fault
Start-Sleep -Seconds 25
~~~

Manually restore the default and inspect the first two rechecks. The observed run used the Ad restart below after both rechecks still showed failures. If the first reset succeeds, record that outcome without the extra restart.

~~~powershell
Copy-Item ../opentelemetry-demo/src/flagd/demo.flagd.json lab/flags/ -Force
docker @compose restart flagd
Start-Sleep -Seconds 6
python lab/probe.py reset
Start-Sleep -Seconds 25
~~~

If errors persist, preserve the failed windows and retry under the original load.

~~~powershell
Copy-Item lab/reset.json lab/reset-early.json
python lab/probe.py reset
Start-Sleep -Seconds 25
~~~

If the delayed recheck also fails, restart Ad with the restored flag.

~~~powershell
Copy-Item lab/reset.json lab/reset-delayed.json
docker @compose restart ad
python lab/probe.py warmup
Start-Sleep -Seconds 25
python lab/probe.py reset
Start-Sleep -Seconds 25
~~~

Run `python lab/verify.py` to write fresh evidence. Keep optional reset files from the same run only. Use `docker @compose down` after exporting evidence to stop the project. The working flag file is generated from the [Apache-2.0 Demo fixture](https://github.com/open-telemetry/opentelemetry-demo/blob/3.2.0/LICENSE).
