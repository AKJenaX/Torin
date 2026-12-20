# AD-RECOVERY-001 · Paired cache falsification experiment

**20 December 2026 UTC — stale Java provider cache reproduced.** The manual P0 restore sequence left all 300 cached evaluations at true after flagd returned false. The uncached Ad process evaluated false on all 300 paired calls. Only the cached process continued to inject failures (35/300). The original P0 incident is now explained with high confidence. Its exact provider events remain unobserved. [Original investigation](../AD-RECOVERY-001.md) · [Machine-readable results](comparison.json)

## Measurements

Each row represents 300 direct flagd evaluations and 300 GetAds calls per arm at 10/s per process. The UTC start and phase form each directory's run ID. Direct results and hook values were constant throughout each window. The two error columns count gRPC UNAVAILABLE responses.

| UTC start / phase | Direct flagd | LRU Ad value | LRU errors | Uncached Ad value | Uncached errors |
|---|---|---|---:|---|---:|
| 15:08:04 baseline | false | false | 0 | false | 0 |
| 15:08:52 live-on | true | true | 33 | true | 28 |
| 15:09:38 live-off | false | false | 0 | false | 0 |
| 15:10:23 short-on | true | true | 40 | true | 30 |
| 15:11:11 short-off | false | **true** | 36 | false | 0 |
| 15:12:12 short-delayed | false | **true** | 40 | false | 0 |
| 15:12:57 long-on | true | true | 35 | true | 30 |
| 15:14:02 long-off | false | false | 0 | false | 0 |
| 15:14:51 replay-on | true | **false** | 0 | true | 32 |
| 15:15:51 paced-on | true | true | 28 | true | 22 |
| 15:16:41 copy-reset | false | **true** | 35 | false | 0 |

The uncached arm matched all 3,300 direct answers with reason STATIC. The LRU arm disagreed 1,200 times, always with reason CACHED. This includes 900 stale true evaluations with 111 injected errors, and 300 stale false evaluations that masked activation. The randomized injection branch makes the observed evaluation value more informative than the error count.

## Mechanism and controls

- **Live writes.** Both providers reported CONFIGURATION_CHANGED for adFailure. After disabling the flag, the LRU arm fetched one false STATIC result and served 299 false CACHED results. Both processes remained running.
- **Short disconnect.** With true already cached, the operator stopped the test flagd, changed the file to off and started it again. The LRU observer recorded STALE at 15:11:03.165 and READY at 15:11:08.216, about 5.05 seconds apart. No intervening ERROR or key-change event appeared. All 600 LRU evaluations across the next two windows were true CACHED. [Initial samples](20261220T151111Z-short-off/requests.jsonl) · [Delayed samples](20261220T151212Z-short-delayed/requests.jsonl)
- **Long disconnect.** A live on-write primed the arms again. The operator repeated the offline off-write with an extra 16-second wait. The LRU provider emitted STALE at 15:13:37.607, ERROR at 15:13:47.609 and READY at 15:13:56.656. The next window had one false STATIC result and 299 false CACHED results. Both arms had zero errors. [Long interruption](20261220T151402Z-long-off/requests.jsonl)
- **Timing and direction.** Writing on and immediately restarting flagd left the LRU arm at false CACHED. A live off-write followed three seconds later by an on-write, then a nine-second delay before restart, produced change notifications and agreement on true. This checks whether stale state can also mask an enabled fault.
- **Manual P0 replay.** The operator used Copy-Item to restore the pinned flag file and immediately restarted only test flagd. The restored SHA-256 was `0CB894E0DF03C8827F84DD9B4C6FAD2AB04F71090A051D6D01CBAC9C6BE84ACB`, matching P0. LRU went STALE at 15:16:33.650 and READY at 15:16:38.667 with no observed change event or ERROR. All 300 evaluations returned true CACHED while the server and uncached arm returned false STATIC. [Paired replay](20261220T151641Z-copy-reset/requests.jsonl) · [LRU events](lru.log) · [Uncached events](disabled.log) · [Server events](flags.log)

These results establish that cached true caused the reproduced Ad injection to persist. The provider source explains why a fast READY can cancel the delayed clear while a missed key-change leaves the cached entry intact. The observations establish the absence of an application-visible change notification during those reconnects. They cannot locate where that notification was lost or establish that every restart will behave this way. The historical P0 run lacked the paired hook and direct reads. [Source analysis and locked provider references](../AD-RECOVERY-001.md)

## Setup and evidence boundaries

Used the [pinned images](../../images.lock.json) and separate working flag copy. Two new Ad JVMs shared one new flagd v0.19.0 on the Demo network, with names ar001-lru, ar001-disabled and ar001-flags. The same Ad processes stayed up across all controls. Only the test flagd was interrupted. The original seven P0 services stayed running. [Container IDs before final replay](containers.txt) · [Final IDs](containers-final.txt)

The diagnostic launcher [Observe.java](Observe.java) was compiled with javac --release 17 against the pinned Ad image's SDK 1.23.0 and OpenTelemetry API/context 1.68.0 jars. The read-only class mount was /observe. The Java entry point was `java -cp '/observe:build/install/opentelemetry-demo-ad/lib/*' Observe` in the original working directory with the image's telemetry agent, Demo otel-config.yml and existing Collector. It registers an OpenFeature after-hook and event listeners before calling AdService.main. Each process had FLAGD_HOST=ar001-flags, FLAGD_PORT=8013 and FLAGD_CACHE=lru or disabled. Distinct service names isolate telemetry. Neither image was rebuilt.

[measure.py](measure.py) issued one Connect JSON ResolveBoolean call for adFailure with empty context to loopback 18013 immediately before each pair of asynchronous GetAds calls on 19556 and 19557. Only traceparent was supplied. The three initial readiness calls per arm are excluded. Each requests.jsonl file retains direct responses, timestamps, client statuses and trace IDs. All injections were manual lab operations. The test used shared backends and paired requests to minimize timing differences. The measured windows began after reconnect, so they do not characterize behavior during downtime.

[compare.py](compare.py) joined 6,600 request IDs to hook output and OpenSearch application logs, confirmed server metric deltas against client error totals for all 22 arm-windows and checked a representative Jaeger span and matching log per arm-window. Each window spanned about 29.9 seconds. The comparison uses the live telemetry stores and should run before retention expires. The JSON summary and filtered observer logs retain the results for offline inspection. The three diagnostic containers were removed after verification.
