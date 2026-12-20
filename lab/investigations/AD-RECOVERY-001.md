# AD-RECOVERY-001 · Ad errors persisted after the flag reset

**Confirmed in replay, with high confidence for the original P0 incident.** The Java flagd provider continued serving `adFailure=true` from its cache after the server switched to false. In the manual reset replay, all 300 cached evaluations disagreed with the server and 35 calls failed. The uncached process agreed with every server answer and had zero failures. The original P0 run lacks per-request flag evaluations, so its exact event sequence remains inferential. [Paired experiment](AD-RECOVERY-001/README.md) · [Results](AD-RECOVERY-001/comparison.json)

## Original P0 observations

The initial investigation used the original 2026-12-20 P0 files, retained Docker logs and Jaeger traces. The follow-up used separate Ad and flagd containers and a private flag directory. Each original window sent 300 empty GetAds requests at a target of 10/s over about 30 seconds. Warmup is excluded. Times below are UTC.

| Window start | Intervention | Client UNAVAILABLE | Prometheus server error delta | OpenSearch failure logs |
|---|---|---:|---:|---:|
| 13:45:37 | Healthy | 0 | 0 | 0 |
| 13:46:58 | Fault enabled | 31 | 31 | 31 |
| 13:47:48 | Original file restored, flagd restarted | 29 | 29 | 29 |
| 13:48:47 | Delayed recheck | 41 | 41 | 41 |
| 13:50:30 | Ad restarted with flag off | 0 | 0 | 0 |

The two checks after restoring the file produced 70 errors in 600 requests (11.7%). That frequency is consistent with the handler's randomized failure path. It cannot identify where the true value came from. The last failed request began at 13:49:17.090, about 96 seconds after flagd resumed listening. A brief outage confined to the server restart cannot explain that timing. [P0 evidence](../run-2026-12-20/evidence.json) · [Delayed requests](../run-2026-12-20/reset-delayed.json) · [Run protocol and file checksum](../README.md)

## Source and flag lifecycle

The inspected sibling checkout was at Demo 3.2.0, commit `a099e92e31106ccd7466378655365bcafbfd5ccf`. The [image lock](../images.lock.json) records Ad and flagd digests. Retained flagd startup logs identify v0.19.0, build `11037220611eab982261d2348b13147b4450b562`.

1. The upstream flag is enabled, with Boolean variants on=true and off=false. Its default variant is off. The [lab overlay](../compose.p0.yaml) maps a private host directory to `/etc/flagd` read-only for the container. The host can change its contents. The server watches `demo.flagd.json`. A file hash demonstrates file contents at inspection time. Actual flag evaluation is a separate observable. [Definition](https://github.com/open-telemetry/opentelemetry-demo/blob/a099e92e31106ccd7466378655365bcafbfd5ccf/src/flagd/demo.flagd.json#L3-L11) · [Server command](https://github.com/open-telemetry/opentelemetry-demo/blob/a099e92e31106ccd7466378655365bcafbfd5ccf/compose.yaml#L708-L732)
2. At startup Ad constructs a FlagdProvider with global telemetry enabled and registers it with OpenFeature. The handler retains a static client. Each request creates an evaluation context, optionally populated from baggage. P0 supplies a trace parent only. The locked dependencies are Java flagd provider 0.15.0 and OpenFeature SDK 1.23.0. Runtime inspection found FLAGD_HOST=flagd and FLAGD_PORT=8013 with no FLAGD cache, resolver or grace override. [Startup and client](https://github.com/open-telemetry/opentelemetry-demo/blob/a099e92e31106ccd7466378655365bcafbfd5ccf/src/ad/src/main/java/oteldemo/AdService.java#L113-L168) · [Dependency lock](https://github.com/open-telemetry/opentelemetry-demo/blob/a099e92e31106ccd7466378655365bcafbfd5ccf/src/ad/gradle.lockfile#L28-L31) · [Probe](../probe.py)
3. For each GetAds request reaching line 238, the service evaluates `getBooleanValue(AD_FAILURE, false, evaluationContext)`. A true result enables a one-in-ten random draw. A hit throws gRPC UNAVAILABLE. The catch block adds an Error event, marks the span ERROR, logs a warning and calls the response observer's error method. The handler stores no persistent failure latch. Its request counter increments before injection, so count alone cannot establish success. [Handler lines 188–269](https://github.com/open-telemetry/opentelemetry-demo/blob/a099e92e31106ccd7466378655365bcafbfd5ccf/src/ad/src/main/java/oteldemo/AdService.java#L188-L269)

**Dynamic observation is supported.** The same Ad instance changed from zero errors to injecting errors. Each evaluation can use a provider cache. Restarting Ad is unnecessary for the normal configuration-change path. Both P0 flag transitions included flagd restarts, so the run did not isolate file watching alone.

## Why a reconnect can preserve an old value

Source references below use the exact [Maven Central Java flagd 0.15.0 source archive](https://repo.maven.apache.org/maven2/dev/openfeature/contrib/providers/flagd/0.15.0/flagd-0.15.0-sources.jar), under `dev/openfeature/contrib/providers/flagd/`. These are source-level possibilities. The original run lacks provider debug events.

| Source | Relevant behavior |
|---|---|
| Config.java lines 13–23 and 77–78, FlagdOptions.java lines 81–88 and 124–129, FlagdProvider.java lines 80–87 | Default RPC resolution, LRU cache, 1,000 entries and 10-second retry grace. |
| resolver/rpc/RpcResolver.java lines 225–230 and 270–295, resolver/rpc/cache/Cache.java | A hit returns the key's cached evaluation with reason CACHED. Only STATIC results qualify for insertion. The flag definition is unconditional, making STATIC plausible. No recorded evaluation reason confirms it. |
| RpcResolver.java lines 351–422 and 438–466 | Stream completion/error prompts reconnection. A configuration-change message removes named keys. Despite the nearby comment, the ready handler only forwards PROVIDER_READY. |
| FlagdProvider.java lines 210–283 and RpcResolver.java lines 155–157, 471–478 | A nonfatal interruption can first emit STALE. The delayed error task calls the resolver's cache clear if the error persists. Readiness cancels that task. The grace period is a disconnect timer, not a per-entry expiry. |

If the old process cached true, missed the reset notification and regained readiness within the grace period, the old result could survive both rechecks. Restarting the JVM creates a fresh client/provider and discards process-local state. A new provider could fetch false or initially fall back to false. Successful requests alone cannot distinguish those cases.

## Runtime and telemetry evidence

- Docker's retained flagd logs show a WRITE at 13:46:41.187 before fault activation and file sync startup at 13:46:52.247. Around reset they show shutdown at 13:47:40.451, sync startup at 13:47:41.413 and the resolver listening at 13:47:41.415. I found no corresponding reset WRITE in the retained filepath messages. The roughly one-second server interruption fits a fast reconnect. The timestamps do not measure the Java stream outage or prove event delivery.
- The P0 operator compared the restored host and mounted files against the pinned original. All matched. Docker inspection dates the current Ad process start to 13:49:51.434. Retained Jaeger examples for healthy, fault and both failed checks report service instance `c6c9ba2c-430b-4bbd-bccf-a30043ee7454`. The recovered example reports `cfe8c5e5-de2a-42a5-8d3d-5c02b5310b3d`. Flagd's start time remained 13:47:40.909. The restart changed the JVM, connections and provider together.
- I re-read all 101 failed trace IDs from the archived request lists through Jaeger's local `/jaeger/ui/api/v3/traces/{traceId}` endpoint. Each contained a GetAds server span on the original instance with gRPC code 14, span status 2 (ERROR) and an Error event. The healthy and recovered sample spans had gRPC code 0. The retained example spans lacked explicit flag evaluation details. One delayed error is trace `b7c02e6392dc41338d7fb5eaf4a8fbe8`, span `951125e13025e388`, matched to a GetAds failure warning. [Archived example spans and logs](../run-2026-12-20/evidence.json)
- The archive records 300 matched log IDs per window. The Prometheus selector uses `traces_span_metrics_calls_total` filtered to Ad server GetAds spans. These counters derive from traces. Client outcomes and matched application warnings independently corroborate the server failures. The original archive contains selected spans. The expanded 101-trace check and lifecycle times above are observations from retained local services, which can expire. [Verifier](../verify.py) · [Collector overlay](../collector.yaml)

## Falsification experiment and confirmed findings

On 20 December 2026, two fresh Ad processes ran side by side using the same pinned image. One used the default LRU cache and one used `FLAGD_CACHE=disabled`. Both shared one isolated flagd. A read-only OpenFeature hook recorded the actual value, evaluation reason and trace ID. Every sample paired a direct ResolveBoolean read with one GetAds call per process. Both JVMs remained up through all 11 windows. [Observer](AD-RECOVERY-001/Observe.java) · [Probe](AD-RECOVERY-001/measure.py) · [Process identities](AD-RECOVERY-001/containers-final.txt)

Each row below summarizes 300 paired samples. Error counts are gRPC UNAVAILABLE responses. The detailed report includes all activation and baseline windows. [Full run table](AD-RECOVERY-001/README.md#measurements)

| Control or replay | Direct flagd | LRU value | LRU errors | Uncached value | Uncached errors |
|---|---|---|---:|---|---:|
| Live reset with flagd running | false | false | 0 | false | 0 |
| Off-write during short interruption | false | true | 36 | false | 0 |
| Delayed recheck | false | true | 40 | false | 0 |
| Off-write during long interruption | false | false | 0 | false | 0 |
| Immediate restart during activation | true | false | 0 | true | 32 |
| P0 file copy and immediate restart | false | true | 35 | false | 0 |

**Short reconnect.** The LRU provider reported STALE at 15:11:03.165 and READY at 15:11:08.216. It emitted neither ERROR nor an adFailure change notification in between. All 600 LRU evaluations across the initial and delayed checks returned true with reason CACHED. Direct flagd and uncached Ad returned false throughout. [LRU events](AD-RECOVERY-001/lru.log) · [Uncached events](AD-RECOVERY-001/disabled.log)

**Controls.** A live write generated a key-change event and the next LRU evaluation fetched false. During the long interruption, the LRU provider entered ERROR after 10 seconds, then READY about nine seconds later. Its first subsequent evaluation returned false STATIC, followed by 299 false CACHED evaluations. Both controls eliminated errors without restarting Ad. The activation test also showed the inverse failure, where cached false masked a true server answer. [Server events](AD-RECOVERY-001/flags.log) · [Long interruption](AD-RECOVERY-001/20261220T151402Z-long-off/requests.jsonl)

**Original sequence replay.** After a paced activation, copying back the original file and immediately restarting flagd reproduced the failure. The LRU provider returned to READY in 5.02 seconds. It served true CACHED for all 300 calls, despite 300 direct false STATIC answers. The application-visible event sequence and the pinned source explain how READY can cancel the delayed cache clear while the old entry remains valid to the client. [Replay requests](AD-RECOVERY-001/20261220T151641Z-copy-reset/requests.jsonl)

## Evidence strength and alternatives

The uncached arm matched all 3,300 direct responses. The LRU arm disagreed 1,200 times, always with reason CACHED. The 900 stale true evaluations produced 111 errors. All 6,600 measured Ad calls matched application logs by trace ID. Prometheus server counter deltas matched the client counts in each arm-window, and one Jaeger server span per arm-window corroborated the result. [Comparison method](AD-RECOVERY-001/compare.py) · [Summary](AD-RECOVERY-001/comparison.json)

The direct false answers and simultaneous uncached results rule out flagd continuing to serve true as the explanation for the reproduced reset failure. A transport-only explanation also fails to account for the cached true evaluations and the handler's error signature. The observation point was the OpenFeature client. The evidence cannot distinguish a notification never generated from one lost before reaching that client.

## Final conclusion

**Stale Java provider cache state caused the reproduced failure.** A short reconnect restored provider readiness while leaving the old value in use. The original P0 symptoms, restart timing and matching manual replay support the same diagnosis with high confidence. The new runs demonstrate why a restored file and a READY event alone cannot establish recovery. The effective flag value and request outcomes provide the decisive checks.
