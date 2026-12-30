# TORIN

TORIN is a local reliability lab for investigating service failures and testing narrowly scoped, approval-gated recovery. The OpenTelemetry Demo 3.2.0 experiment restores the private Ad fault flag. A [disposable Minikube experiment](lab/cluster/RECOVERY.md) ends one approved Chaos Mesh injection.

**[Read the P4 evaluation](lab/p4/REPORT.md)** · [Run the live demo](lab/P4.md#run-the-live-demonstration) · [Inspect the trial data](lab/p4/results/trials.csv) · [Review third-party inventory](THIRD_PARTY_NOTICES.md)

## What counts as recovery?

The executor can confirm a file change. Only a separate observer can confirm sustained service health. These two runs used the same traffic profile and seed.

| Trial | Before intervention | Executor | Independent follow-up | Verdict |
| --- | ---: | --- | --- | --- |
| [Ordinary reset](lab/p4/results/raw/20261222T183737161876Z-restore-17.json) | 72 errors / 600 calls | Applied | 0 errors / 600 calls, fresh metrics | **Verified** |
| [Metrics dropout](lab/p4/results/raw/20261222T184257032875Z-dropout-17.json) | 67 errors / 600 calls | Applied | 0 errors / 600 calls, metrics unavailable | **Inconclusive** |

The dropout affects only the test observer’s Prometheus reads. The service, alerting path and telemetry backends stay live. The [full report](lab/p4/REPORT.md) includes both seeds, healthy and high-CPU controls, the aborted attempt, the offline model comparison and resource costs.

## Replay locally

Use PowerShell 7 and Python 3.12 or newer. The saved evidence supports offline replay without Docker, PostgreSQL, model weights or credentials.

```powershell
python -m venv .venv
$py = '.venv/Scripts/python.exe'
& $py -m pip install httpx==0.28.1 pydantic==2.12.5
& $py lab/p4/replay.py --check
& $py tests/test_p4.py
```

For live runs, [prepare P0](lab/README.md#prepare-a-clean-machine), start the [combined lab](lab/P1.md#run-locally), then follow the [two-terminal runbook](lab/P4.md). Use an isolated development host. The incident reader is unauthenticated on loopback. Local test roles share a host. The lab does not establish production access controls or end-to-end storefront recovery.

## How the pieces fit

```mermaid
flowchart LR
    Ad[Demo Ad service] --> C[OTel Collector]
    C --> P[Prometheus]
    C --> J[Jaeger]
    C --> L[OpenSearch]
    P --> AM[Alertmanager] --> API[Incident API]
    API <--> DB[(PostgreSQL)]
    W[Investigation worker] <--> DB
    W --> P & J & L
    Human[Lab approver] --> API
    DB --> E[One-shot executor]
    E -->|receipt| DB
    E -->|private flag file| F[flagd]
    Ad --> F
    O[Independent observer] --> Ad & F & P
    O -->|measurements and verdict| DB
```

The worker correlates evidence by event and trace identifiers and ranks explanations deterministically. The API records a revision-bound proposal and decision. A separate operator command runs the executor. The API and worker lack fixture write access. A saved Qwen comparison stays outside this decision path.

| Stage | Where to look |
| --- | --- |
| P0 · Fixture and telemetry | [Baseline experiment](lab/README.md), [Ad recovery investigation](lab/investigations/AD-RECOVERY-001.md) |
| P1 · Detection and persistence | [Alertmanager, API, evidence and PostgreSQL](lab/P1.md) |
| P2 · Diagnosis | [Investigation and validation](lab/P2.md), [paired model comparison](lab/P2-comparison.md) |
| P3 · Recovery | [Approval, isolation, idempotency and verification](lab/P3.md) |
| P4 · Evaluation | [Runbook](lab/P4.md), [results](lab/p4/REPORT.md), [replay](lab/p4/replay.py) |

[Architecture](TORIN_ARCHITECTURE.md) · [Audit](TORIN_ARCHITECTURE_AUDIT.md) · [Reuse decisions](TORIN_REUSE_MATRIX.md) · [Risk register](TORIN_RISK_REGISTER.md) · [Roadmap](TORIN_DEVELOPMENT_ROADMAP.md)
