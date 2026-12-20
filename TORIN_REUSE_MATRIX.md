# TORIN reuse matrix

Direct reuse means stock deployment or a pinned external checkout. Library integration means importing a released dependency through its public interface. Reference decisions authorize design study. No fork is justified by the current evidence.

| Component | Candidate Repository | Reuse Strategy | Required Changes | Licence | Decision |
|---|---|---|---|---|---|
| Microservice fixture and built-in faults | [OpenTelemetry Demo](https://github.com/open-telemetry/opentelemetry-demo) | DIRECT REUSE | Pin tag and images, add external Compose overlay and scenario driver, keep injector separate from investigation tools | Apache-2.0 | Adopt first |
| Telemetry ingestion | [OTel Collector](https://github.com/open-telemetry/opentelemetry-collector) and [Contrib](https://github.com/open-telemetry/opentelemetry-collector-contrib) | DIRECT REUSE | Use Demo's image and configured distribution. Add exporter configuration only when needed | Apache-2.0 | Adopt via Demo |
| Metrics and rule evaluation | [Prometheus](https://github.com/prometheus/prometheus) | DIRECT REUSE | Rule files and HTTP query adapter | Apache-2.0 | Adopt |
| Alert delivery | [Alertmanager](https://github.com/prometheus/alertmanager) | DIRECT REUSE | Internal receiver with webhook auth and retry-safe persistence | Apache-2.0 | Adopt |
| Trace storage and query | [Jaeger](https://github.com/jaegertracing/jaeger) | DIRECT REUSE | Confirm versioned query endpoint and storage retention | Apache-2.0 | Adopt |
| Log search | [OpenSearch](https://github.com/opensearch-project/OpenSearch) | DIRECT REUSE | Pin Demo image, add bounded incident-window query templates | Apache-2.0 | Adopt |
| Operator graphs | [Grafana OSS](https://github.com/grafana/grafana) | DIRECT REUSE | Stock external image and provisioned data sources. Review OpenSearch plugin independently if bundled | AGPL-3.0 OSS | Optional via Demo |
| Consolidated telemetry | [SigNoz](https://github.com/SigNoz/signoz) | NOT SUITABLE | Would replace the existing telemetry backend set and introduce ClickHouse and edition review | MIT Expat and enterprise carve-outs | Defer |
| Alternative metrics storage | [VictoriaMetrics](https://github.com/VictoriaMetrics/VictoriaMetrics) | NOT SUITABLE | Would require query parity checks and a rule/alert delivery choice | Apache-2.0 community, separate enterprise terms | Defer until scale warrants |
| SRE investigation workflow | [IncidentFox](https://github.com/incidentfox/incidentfox) | ARCHITECTURAL REFERENCE | Use ideas for streamed investigation and scoped context. No import of runtime or deployment code | Apache-2.0 core / BUSL-1.1 security | Study only |
| SRE approval and tool gateway | [Akmatori](https://github.com/akmatori/akmatori) | ARCHITECTURAL REFERENCE | Rebuild only the required roles, version-bound proposals and typed tools in TORIN | Apache-2.0 | Study first for approvals |
| Hypotheses and falsification | [IncidentForge project listing](https://devpost.com/software/incidentforge) | NOT SUITABLE | Establish repository provenance and licence before inspecting reuse | UNVERIFIED | Published concept only pending source |
| Additional SRE agent | [ITBench SRE Agent](https://github.com/itbench-hub/ITBench-SRE-Agent) | ARCHITECTURAL REFERENCE | Compare domain evidence and integration shape for future benchmarks. Archived standalone repository | Apache-2.0 project declaration | Study only |
| TCP dependency faults | [Toxiproxy](https://github.com/Shopify/toxiproxy) | DIRECT REUSE | Put lab client traffic through selected proxy and fence the control API | MIT | Optional second-stage fixture |
| Cluster fault scenarios and probes | [LitmusChaos](https://github.com/litmuschaos/litmus), [chaos-operator](https://github.com/litmuschaos/chaos-operator), [litmus-go](https://github.com/litmuschaos/litmus-go) | ARCHITECTURAL REFERENCE | Use probe/result patterns now. Run externally if later adding disposable Kubernetes scenarios | Apache-2.0 | Defer runtime |
| Cluster fault alternative | [Chaos Mesh](https://github.com/chaos-mesh/chaos-mesh) | ARCHITECTURAL REFERENCE | Compare CRDs, clean-up and RBAC against Litmus for a future cluster | Apache-2.0 | Defer runtime |
| Live SRE evaluation | [SREGym](https://github.com/SREGym/SREGym) | ARCHITECTURAL REFERENCE | Map case and oracle contracts to TORIN evaluation. Optional future isolated integration | MIT | Study oracle, defer runtime |
| Stage-specific evaluation | [AIOpsLab](https://github.com/microsoft/AIOpsLab) | ARCHITECTURAL REFERENCE | Use detection/localization/diagnosis/mitigation decomposition and outcome reporting | MIT | Study only |
| Offline trajectory evaluation | [Cloud-OpsBench](https://github.com/LLM4Ops/Cloud-OpsBench) | ARCHITECTURAL REFERENCE | Borrow evaluation concepts, define Compose-native snapshots and evidence milestones | MIT repo, MIT declared dataset | Study only |
| API and validation | [FastAPI](https://github.com/fastapi/fastapi), [Pydantic](https://github.com/pydantic/pydantic) | LIBRARY INTEGRATION | Build incident and approval contracts | MIT | Adopt |
| Operational state | [PostgreSQL](https://github.com/postgres/postgres), [psycopg](https://github.com/psycopg/psycopg), [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy), [Alembic](https://github.com/sqlalchemy/alembic) | DIRECT REUSE / LIBRARY INTEGRATION | Stock DB, unmodified driver and migrations for TORIN state. Use psycopg pure-Python install initially | PostgreSQL License, LGPL-3.0, MIT, MIT respectively | Adopt |
| Incident control plane | TORIN | ORIGINAL IMPLEMENTATION | Evidence, correlation, ranking, approval/policy, recovery, verification and benchmark harness | TORIN licence to select before distribution | Build |

See the [audit licence analysis](TORIN_ARCHITECTURE_AUDIT.md#licence-and-distribution) for obligations by reuse mode.
