# TORIN architecture

## Scope and boundaries

TORIN is a Docker Compose reliability lab and an independently deployable incident control plane. Astronomy Shop runs as a pinned external fixture. Use the upstream observability profile and a small TORIN overlay for internal connectivity, alert rules and persistence as needed. One Python codebase runs as a FastAPI process and a durable worker, backed by PostgreSQL. The optional executor holds lab-only write credentials and has a narrow action interface. Start with a deterministic investigator. Add one model provider through a structured-output adapter after the telemetry baseline works.

```mermaid
flowchart LR
  Load[Demo load generator] --> Shop[Astronomy Shop]
  Fixture[Isolated scenario harness] --> Shop
  Shop -->|OTLP| OTel[OTel Collector]
  OTel -->|metrics pipeline| Prom[Prometheus]
  OTel -->|traces| J[Jaeger]
  OTel -->|logs pipeline| O[OpenSearch]
  Prom -->|rules and alerts| AM[Alertmanager]
  AM -->|webhook| API[FastAPI and incident UI]
  Human[Operator] -->|review and approve| API
  API --> PG[(PostgreSQL)]
  Worker[TORIN worker] <-->|jobs and evidence| PG
  Worker -->|bounded read| Prom
  Worker -->|bounded read| J
  Worker -->|bounded read| O
  Worker -->|redacted context| Model[Optional model API]
  Worker -->|approved action ID| Exec[Lab executor]
  Exec -->|allowlisted intervention| Shop
  Fixture -->|ground truth and scoring| Eval[Offline evaluator]
  PG -->|sanitized run export| Eval
```

## Responsibilities by layer

| Layer | Technology and reuse | Original work, data flow and trade-off |
|---|---|---|
| Service environment | OpenTelemetry Demo, Docker Compose, load generator, flagd | Pin upstream independently. The harness controls scenario start, reset and workload. Start with a controlled load profile and isolate fixture labels and controls from the investigator. |
| Telemetry collection | Demo’s Collector distribution and configuration, OpenTelemetry SDKs | Reuse signal pipelines. Confirm pinned exporters, OTLP transports, service attributes, sample rates and propagation. Use a TORIN overlay for lab tags only where needed. |
| Observability and storage | Prometheus, Jaeger, OpenSearch, stock Grafana as optional operator UI | Metrics remain in the TSDB, traces in Jaeger’s configured backend, logs in OpenSearch. TORIN owns bounded evidence snapshots and source references. Set retention and disk budgets. Check whether the selected Jaeger demo storage is ephemeral. |
| Detection | Prometheus recording/alerting rules and Alertmanager | Write initial service-level error-rate and latency rules with traffic floors and sustained windows. Add a webhook inbox and detection audit. Treat no data as a distinct condition. |
| Correlation | Python and PostgreSQL | Normalize UTC windows and service identities, derive observed edges from spans, correlate log trace IDs and time windows, version topology and attach deployment metadata where available. Fall back explicitly when joins lack IDs. |
| Investigation | Python workflow and optional model SDK | Collect deterministic evidence first, ask for structured hypotheses or bounded template queries, validate outputs and persist model version, prompt version and status. Cap calls, result size, tokens and wall time. |
| Root-cause assessment | Typed hypothesis/evidence records in PostgreSQL | Rank by temporal order, topology, mechanism fit and independent corroboration, with penalties for contradictions and missingness. Preserve competing explanations. Start with an ordinal score and calibrate only with held-out labeled cases. |
| Decision and policy | Python policy evaluation, FastAPI and PostgreSQL | Enforce roles, target scope, action templates, expiry, expected state and blast radius. Store approvals against immutable action versions. |
| Recovery | Dedicated lab executor and a narrow Compose or fixture-control adapter | Execute one registered operation at a time per target. Keep credentials outside the investigation worker. Capture pre-state, receipt and post-state. Restore known configuration for the first blocker scenario. |
| Verification | Prometheus + synthetic transactions, read-only Python worker | Compare matched load windows and expected revision/state. Confirm sustained improvement and dependency guardrails. Emit verified, failed or inconclusive with evidence and reopen on regression. |
| API and dashboard | FastAPI, Pydantic, server-rendered incident pages | Provide timeline, evidence drill-down, alternative hypotheses, approval and outcome. Grafana remains useful for raw telemetry navigation. |
| Audit and evaluation | PostgreSQL plus sanitized run exports and pytest/Compose harness | Preserve transitions, job attempts, actions and verification history. Evaluate replay and live cases independently. Trade a small local DB for explicit transaction boundaries and operational simplicity. |

## Interfaces and key data

- `POST /v1/alerts/alertmanager` accepts authenticated internal webhooks. Persist the payload and dedupe receipt transactionally before responding. Use source, environment, alert fingerprint, start time and status for event identity. Handle batches, duplicate deliveries and out-of-order resolved events. Correlation creates or attaches to the current incident, while a new firing cycle can create a new record.
- `GET /v1/incidents/{id}` and associated timeline, evidence and investigation endpoints serve redacted records. `POST /v1/incidents/{id}/investigations` starts a new versioned run. `POST /v1/actions/{id}/approvals` and `/rejections` record authorized decisions. Command requests carry an idempotency key and expected resource version. Return an accepted response only after durable persistence and a conflict on stale state.
- Prometheus queries use fixed PromQL templates and the v1 HTTP range API. Jaeger uses its documented v3 query gRPC contract if enabled at the selected version. OpenSearch uses _search against the selected logs index pattern with field projections and size/range caps. Each adapter reports complete, partial, unavailable or empty results. Validate real label mappings, histogram boundaries and trace-to-log joins at the first milestone. [Prometheus API](https://prometheus.io/docs/prometheus/latest/querying/api/) · [Jaeger APIs](https://www.jaegertracing.io/docs/2.23/architecture/apis/) · [OpenSearch Query DSL](https://docs.opensearch.org/latest/query-dsl/)
- PostgreSQL owns alert inbox, incidents and incident events, service edges, investigation runs and tool calls, evidence and hypothesis links, action proposals/approvals, execution attempts, verification results and an append-only application audit trail. Retain normalized excerpts, redaction markers, query identifiers and retrieval timestamps. Use indexes on incident, state and time, and unique keys for idempotency and active target actions. Evidence links are stable even after original telemetry expires, subject to configured data retention.
- Use a small PostgreSQL job table claimed with row locking and a renewable lease. Make state transitions and enqueueing atomic. Fence stale worker completions. A failed read can retry with backoff. For a timed-out mutation, reconcile observed target state using a stable action identity before any repeat. Surface outcome unknown when reconciliation is inconclusive. Track verification separately from execution success.

## Incident and approval lifecycle

Alert → incident opened → evidence collected → hypotheses ranked or insufficient evidence → optional action proposed → approved or rejected/expired → execution recorded → verified, failed or inconclusive. Alert resolution, action completion and incident closure are separate events. Every material hypothesis names a service and mechanism, cites persisted supporting evidence, records counterevidence and lists outstanding checks. Evidence includes environment, query window, origin, relevant fields, retrieval status and scope. A link checker establishes provenance. Mechanism fit still requires deterministic checks or operator judgment.

Proposals bind target, intended revision/state, parameters, preconditions, expiry and verification plan. The approver sees exact scope, evidence and expected impact. Changes require a new proposal. Enforce execution authorization again when claiming the action. Serialize by target and cap blast radius per run. The executor accepts only registered action IDs and typed arguments. Avoid an arbitrary shell or Docker socket in TORIN's API and investigator. If using Docker Engine for a later restart action, keep the privileged daemon behind a constrained host-side executor or an isolated lab daemon. Prefer human-led escalation on verification failure.

Verification checks service functionality with a synthetic request and SLO recovery under sufficient traffic after a settling window. Check both the target and a dependent service, compare to matched baseline and pre-action windows, and require sustained improvement. Broken instrumentation, an empty sample window, workload reduction or stale data yields inconclusive. Record the outcome even when a fallback operator action is needed.

## Implementation decisions

Use Python 3.12 initially, FastAPI, Pydantic, SQLAlchemy/Alembic, psycopg, PostgreSQL, HTTPX and a Jaeger gRPC client. Use a provider SDK only when the AI stage begins. An independent lab harness owns fault scheduling, reference labels and cleanup. A small renderable UI is sufficient for the first demo. Revisit Kubernetes and richer fault suites when the evaluation warrants live cluster orchestration. Introduce a broker or external orchestrator only after a workload requires one.

See [audit](TORIN_ARCHITECTURE_AUDIT.md), [reuse decisions](TORIN_REUSE_MATRIX.md), [roadmap](TORIN_DEVELOPMENT_ROADMAP.md) and [risk register](TORIN_RISK_REGISTER.md).
