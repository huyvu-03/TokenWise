# Evaluation methodology

## Objective

Compare native Codex against Codex with TokenWise enabled on a small set of reproducible coding tasks. Evaluate output reduction, actual model usage when available, correctness and runtime overhead. Results should reflect the supported command forms and the limits of a three-day MVP.

## Benchmark tasks

Create small versioned fixtures under `benchmarks/` during implementation. Include enough ordinary verbose output for the filters to demonstrate their behavior. Use deterministic assertions and a clean starting snapshot for every trial.

| Task | Fixture and workload | Correctness check |
| --- | --- | --- |
| T1 — Debug pytest | Python project with many passing tests, one deterministic failing test, and a warning. Prompt asks Codex to diagnose/fix the failure and run `python -m pytest -v`. | Hidden/independent regression test passes; all provided tests pass; initial failure, warning and test summary are retained. |
| T2 — Inspect Git status | Disposable repository with staged, modified and untracked files and predictable names, including a path with spaces. Prompt asks for the precise status of each relevant path and branch. | Compare reported filenames, states and branch against expected Git state; no mutation required. |
| T3 — Diagnose application logs | Configured finite log-producing script with repeated `INFO`/`DEBUG` messages and a unique warning/error plus traceback or diagnostic detail. Prompt asks for root cause and relevant evidence. | Expected error string, affected component and root cause match the fixture; critical lines remain available. |

Use the same task prompt in both conditions. Freeze fixture source, expected outputs, correctness checks and the exact prompts before collecting results. Run initial deterministic command comparisons directly to verify filter behavior, then run the coding tasks with Codex. An optimized task may request the full output via `tokenwise show`; count any extra calls and tokens.

## Controlled trials

| Condition | Setup |
| --- | --- |
| Native | TokenWise hook absent or disabled in the benchmark project's native hook configuration. |
| Optimized | Same CLI/configuration and starting state, with trusted TokenWise hook installed and optimization enabled. |

For the primary comparison use a genuinely unregistered TokenWise hook in the native condition. Add an installed-but-disabled check separately to measure disabled hook overhead. Preserve other hooks, instructions, model, reasoning effort, sandbox/approval settings and environment across conditions. Ensure fixture states are equivalent after resetting or recreating them, with no previous model conversation. Exclude `.tokenwise/` and generated TokenWise hook files from fixture Git status in both conditions (for example, through identical fixture-local Git excludes).

Record the actual model identifier, reasoning effort, Codex version, Python version, sandbox mode, TokenWise revision, tokenizer and fixture revision. Run two paired trials per task if credits and time allow; use one pair as the minimum and report the sample size. Alternate run order (native/optimized then optimized/native) where practical and record cache hits, model/tool errors, approvals and excluded or retried runs. Do not share one resumed thread between conditions.

Use `codex exec --json` with the selected model, reasoning effort and native permissions. Example template, after implementation and setup, in PowerShell:

```powershell
codex exec --json -m <model> -c 'model_reasoning_effort="<effort>"' --sandbox workspace-write -C <fixture-path> '<frozen-task-prompt>'
```

Replace placeholders and use the same flags for both conditions. Use the minimum sandbox permissions the task needs and regular hook trust. Capture JSONL/stdout, stderr, start/end times and outcome in a local benchmark results directory. The final `turn.completed.usage` event of a fresh successful thread provides actual usage counters when present. Command execution events provide native exit status and output; before/after raw and compact files from the wrapper supply filter-level evidence. [Codex non-interactive mode](https://developers.openai.com/codex/noninteractive) · [Usage counter semantics](https://github.com/openai/codex/issues/33189)

## Metrics

| Metric | Definition / collection |
| --- | --- |
| Estimated tool output reduction (primary) | Measure raw stdout + stderr versus emitted stdout + stderr (including recovery hint) using one fixed tokenizer for both. `saved = raw_est - emitted_est`; `reduction % = 100 × sum(saved) / sum(raw_est)` for captured supported commands. Include zero-saving fallback runs; report the denominator and capture coverage. |
| Actual model input reduction (primary, if measurable) | Fresh thread's `turn.completed.usage.input_tokens`. Per-task paired difference `native - optimized` and relative reduction against native; report negative savings too. Record cached input, cache-write input if present and output tokens separately. |
| Task correctness (primary) | Pass/fail against a frozen deterministic checker. Compare pass counts and explain failures. |
| Critical information retention | Count expected distinct diagnostic lines/fields retained for each fixture; require full retention of designated errors, warnings and essential state. |
| Optimization overhead | Record time excluding child execution (wrapper initialization, filtering, metrics and persistence where measurable), plus whole-command duration. Compare deterministic native versus wrapped wall times and report median/range with sample size. |
| Total task execution time | Wall-clock time from Codex start to terminal outcome. Record extra tool calls/raw recoveries and approval time when relevant. |
| Context/compaction (optional) | Native context-window metrics and compaction event counts only if reliable. Label any last-request usage/window ratio as an approximation. |

For tokenizer estimates, prefer a fixed tiktoken encoding such as `o200k_base`; record its version. If unavailable, use a consistent rough byte-based estimate, e.g. `ceil(UTF-8 bytes / 4)`, with the estimator name clearly reported. Do not mix estimators in a comparison. Always include byte counts. Codex may independently truncate large tool results, so wrapper-level estimates can exceed the actual reduction in model-visible context. Tool calls, conversation history, caching and recovery requests affect actual input usage. Neither metric establishes a proportional reduction in ChatGPT usage allowance.

Missing usage fields and failed sessions are explicit in the results. Do not treat missing usage as zero. Do not sum cumulative totals across resumed sessions or add cached input tokens to the input total. A mock response establishes telemetry transport, while actual input-token measurements require a real model.

## Results and acceptance

Use a compact per-task table, storing the raw run artifacts locally and summarizing the verified results in README.

| Task / trial | Condition | Correct | Estimated raw / emitted tokens | Estimated saved % | Model input / cached input / output tokens | Wall time | Wrapper overhead | Critical retention |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1 / 1 | Native | TBD | TBD | — | TBD | TBD | — | TBD |
| T1 / 1 | Optimized | TBD | TBD | TBD | TBD | TBD | TBD | TBD |

Suggested demo success targets (measure, then report actual results):

- At least 30% weighted estimated tool-output reduction across the deliberately noisy deterministic benchmark commands.
- Full retention of designated critical diagnostics and exact exit-code parity for supported test invocations.
- Equivalent task correctness to native Codex on the paired tasks.
- Observable live command activity, successful raw output recovery, and immediate toggle for subsequent supported calls during an active session.
- Measured overhead and actual model token results where available, with all limitations and regressions documented.

If the savings target is missed, report the result and investigate within the timebox. A working, correct end-to-end MVP takes precedence over increasing compression aggressiveness.

## Measured results — 2026-12-28

Evaluation used Codex CLI 0.175.0, GPT-6.2 Sol (`gpt-6.2-sol`), medium reasoning effort, Python 3.14.0, the elevated Windows workspace-write sandbox and tiktoken 0.14.0 (`o200k_base`). The test harness used invocation-only project and exact-hook trust, approval policy `never` to deny escalation, and a fixture-scoped Git ownership exception in both conditions. The implementation was the pending local working tree after M5 review. Each primary task had one fresh native and one fresh optimized real-model trial. An additional Git pair tested a frozen prompt explicitly requiring literal `git status`.

### 1. Deterministic command comparison

The same successful fixture commands ran natively and through the wrapper. Estimates include stderr and the recovery hint. These results quantify output compression independent of model behavior.

| Command | Raw tokens | Emitted tokens | Reduction | Native / wrapped wall time | Critical retention |
| --- | ---: | ---: | ---: | ---: | ---: |
| `python -m pytest -v` | 1,360 | 156 | 88.5% | 837 / 2,231 ms | 2/2 |
| `git status` | 106 | 73 | 31.1% | 442 / 1,240 ms | 7/7 |
| `python scripts/demo_logs.py` | 974 | 105 | 89.2% | 359 / 1,336 ms | 5/5 |
| **Total** | **2,440** | **334** | **86.3%** | | **14/14** |

Raw and emitted byte totals were 12,148 and 1,290 respectively (89.4% reduction). All three native and wrapped commands exited zero, with stderr retained. Optimization work measured from child completion through output publication was approximately 540 ms (pytest), 366 ms (Git), and 377 ms (logs). The single-sample whole-command wall-time differences also include PowerShell/Python startup, child execution variability and telemetry persistence; they ranged from 798 to 1,394 ms. The 30% weighted reduction goal was met on these deliberately noisy fixtures. This is a synthetic output benchmark, not a general prediction for everyday workloads.

### 2. Real model comparison

| Task | Correctness native / enabled | Actual input tokens native → enabled | Input reduction | Cached input native → enabled | Wall time native → enabled |
| --- | --- | ---: | ---: | ---: | ---: |
| Pytest repair | Pass / Pass | 92,356 → 90,853 | 1.63% | 85,826 → 85,762 | 20.33 → 23.05 s |
| Git inspection | Pass / Pass | 33,021 → 33,038 | −0.05% | 30,265 → 30,273 | 8.61 → 9.37 s |
| Log diagnosis | Pass / Pass | 34,178 → 33,137 | 3.05% | 30,272 → 30,280 | 9.75 → 9.85 s |
| **Primary total** | **3/3 each** | **159,555 → 157,028** | **1.58%** | **146,363 → 146,315** | **38.69 → 42.27 s** |
| Git, explicit command pair | Pass / Pass | 33,137 → 33,106 | 0.09% | 30,281 → 30,289 | 7.03 → 9.06 s |

Actual output tokens for the primary three tasks (native → enabled) were 275 → 304 (pytest), 132 → 126 (Git), and 165 → 132 (logs). The explicit Git pair used 100 → 105 output tokens. Input counts include cached input; these values are fresh-thread totals from `turn.completed.usage`.

In the primary Git pair, the model independently chose `git status --porcelain=v1 --branch --untracked-files=all` and `git --no-optional-locks status --short --branch --untracked-files=all`. Both are outside the MVP allowlist and already compact. TokenWise correctly captured zero Git commands in that pair. The explicit-command Git follow-up captured one optimized call and reduced its estimated output from 106 to 71 tokens (33.0%). Report this additional pair separately because its prompt differs from the primary Git task.

The enabled primary trials captured three commands (two pytest invocations and one log command). Their output estimates totaled 3,794 → 1,718 tokens (54.7% saved), including the full raw output of the failed pytest invocation. Other shell calls, including native compact Git inspection, were outside this denominator. Each end-to-end task met its deterministic checks; the Git answers were also reviewed for exact path/state association. The data shows the effect of native command choice, fixed prompt/context overhead and model variability: the actual model input reduction was smaller than the isolated tool-output reduction. There was only one pair per primary task, so these results are descriptive and establish neither statistical significance nor ChatGPT usage allowance savings.

### 3. Integration and reproducibility

M5 independently verified the native Windows wrapper with real Codex calls: failed pytest and Git ownership errors were returned raw with exit codes 1 and 128; subsequent pytest, Git status and log calls were compressed with exit code 0. The same resumed Codex thread then ran logs in native mode after TokenWise was disabled, with its recorded run count remaining at five. The live Streamlit Agent API showed 2,146 estimated saved tokens (46.2%) across those five integration records, and both CLI and dashboard toggle changes synchronized without app errors. The dashboard was stopped during command execution. The final local regression suite passed **75 tests**.

Reproduce the evaluations from the TokenWise checkout with the virtual environment activated, or invoke its interpreter directly:

```powershell
.\.venv\Scripts\python.exe -m benchmarks.evaluate --deterministic-only
.\.venv\Scripts\python.exe -m benchmarks.evaluate --model gpt-6.2-sol --effort medium --pairs 1
.\.venv\Scripts\python.exe -m benchmarks.evaluate --model gpt-6.2-sol --effort medium --strict-git-pair
```

The last two commands use real model requests. Fixture definitions, frozen prompts and correctness checks are in `benchmarks/fixtures.py`, and the runner is `benchmarks/evaluate.py`. Original local evidence is in the ignored runtime directories `benchmark_results/evaluation-20261228-143141/` (deterministic and primary pairs), `benchmark_results/evaluation-20261228-143357/` (literal Git pair), and `benchmark_results/m5-*` (integration). Each trial saves its JSONL events, stderr, correctness and usage; optimized fixtures retain the raw/emitted output and SQLite record. The benchmark runner now also writes a configuration manifest for new evaluations. Results were recorded before the final minor recovery/checker hardening and loopback-default configuration; the final regression suite passed afterward.
