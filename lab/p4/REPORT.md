# TORIN evaluation · P4

[Reproduce the experiment](../P4.md) · [Manifest](manifest.json) · [JSON](results/summary.json) · [Trial CSV](results/trials.csv) · [Raw evidence](results/raw)

## Live results

TORIN detected all four scored Ad failures and raised no incidents during the four controls. **Two resets verified, and two stayed inconclusive when the observer lost metrics.** The experiment demonstrates that the observer can withhold success after an applied command. It covers one target, one failure family and two onset delays on one Docker Desktop host.

| Trial | Errors before reset / 600 | Detection | Approval delay | Receipt to decision | Verified recovery from onset |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Restore 17](results/raw/20261222T183737161876Z-restore-17.json) | 72 | 31.943 s | 12.751 s | 99.811 s | 198.258 s |
| [Dropout 17](results/raw/20261222T184257032875Z-dropout-17.json) | 67 | 36.758 s | 16.420 s | 98.765 s | Inconclusive |
| [Restore 41](results/raw/20261222T184823473043Z-restore-41.json) | 62 | 36.823 s | 13.888 s | 103.569 s | 204.517 s |
| [Dropout 41](results/raw/20261222T185355774881Z-dropout-41.json) | 55 | 30.052 s | 21.616 s | 91.025 s | Inconclusive |

Eight completed trials and one aborted injection are preserved. Reported rates below use completed trials. Counting the aborted injection as unresolved gives two verified recoveries across five injections.

| Measure | Outcome |
| --- | --- |
| Detection | 4 TP, 0 FP, 0 FN, 4 TN. Precision 4/4, recall 4/4. Control FPR 0/4. Zero incidents over 119.623 healthy seconds, equivalent to 0 observed per healthy hour. Too little exposure to estimate a sustained rate. |
| Evidence | All 4 matched events have aligned metrics and joined logs and spans. All 24 recorded findings revalidated with event-scoped references, including 12 opposing votes on the alternative hypothesis. Zero unsupported findings under the deterministic checks. The spot check below covers one event. |
| Diagnosis | Joint service and mechanism top 1 and top 2 both 4/4. No abstentions, missing reports or incorrect ranked answers. All four events belong to the same known Ad class. |
| Recovery | Verified per attempted action 2/4, verified per scored injection 2/4. Ordinary 2/2 verified. Dropout 2/2 inconclusive. Two unresolved, zero failed, expired, rejected, blocked or unknown. All four outcomes matched the manifest. |
| Independent load | 256 errors in 2,400 held-fault calls, then 0 errors in 2,400 verification calls. Four of eight verification windows lacked metrics. Separate 300-call post-checks succeeded for all eight completed trials. |

| Seconds | n | Mean | p50 | p95 |
| --- | ---: | ---: | ---: | ---: |
| Injection to first delivery | 4 | 33.894 | 31.943 | 36.823 |
| Delivery to investigation | 4 | 2.907 | 2.431 | 4.571 |
| Proposal to approval | 4 | 16.169 | 13.888 | 21.616 |
| Receipt to any verification decision | 4 | 98.293 | 98.765 | 103.569 |
| Receipt to verified recovery | 2 | 101.690 | 99.811 | 103.569 |
| Injection to verified recovery | 2 | 201.387 | 198.258 | 204.517 |

## Reading a live trace

In [restore 17](results/raw/20261222T183737161876Z-restore-17.json) the host enabled `adFailure` at 18:39:04.253 UTC on 22 December 2026. The following timeline comes from the exported event and action records.

| UTC | Record | Observation |
| --- | --- | --- |
| 18:39:36.196 | Incident 4, event 11 | Alertmanager delivered AdHighErrorRate. |
| 18:39:40.767 | Investigation 4 | The deterministic ranker selected Ad unavailability. |
| 18:40:22 | Held fault | Windows 21 and 22 completed with 34 and 38 errors. No intervention had occurred. |
| 18:40:37.186 | Action 2, decision | The simulated approver accepted the exact plan revision after review. |
| 18:40:42.700 | Receipt | The isolated executor observed the expected healthy file digest. |
| 18:42:22.511 | Verification | Windows 25 and 26 met the independent checks. The earlier clean window began before the 15-second settling boundary. |

**Evidence spot check.** For event 11, the stored Prometheus range query ends at 1797964776. Its aligned sample at 1797964773 shows 10.04 calls/s, 6.77% errors and p95 3.84 ms. The first OpenSearch `GetAds Failed` row and the Jaeger response share trace `6c958c9a22b87996b4f4684fe08fe73d` and span `c495c961058c688d`. That span returned gRPC 14 in 1.37 ms. The low p95 and short span contradict the latency explanation. No downstream edge was present in that sample. One failed request cannot establish why every request failed. The lab schedule and direct flag observations supply the intervention context separately.

In [dropout 17](results/raw/20261222T184257032875Z-dropout-17.json), incident 5 led to action 3. The receipt recorded an applied change. The observer saw the flag off and 600 error-free calls in the two qualifying windows, but both Prometheus reads produced `ConnectError`. The decision stayed **inconclusive**. No recovery time is assigned.

## Controls and measurement rules

- The host alone owns the labels. Test seeds 17 and 41 set the post-warmup delay to 10 and 8 seconds. They do not control JVM fault randomness or synchronise scrapes. The experiment uses OpenTelemetry Demo 3.2.0 at `a099e92e31106ccd7466378655365bcafbfd5ccf`, P0 image digests and the existing P1 rules. Run IDs are UTC. Each JSON captures the checkout parent, local harness hashes and running image references. The experiments ran during uncommitted P4 work. The parent commit alone is insufficient to reproduce the harness.
- Each healthy and high-CPU control used 20 warmup calls, 300 scheduled calls and 300 post-check calls at 10/s. Ad CPU samples were 8.85% and 2.62% in healthy windows, 404.65% and 404.72% with the CPU flag. Both CPU trials logged worker startup. No Ad errors occurred. The observation interval includes the 30-second post-check for late alerts.
- Fault trials use the P3 observer for warmup and contiguous 300-call windows. Wait for a healthy window at 9–11 calls/s and require two consecutive complete fault windows before proposing. The last two full fault windows are within-run, no-intervention controls. They show persistence over the measured interval only. No long-term counterfactual or restart benefit is inferred.
- Injection time is the host’s completed file write. End time is the recorded executor receipt for a confirmed restore, or the host’s cleanup write. These boundaries bracket flag consumption. They are not timestamps of the first or last failed RPC. Latencies mix host and Docker UTC clocks. Clock skew was not separately calibrated.
- Match the first firing delivery per new P0 Ad incident to at most one injection with the expected alert between onset and the earlier of intervention or 90 seconds. The first eligible incident wins. Additional, wrong or late incidents through the post-check count as false positives. The runner rejects overlapping trials, counts controls with any incident once for control FPR, and uses healthy-only exposure for incidents/hour. Missing denominators yield JSON null. Percentiles use nearest rank. Very small samples make p95 the observed maximum for most measures.
- Score joint service and observed mechanism against `ad/GetAds unavailable`. An abstention receives no ranked credit. Rebuild evidence references, votes, order and gaps under the P2 validator and compare snapshots with the incident records. Treat unsupported claims or inconsistent event histories as replay failures. No numeric confidence calibration exists. Report all wrong ranked answers separately. The labels distinguish the symptom class from latency and downstream failure. They cannot establish a code-level cause.
- The verification baseline and the two post-receipt windows follow [P3 rules](../../app/verification.py). Wait 15 seconds, check continuity, 300 calls/window, traffic within 25% of baseline, flag off at both ends, no client or recorded errors, recent telemetry and p95 at most 500 ms. Approval delay starts at proposal creation. Execution-to-verification starts at the receipt. Unresolved actions stay in the denominator.
- The [aborted first attempt](results/raw/20261222T183438839794Z-restore-17.json) is retained with its [separate database export](results/notes/supplement-restore-17.json). The original harness accepted a healthy 7.64/s first window, then encountered HTTP 409 at proposal time. The final fault window ran at 1.309 times baseline, which fails P3's matched-load check. The HTTP body was not saved, so the exact server reason is unconfirmed. No action exists. Teardown removed the injected flag. The rerun waited for steady load. The aborted run is a harness failure, excluded from scored rates and retained in the release.

## Offline evaluation

All nine [counterfactuals](controls.py) passed. Healthy and total outage were classified as healthy and fault respectively. The unchanged fault after a simulated no-op failed verification. Probe error, low traffic, missing telemetry, stale samples and a missing window were inconclusive. The recorded P3 restore verified. These transformations use recorded P3 windows and have no live side effects.

The topology holdout adds three two-hop synthetic cases outside the P2 model comparison. The deterministic ranker selected inventory on a failing leaf, Ad on a benign branch and abstained on indistinguishable failing siblings. This checks generalisation to one additional hop under the existing policy. It is too small to estimate field accuracy.

### Saved P2 provider comparison

The paired [P2 record](../p2-comparison.json) contains six diagnostic labels and ten expected abstentions. Replay decodes the same saved probabilities and uses the same evidence and strict validation for both methods. No inference ran during P4. These cases are distinct from the live injections.

| Metric | Deterministic | Qwen2.5 0.5B Q4_K_M |
| --- | ---: | ---: |
| Correct including abstentions | 16/16 | 10/16 |
| Valid under the P2 contract | 16/16 | 8/16 |
| Valid and correct | 16/16 | 8/16 |
| Top 1 and top 2 on labeled diagnoses | 6/6 each | 0/6 each |
| Abstentions / missed diagnoses | 10 / 0 | 16 / 6 |
| Wrong ranked answers | 0 | 0 |
| Per-case p50 / p95 | 0.490 / 2.648 ms | 19.551 / 141.643 s |
| Total recorded time | 10.4 ms | 457.733 s |
| Input tokens / cached prefix tokens | 0 / 0 | 6,090 / 4,928 |

The model abstained on every case. P2 checks exact agreement with its own ranking, so validity favors the deterministic implementation. Ground-truth correctness is scored before that check. A correct abstention can still carry an incompatible ordering. This sample provides no reason to replace the deterministic decision baseline.

## Healthy resource comparison

[Profile](results/raw/profile-20261222T182341450844Z.json) with seven fixture containers first, then the same seven plus PostgreSQL, API, worker and Alertmanager. Both arms kept P1 recording and alert rules loaded. The profile used the prior P3 application image before the pure verifier extraction, with the same P1 services and policies. Each arm contains two 300-call blocks, excluding 20 warmup calls, with three Docker samples per block.

| Measure | Fixture | Enabled |
| --- | ---: | ---: |
| Calls/s, errors | 10.032, 0 | 10.032, 0 |
| Client p50 / p95 | 4.740 / 5.671 ms | 4.183 / 4.936 ms |
| Mean summed CPU, 100% per core | 12.05% | 25.06% |
| Mean summed process RSS | 1,808,669 KiB | 2,024,515 KiB |
| Writable layer growth | 1,216,512 B | 1,216,512 B |
| PostgreSQL database growth | absent | 0 B |

The short sample adds 13.01 CPU percentage points and roughly 211 MiB of summed RSS. Docker process RSS can count shared pages repeatedly. Layer measurements omit volumes. Database size is measured separately, excluding WAL. Fixed order, caches and host noise preclude attributing the lower observed p95 to TORIN. The scanner ran during some subsequent live trials, outside the resource profile.

Network counts use API access logs, separate from Docker’s rounded byte samples. With the API stopped there are zero API requests served. In the two separate enabled healthy controls, 22 health requests and zero webhooks were served over 119.623 seconds. CPU controls had 24 health requests and zero webhooks. Harness polling, evidence requests, SQL, flag evaluations and service scrapes are different traffic classes. These HTTP counts cover the API only.

The four fault trials recorded 8 webhook and 173 health requests. The other 654 API requests include harness polling, inspection and review. The worker completed five collection attempts across four firing events. Retries reuse complete sources, so an attempt count cannot determine an exact query count. PostgreSQL database growth across the four fault intervals totaled 106,496 bytes. This is allocated space, including session observations. It is not a per-incident storage forecast.
