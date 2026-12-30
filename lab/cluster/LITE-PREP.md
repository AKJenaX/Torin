# SREGym-Lite preparation and offline replay

Scope is limited to `internal_traffic_policy_local_astronomy_shop` at `5fd8814c49042c8635bb5f908706bd44cf30e203`. This handoff prepares source and Python dependencies on a future dedicated host. It contains no cloud API calls, cluster creation, runner, credential files or recovery executor.

## Local checks

From the TORIN root or an extracted handoff with Python 3.12+ run

```sh
python3 tests/test_lite_adapter.py
python3 lab/cluster/lite_adapter.py lab/cluster/fixtures/lite-routing.json
python3 tests/test_lite.py
```

The first two commands need only the standard library. The last suite checks the recorded routing cases and skips the upstream comparison when the optional sparse checkout is absent. See [the original screen](LITE.md) for the source replay. A positive transcript prints `both_pass`, `clean: true` and `live_credit: false`. Exit zero means the synthetic gates passed. The supplied fixture is fictional. Its claims, timestamps and upstream result are test inputs.

For a portable handoff, use an unused archive path and these explicit paths from the repo root. Keep LF line endings in the shell script. Compare the archive SHA-256 before extracting into an empty directory on the target. Do not copy local runtime storage or the repository's working directory.

```sh
tar -czf lite-prep.tar.gz lab/cluster/LITE-PREP.md lab/cluster/lite_host.py lab/cluster/prepare-lite.sh lab/cluster/lite.py lab/cluster/oracle.py lab/cluster/readiness.py lab/cluster/lite_adapter.py lab/cluster/fixtures/lite-routing.json lab/cluster/lite-screen.json app/verification.py tests/test_lite.py tests/test_lite_adapter.py lab/cluster/LITE.md
sha256sum lite-prep.tar.gz
```

## Future host preparation only

1. Use a fresh, disposable Linux machine. A practical target is 16 vCPUs, 32 GB memory and 200 GB storage. Check available space after OS installation. The existing conservative TORIN screen checks 8 Docker CPUs, 16 GB Docker memory and 100 GB free. The new screen checks the Docker data filesystem as well. Free space on a shared filesystem counts once. Review separate image or containerd mounts manually.
2. Install Git, Bash, Python 3.12, Docker Engine, Kind, kubectl, Helm 4+ and uv 0.11.8+ through the host's approved distribution channels. Review release checksums, record versions and keep tooling outside TORIN's application environment. Use a dedicated non-root account with local Docker access. Do not attach a production identity, cloud credentials, model keys or an existing kubeconfig.
3. From the extracted root run `python3 lab/cluster/lite_host.py`. It checks the local Docker socket, tool versions, capacity and Linux inotify limits. It refuses Docker and Kubernetes overrides. The [pinned guide](https://github.com/SREGym/SREGym/blob/5fd8814c49042c8635bb5f908706bd44cf30e203/docs/SREGym-Lite.md) calls for at least 1024 user instances and 1048576 user watches. Have the host administrator raise only lower values on that dedicated machine. The screen never writes kernel settings. Resolve every reported issue before continuing.
4. When source preparation is authorized on that host, run `bash lab/cluster/prepare-lite.sh --prepare-source`. It fetches the pinned Git tree and recursive submodules in a new private directory, checks the full checkout and application pin, then runs `uv sync --frozen --python 3.12` there. This step uses network access and installs upstream dependencies into the benchmark environment. Review the upstream checkout and lockfile before authorizing it. The script refuses an existing destination. Preserve an interrupted attempt for inspection and use a fresh handoff directory when retrying.
5. Repeat `python3 lab/cluster/lite_host.py --source lab/.runtime/lite-full-5fd8814c49042c8635bb5f908706bd44cf30e203` and save the JSON plus the archive digest with the run record. Run `python3 lab/cluster/lite.py --source lab/.runtime/lite-full-5fd8814c49042c8635bb5f908706bd44cf30e203` to compare the nine synthetic upstream branches. A clean screen establishes prerequisites only. Stop before cluster setup.

The local sparse checkout intentionally fails the full-source check. The application submodule must resolve to `647cd5584632460c260019f85ab008b64a799ad3`. The pinned Kind configuration defines one control plane and three workers. Its setup script installs Calico and invalidates a baseline cache before creation. Reserve unique cluster, kubeconfig, cache and evidence paths per future trial. Never reuse an ambient context or shared cache. Record the resolved workload and infrastructure digests before scoring.

## Offline transcript contract

All times are elapsed seconds on a single synthetic clock. [The fixture](fixtures/lite-routing.json) is a complete example. The adapter accepts only offline mode, the pinned scenario and the recommendation Service on port 8080.

- **Scope and diagnosis.** Bind run, cluster, namespace, Service, backend and frontend UIDs, worker names and the digest of the invariant Service spec excluding policy. The first sorted worker hosts the backend, the second hosts the frontend. The baseline must cover each worker. The held observation needs a ready backend, uncovered caller, Local policy and 300 failed fresh connections on that caller. Snapshots must agree at both ends. A same-node success cannot stand in for the victim.
- **Review.** The revision binds the intended Local-to-Cluster field change, Service resource version, evidence, initial inventory and spec fingerprints, timing and P3 verification settings. Only one matching approver decision, one executor claim with matching state, and one applied receipt in that order qualify. The proposal lifetime is 120 seconds. This bounded fixture carries a single fault sample, so execution also needs it within 45 seconds. The baseline may be at most 12 minutes old. These checks validate transcript consistency. They cannot authenticate actors or provide durable idempotency.
- **Independent health.** The observer supplies its own identity-bound measurements. Count fresh RPC attempts with validated application responses, connection failures and unexpected failures separately. Require 300 attempts over 29–32 seconds, telemetry age at most 12 seconds, zero unexpected failures, restored policy, original placement and a changed resource version. Success needs 300 valid replies per window and p95 at most 500 ms. After 15 seconds of settling, use P3's first two eligible windows, first start within 35 seconds, gap at most four seconds. Require completion within 120 seconds of the settling boundary. Missing coverage cannot pass.
- **Upstream and cleanup.** The simulated upstream result has its own actor, identity, timestamp and affected-node TCP status. Its success cannot replace observer measurements. Reset follows scoring and must reproduce captured Service, frontend, recommendation and inventory fingerprints. Require readiness, empty residue and disposal. Report cleanup separately even if both health checks pass. The sample fingerprints are placeholders. A future collector must canonicalize specs consistently and account for expected rollout metadata without ignoring placement changes.

## Architecture and remaining work

The existing single-window route predicate cannot validate review history, sustained load or reset. The offline adapter composes it with the existing P3 continuity rules. A standalone standard-library replay keeps fixture tests independent of live credentials and requires maintenance when the pin, observation format or P3 thresholds change. The Linux check extends the existing host screen because Docker's data directory, incomplete checkouts and kernel limits can differ across hosts. A short shell script uses Git and upstream uv tooling instead of introducing a deployment service. Costs are a temporary checkout, dependency downloads, disk use and pin reviews. There are no new TORIN runtime dependencies.

For a future live trial, follow the [acceptance criteria](LITE.md#live-acceptance-still-required). Use the existing PostgreSQL history and deterministic investigation pipeline. A separately reviewed, least-privilege executor must recheck the exact live revision and durable claim before any conditional write. Neither the API nor worker receives cluster credentials. Native scoring and independent RPC observation must precede harness reset. The existing PodChaos executor cannot restore this policy. The replay CLI never authorizes changes or writes a verification record.
