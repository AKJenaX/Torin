# P2 · Paired model comparison

## Result on 2026-12-20

**Keep the deterministic ranker.** Qwen chose insufficient evidence on every case, including the de-identified incident 1 replay. Its 62.5% label accuracy equals an always-abstain strategy on this set. Neither ranker made an unsupported diagnosis on the ten abstention cases. Qwen missed every case with a supported leading hypothesis.

| Measure | Deterministic ad-v1 | Qwen 0.5B Q4_K_M |
| --- | ---: | ---: |
| Correct top choice or abstention | 16/16 | 10/16 |
| Correct diagnosis when rankable | 6/6 | 0/6 |
| Correct abstention when required | 10/10 | 10/10 |
| Passed full P2 validation | 16/16 | 8/16 |
| Correct and accepted | 16/16 | 8/16 |
| Median decision and validation time | 0.492 ms | 19.73 s |
| Total decision and validation time | 10.4 ms | 457.73 s |

The six missed diagnoses were Ad error, downstream error, Ad latency, downstream latency, repeated child failure and the P1 observation. For tied peers and mixed child outcomes, Qwen correctly abstained but disagreed with the required ordering beneath that decision. The other eight abstentions passed. See the [saved paired evidence, prompts, token probabilities and decisions](p2-comparison.json).

This was one local run per case with a fixed prompt, model and quantization. The timings include prompt preparation, scoring and validation, excluding model initialization and shared fixture preparation. The CPU adapter reused 4,928 of 6,090 input tokens across identical prefixes. It discarded every diverging suffix before evaluating the next case. Timing depends on case order and host load. An earlier, slower full-JSON trial was stopped after the first prediction. Its result was excluded and all cases were restarted with compact inputs. No hosted inference or paid inference call was used. The result does not establish performance for larger models, other prompts or new incidents.

## Method

This benchmark isolates the decision to rank hypotheses or abstain. The incident pipeline stays on the deterministic [ad-v1 implementation](../app/ranking.py). The comparison runs separately on a CPU, with no access to the database, telemetry backends or model APIs during inference.

[The corpus](../tests/comparison_cases.py) uses the [P2 regression fixtures](../tests/p2.py) and their existing collector. It includes Ad failures and slow responses, their downstream lookalikes, missing or conflicting evidence, repeated calls, tied dependencies, healthy traffic and low volume. The six rankable cases and ten abstentions have explicit labels assigned by scenario construction. One case uses the aligned sample, matching log and server span from incident 1, run 1. It shifts the timestamp, substitutes identifiers and omits unrelated rows. Its label describes a gRPC failure, with no claim about the effective flag. The other fifteen cases are synthetic. The corpus is a regression set and has no independent held-out population.

1. Give both rankers a canonical JSON copy of the same normalized evidence. Neither gets a live read, additional tools, retries or fallback. Preserve a SHA-256 digest per input. Case names and expected answers stay outside the prompt. The model adapter factors fixed fields into the prompt and abbreviates repeated IDs and timestamps. A round-trip test reconstructs every original evidence object from this notation.
2. Run the deterministic ranker once and the local [Qwen2.5-0.5B-Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/9217f5db79a29953eb74d5343926648285ec7e67) once per case. The llama.cpp adapter performs a single forward pass within 2,048 tokens. It orders allowed single-letter answers by their next-token probabilities. X in first place means abstention. The other options are Ad unavailability, slow GetAds and each observed downstream target in sorted order. These scores are uncalibrated. Fixed letter positions can bias a small model.
3. Both return the same strict decision shape with an abstention flag and ordered candidate identities. The model never receives deterministic scores or rankings. After prediction, the shared adapter attaches trusted P2 findings by identity without changing the decision. When the evidence gate produces no cards, only abstention can validate. The existing validator recomputes the full report, including every citation, vote and rank. This measures model **selection and ordering**. Neither side generates free-text findings or invokes tools.
4. Count top choice or abstention against the scenario label before validation. Separately count exact validation and valid correct answers. P2 requires exact agreement with its own deterministic ranking, so validation is a compatibility check and inherently favors the baseline. A correct top choice can still fail on lower ranks. Rejections are retained. No rejected prediction earns fallback credit.

## Replay without a model

From the repository root in PowerShell with Python, Pydantic 2 and HTTPX installed, run the following. Replay reconstructs the corpus, checks the input digests, decodes saved token probabilities, revalidates both decisions and compares the recorded summaries. Timing values are recorded measurements and cannot be reproduced by replay.

```powershell
$env:PYTHONPATH = 'app;tests'
python tests/test_comparison.py
python tests/compare.py lab/p2-comparison.json
```

## Repeat CPU inference

The Windows CPU run uses Python 3.12, Node 22 and four threads, batch size 256, seed 17 and no sampling. The runner checks the model digest before loading it. The model and environment stay in ignored runtime storage. Each run requires a fresh output path.

```powershell
$env:PYTHONPATH = 'app;tests'
uv venv --python 3.12 lab/.runtime/p2-env
$py = 'lab/.runtime/p2-env/Scripts/python.exe'
uv pip install --python $py httpx==0.28.1 pydantic==2.12.5
npm install --prefix lab/.runtime/p2-node --ignore-scripts --no-audit --no-fund --omit=optional node-llama-cpp@3.14.2 @node-llama-cpp/win-x64@3.14.2
$model = 'lab/.runtime/qwen2.5-0.5b-instruct-q4_k_m.gguf'
curl.exe -fSL -C - 'https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q4_k_m.gguf' -o $model
& $py tests/compare.py "lab/.runtime/comparison-$([guid]::NewGuid()).json" --model $model
```
