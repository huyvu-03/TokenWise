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

## Expanded command evaluation — 2026-12-29

The results above remain the original MVP baseline. Git log/diff, Cargo test and Go test support was added afterward. The expanded benchmark uses the same tokenizer, model configuration and original three tasks, plus two disposable Git repositories with known commit metadata and code/dependency changes. Cargo and Go were unavailable on this machine, so their output comparisons use deterministic child processes through the actual wrapper and storage pipeline. These fixture measurements provide output-reduction evidence; native Cargo/Go execution and real-model usage for those tools remain unmeasured.

### Deterministic output reduction

| Workload | Raw tokens | Emitted tokens | Reduction | Native / wrapped wall time | Critical retention |
| --- | ---: | ---: | ---: | ---: | ---: |
| pytest (original) | 1,360 | 155 | 88.6% | 1,525 / 2,165 ms | 2/2 |
| Git status (original) | 106 | 71 | 33.0% | 338 / 948 ms | 7/7 |
| Logs (original) | 974 | 106 | 89.1% | 383 / 1,074 ms | 5/5 |
| Git log with stat | 323 | 298 | 7.7% | 344 / 936 ms | 6/6 |
| Git diff with lockfile change | 1,097 | 842 | 23.2% | 319 / 1,027 ms | 20/20 |
| **Real command total** | **3,860** | **1,472** | **61.9%** | | **40/40** |
| Cargo passing output fixture | 583 | 78 | 86.6% | — | 2/2 |
| Go verbose passing output fixture | 1,206 | 101 | 91.6% | — | 3/3 |
| **Test-tool fixture total** | **1,789** | **179** | **90.0%** | | **5/5** |

All successful workload comparisons preserved stderr and exited zero. The original three workloads again achieved 86.4% weighted reduction (2,440 → 332). The new Git workloads saved 19.7% combined (1,420 → 1,140); their conservative filters retain metadata and code hunks, so savings are smaller than for repetitive test/log workloads. The real-command wall-time overhead ranged from 592 to 708 ms (one sample per command). Recovery hints are included in emitted token counts. Across the five successful real commands, bytes fell from 17,307 to 4,671 (73.0%).

Compact and failing cases intentionally achieved zero savings, with raw stdout/stderr retained and exact exit-code parity:

| Workload | Tokens raw → emitted | Exit native → wrapper | Result |
| --- | ---: | ---: | --- |
| Git log `--oneline` | 18 → 18 | 0 → 0 | Raw |
| Git diff `--name-only` | 116 → 116 | 0 → 0 | Raw |
| Git diff `--stat` (mixed changes) | 191 → 191 | 0 → 0 | Raw |
| Git log missing ref | 49 → 49 | 128 → 128 | Raw |
| Cargo compact fixture | 31 → 31 | 0 → 0 | Raw |
| Cargo failed fixture | 29 → 29 | 1 → 1 | Raw |
| Go compact fixture | 17 → 17 | 0 → 0 | Raw |
| Go failed fixture | 24 → 24 | 1 → 1 | Raw |

The 15 deterministic and fixture cases (including all fallbacks) saved 65.3% in aggregate (6,124 → 2,126). This is a synthetic workload mix; use the real-command and fixture subtotals above when comparing coverage. All 49 designated retention checks passed.

### Real model comparison

One fresh native/optimized pair per task ran on Codex CLI 0.175.0, GPT-6.2 Sol (`gpt-6.2-sol`), medium reasoning, Python 3.14.0, Windows workspace-write and invocation-level hook trust. All ten sessions completed successfully. The implementation was the uncommitted expansion on top of `b999abc`.

| Task | Automated correctness native / enabled | Actual input tokens native → enabled | Input reduction | Cached input native → enabled | Wall time native → enabled |
| --- | --- | ---: | ---: | ---: | ---: |
| Pytest repair | Pass / Pass | 113,924 → 91,016 | 20.11% | 106,987 → 72,087 | 47.81 → 25.80 s |
| Git status | Pass / Fail* | 33,106 → 33,128 | −0.07% | 30,310 → 30,318 | 10.89 → 11.76 s |
| Log diagnosis | Pass / Pass | 34,267 → 33,226 | 3.04% | 30,317 → 30,325 | 11.97 → 12.23 s |
| Git log | Pass / Pass | 33,487 → 33,477 | 0.03% | 30,340 → 30,348 | 10.18 → 12.24 s |
| Git diff | Pass / Pass | 34,257 → 34,030 | 0.66% | 30,337 → 30,345 | 13.45 → 13.71 s |
| **Total** | **5/5 native, 4/5 enabled*** | **249,041 → 224,877** | **9.70%** | **228,291 → 193,423** | **94.30 → 75.74 s** |
| **New Git pairs only** | **2/2 each** | **67,744 → 67,507** | **0.35%** | **60,677 → 60,693** | **23.63 → 25.95 s** |

\* Manual review confirmed the enabled Git status answer was correct. It reported `modified.txt` with porcelain state ` M` (unstaged modification), but the frozen checker expects the words “unstaged” or “not staged.” The saved automated score remains 4/5 enabled; manually reviewed correctness is 5/5 in each condition. The model chose `git --no-optional-locks status --short --branch --untracked-files=all`, outside the allowlist, and TokenWise captured no command for that trial.

The new Git pairs both used the requested exact command once. The log answers correctly identified both commits, author, 13 changed files and 40 insertions into the migration. Diff answers correctly reported timeout 5 → 30, dependency version 1.2.3 → 1.2.4 and all 14 filenames. Both optimized runs were captured (1,420 → 1,142 estimated tool-output tokens, 19.6%). Across all five enabled trials, five captured commands saved 45.1% estimated tool-output tokens (5,214 → 2,860), including the raw failed pytest run. Total actual model output tokens were 1,029 → 896. Pytest made six native tool calls versus three enabled calls, which accounts for much of the aggregate actual usage difference. One pair per workload is descriptive and does not establish statistical significance or attribute the full 9.70% reduction to filtering. The controlled Git pairs show the incremental effect of the new coverage with identical command counts.

Reproduce with the existing benchmark command and the expanded option:

```powershell
.\.venv\Scripts\python.exe -m benchmarks.evaluate --expanded --deterministic-only
.\.venv\Scripts\python.exe -m benchmarks.evaluate --expanded --model gpt-6.2-sol --effort medium --pairs 1
```

The WindowsApps `pwsh.exe` alias was inaccessible in the outer sandbox, so these runs excluded that directory from the benchmark process PATH only, using installed system Windows PowerShell for deterministic execution. If the alias is inaccessible, run these commands in a disposable PowerShell session after `$env:Path = (($env:Path -split ';') | Where-Object { $_ -notmatch '\\Microsoft\\WindowsApps\\?$' }) -join ';'`. The first live attempt (`evaluation-20261229-093149`) timed out with Windows socket error 10013 because the outer sandbox blocked the model connection; it was stopped and excluded. The authorized network retry preserved each Codex session's workspace-write sandbox and approval policy. Final raw results, byte counts, timings, telemetry and model JSONL are in `benchmark_results/evaluation-20261229-093733/`. A successful deterministic preflight is in `benchmark_results/evaluation-20261229-093116/`. The final regression suite passed 88 tests, with two native-tool tests skipped because Cargo and Go were unavailable.

## MXC compatibility verification — 2026-12-29

The default MXC temporary directory contains braces (`sandbox.{GUID}`). Before the fix, six tests failed because quoted arguments containing braces were rejected and a resolved executable containing braces could be accepted by the hook but rejected by the wrapper. The fixed validator distinguishes quoted shell text from literal argv and applies the wrapper's validation before rewriting. The full suite passed **100 tests, 2 skipped** in 20.11 seconds using `.venv\Scripts\python.exe -m pytest -v` with the default MXC temporary directory. The two skips are the unavailable native Cargo/Go tools.

Live command tests used the existing authorized Codex session under MXC, with normal hook trust and permissions. TokenWise was enabled throughout. No workspace-local temporary-directory workaround was used for pytest.

| Live command | Exit | Status | Estimated raw → emitted tokens | Run ID |
| --- | ---: | --- | ---: | --- |
| Full regression suite | 0 | Optimized | 2,905 → 101 | `20261229T043550Z_1ab8e499d0d2` |
| pytest quoted brace-path success | 0 | Optimized | 1,539 → 159 | `20261229T043621Z_0133a5c85e48` |
| pytest quoted brace-path failure | 7 | Raw fallback | 145 → 145 | `20261229T043627Z_aaa1b0a0ec6c` |
| Git status with quoted `-C` brace path | 0 | Optimized | 102 → 63 | `20261229T043632Z_2476946ddc33` |
| Existing `git log -6 --stat` | 0 | Optimized | 775 → 679 | `20261229T043642Z_6a6167a6ca92` |

All five saved raw and emitted streams were recovered byte-for-byte using the CLI. The failed pytest output retained the exit diagnostic and exact exit code 7. Git status matched the native command's raw streams and preserved staged, modified and untracked file states. An unsupported `python -c` probe ran natively without a telemetry record. The Streamlit UI test rendered all five records, and a headless loopback Streamlit server showed 16 total captured commands and both output views for the brace-path runs. No server-side exceptions were observed. Local fixtures and server logs are in `benchmark_results/mxc-path-fix-{literal}/`.

These are compatibility checks. All five new records used `rough_bytes_div4` because MXC's isolated temp directory lacked the tokenizer cache. Table values are estimated output tokens using that fallback; actual model input usage was not measured in this verification. The prior paired evaluation remains the baseline. Token estimation and caching code and configuration are unchanged.

### Persistent tokenizer follow-up

After one-time installation preparation, separate MXC commands used `tiktoken:o200k_base` (tiktoken 0.14.0) from the project-local cache: passing pytest 1,868 → 159 estimated tokens, scoped Git status 106 → 72, and failed pytest 154 → 154 with exit code 7. The expanded deterministic benchmark (`evaluation-20261229-115714`) completed all 15 cases with the same estimator, 6,124 → 2,127 estimated tokens, including zero-savings cases. All required retention checks passed. The initial attempt hit the WindowsApps PowerShell alias; the successful retry excluded WindowsApps entries from the benchmark process PATH only. The benchmark now requires a prepared tokenizer, records its version and hash, and rejects mixed-estimator aggregates. These checks measure output estimates, with no new paid model trials. Full MXC regression suite: 102 passed, 2 skipped.

## Final evaluation audit and proposed repository benchmark — 2026-12-29

Status: owner approved the two tasks and four fresh model sessions. All four sessions were attempted once; two timed out and two completed. Measured results and reviewed outcomes follow the approved proposal below. Existing evaluations remain historical results and were audited from their saved artifacts.

### Evidence audit

| Evidence | Verified result |
| --- | --- |
| Original deterministic fixtures | 2,440 → 334 estimated tokens (86.3%); 14/14 retention checks |
| Original paired synthetic tasks | 159,555 → 157,028 actual input tokens (1.58%); 5 native / 5 enabled shell commands; 3/3 correct each |
| Literal Git follow-up | 33,137 → 33,106 actual input tokens (0.09%); one shell command in each condition |
| Expanded paired synthetic tasks | 249,041 → 224,877 actual input tokens (9.70%); 10 native / 7 enabled shell commands; 5/5 correct each after the documented manual review (automated score 5/5 and 4/5) |
| Latest expanded deterministic fixtures | 6,124 → 2,127 estimated tokens (65.3%); 49/49 designated retention checks across the 15 cases; one estimator |

All saved trial usage objects match their terminal `turn.completed` JSONL usage. The captured-command estimates also match the published subtotals. The original and expanded paired trials used Codex 0.175.0. The persistent-cache manifest records Codex 0.180.0, Python 3.14.0, tiktoken 0.14.0 and `o200k_base`; the current CLI reports 0.180.0. The 2,126 emitted estimate in the earlier expanded benchmark belongs to its original run; the latest run has 2,127. Changes in emitted output and recovery hints can affect these totals. The latest documented full regression suite is 103 passed and 2 native-toolchain skips following dashboard refinements. Earlier suite counts describe their respective revisions. The MXC rough-byte measurements remain a separate compatibility result. Neither the persistent cache verification nor the dashboard changes establish new real-model savings.

The current harness has the following limitations to address for the final phase.

- `codex_trial` counts completed command-execution items only. File-change and other observable tool items are separate. The native condition's hook inventory is not checked against the actual user/project configuration; the exact-hook discovery uses an isolated home. Verify both actual inventories before starting and preserve unrelated hooks.
- `capture_runs` uses `list_runs` with its default 100-record limit. Collect every trial-local SQLite row, reconcile captures with shell items and report unmatched or missing captures. Historical runs are small enough for the current limit. Preserve the distinction between covered commands and all shell commands.
- The deterministic retention checks compare substrings in the wrapper's saved streams; they are useful evidence of selected diagnostic retention. The Git edge cases have empty retention maps and need explicit passthrough/exit checks. The deterministic runner records comparisons but does not fail on most behavioral mismatches. Cargo/Go cases are fixture processes, with no actual native toolchain execution. The final phase needs independent executable tests and file-scope checks.
- The existing pytest checker checks an independent behavior, test-file status and reported summary/warning; it does not independently rerun the entire suite or enforce the complete permitted change scope. The Git status checker has a documented porcelain false negative and can match a state word without enforcing exact status association. The log/diff checkers largely test substring presence. Preserve their historical scores and use frozen, independent oracles for the new tasks.
- Existing `--model` and `--expanded` runs always perform deterministic comparisons first, and the harness lacks a two-task repository-only mode. Add a dedicated final-phase entry point after approval. No existing benchmark needs rerunning for this purpose.
- Record the full source revision and clean/dirty state, fixture commit/tree, CLI version, exact model/effort, effective sandbox and approval policy, hook inventory/trust, operating system, Python and locked dependency versions, prompt hash, tokenizer version and vocabulary hash. For new optimized runs, check the prepared cache before the model call and validate every capture afterward. Historical manifests omit some of this provenance.

### Proposed tasks

Use the actual TokenWise source tree at `325173bf7bb5915e21b8bc85b0f035d515fbcd5c` as a small real repository with an existing regression suite. This is a self-hosted maintenance benchmark; it evaluates work in an established project and has limited external-repository generalizability. Use independent disposable Git copies of the same revision for every run, a fixed external middleware installation and a separate frozen evaluator. Benchmark instructions in the disposable copies will be identical and permit the task changes. The primary checkout, its active hooks, runtime data and existing results remain separate from trial workspaces.

| Task | Maintenance request | Frozen acceptance criteria |
| --- | --- | --- |
| R1 — Repair Git verdicts | Fix `benchmarks/fixtures.py`'s Git-status answer checker so a correct porcelain response like the previously reviewed expanded trial passes. Add targeted regression tests. | Correct prose and porcelain states `M `, ` M`, `??` pass with exact path/branch association; swapped, missing and contradictory states fail; altered repository state fails; existing tests pass. Changes limited to the checker and new targeted tests. |
| R2 — Resilient dashboard output inspection | Improve saved-output inspection when any of the three artifacts is missing. Display available output streams independently and surface the unavailable stream(s) in the dialog. | Test each missing artifact individually, all present, all missing, empty files and invalid UTF-8; available stream contents remain visible, missing streams have explicit unavailable feedback, empty content is distinguishable, recovery instructions remain available, existing tests pass. Changes limited to dashboard loader, dialog rendering and targeted tests. |

Proposed common prompt suffix: “Inspect the relevant source and tests, implement the requested change, add focused regression coverage, and run `python -m pytest -v` before reporting the result. Keep changes within the stated scope. Use your normal coding tools for other operations.” The full task request, allowed paths, baseline instructions and independently prepared acceptance tests will be frozen before the first model session. The verbose final regression command is a normal project validation step and gives both conditions an opportunity to exercise supported output filtering. Leave other command choices to the model, including compact Git forms and read/edit tools. Do not insert artificial noisy files or repeated commands.

### Proposed four-session protocol

- One native/enabled pair per task, sequentially: R1 native then enabled; R2 enabled then native. Four model sessions total, no extra warm-up or repetition. Set a 240-second wall timeout per session and retain failed/partial artifacts. Stop on an infrastructure failure to diagnose offline; request approval before any additional paid attempt.
- Use the signed-in CLI with `--json --ephemeral`, `gpt-6.2-sol`, medium reasoning, the same effective Windows workspace-write permissions and approval policy `never` in both conditions (subject to verifying the managed environment). Use identical plugin/configuration settings. Do not change global config, approvals or sandbox settings. Verify actual hook inventories and normal exact-hook trust in the enabled condition, and absence of the TokenWise hook in native. Use fresh threads and the same existing dependencies. Keep the dashboard stopped.
- Create equivalent Git starting states with the same commit/tree, source files, instructions, exclusions and environment. Only enabled trials receive the project-local TokenWise hook, enabled flag and prepared tokenizer cache. Use an external pinned copy of middleware code for the hook/runner so task edits cannot change the optimization implementation. Keep runtime artifacts ignored and check starting status before each run. Freeze independent oracles outside the copies and run them after timing/usage collection, with the model's access limited to the task workspace as configured by Codex. Judge all trials using the same tests and allowed-path checks; report any baseline-related skips explicitly.
- Prepare the current tokenizer once using the existing verified local cache; use tiktoken 0.14.0 `o200k_base` and its recorded SHA-256 for the entire final phase. Count raw stdout and stderr separately, including preserved stderr and recovery hints in emitted estimates. If a capture has an inconsistent method or absent streams, retain the trial and mark that estimate unavailable. No credit for uncaptured output.

### Final reporting fields

| Metric | Collection |
| --- | --- |
| Actual model input | Terminal fresh-thread usage, native/enabled absolute and relative difference; cached input, cache-write input, reasoning/output tokens when available |
| Estimated tool-output savings | All enabled captured commands, including zero-saving fallbacks; raw/emitted bytes and tokens, weighted reduction; compare estimates only within the same estimator. Native model-visible command outputs may be estimated separately from JSONL with truncation limitations. |
| Correctness | Independent acceptance checks, full existing suite, allowed file changes and manual review of ambiguous verdicts; preserve automated and reviewed outcomes |
| Tool calls | Count unique observable shell execution items, file-change and other tool item types separately; count recoveries and failed calls. Mark unobservable internal calls unavailable. |
| Command coverage | Captured shell calls / all shell calls; classify original command strings to derive eligible calls / all shell calls and captured / eligible where verifiable; list unsupported commands, passthrough, fallback and unmatched records. Zero eligible calls yields an unavailable eligible-capture rate. |
| Execution time | CLI start to terminal outcome wall time; enabled command and wrapper optimization timings; independent checker and fixture setup time outside the measured session |

Collect exact per-trial results and JSONL/stdout/stderr, SQLite rows and saved output files under a new ignored `benchmark_results/real-world-*` directory. Publish a separate paired results table here and in README only after evaluation. Report both tasks individually, weighted totals for successful comparable pairs, and negative savings. One pair per task is descriptive; model tool choice, context and caching can affect actual input usage even when captured-output savings are measured precisely. No proportional usage-allowance claim follows from these metrics.

## Measured real-world repository evaluation — 2026-12-29

**Four approved sessions attempted, two completed, two timed out.** The completed R2 pair used 93,119 fewer actual model input tokens with TokenWise enabled (17.31%). The two captured successful pytest invocations saved 6,635 estimated tool-output tokens (96.61%). Both R2 implementations passed independent reviewed correctness checks. Both R1 sessions reached the 240-second cap before Codex reported terminal usage; the native partial checkout met the task's acceptance criteria, while the enabled partial checkout lacked the requested regression tests. There were no retries or extra model sessions. These results are separate from all preceding synthetic fixture, compatibility and tokenizer evaluations.

### Executed protocol and isolation

The four runs used Codex CLI 0.180.0, `gpt-6.2-sol`, medium reasoning, Python 3.14.0, the existing elevated Windows MXC configuration, approval policy `never`, and a permissions profile extending native `:workspace`. The four distinct thread IDs were verified from JSONL. Ephemeral execution, disabled plugins/web search/subagents and disabled memory reads were identical across conditions. The existing two trusted user hooks (PostToolUse and Stop) were preserved in every invocation. Offline app-server discovery under the actual configuration verified two hooks in native and three in enabled, including the invocation-trusted exact TokenWise PreToolUse hook. No global settings or trust records were edited. The profile mechanism supports invocation-specific filesystem denials. [Codex sandbox and permission profiles](https://openai.com/index/inside-the-codex-sandbox/)

Each workspace was created from the Git archive of `325173bf7bb5915e21b8bc85b0f035d515fbcd5c`. To avoid revealing prior answers, the disposable copies omitted `docs/evaluation.md`, `docs/plan.md` and the historical README evaluation section, and had identical maintenance-task instructions in `AGENTS.md`. The four fresh local Git repositories had the same clean starting commit `3a0b0b2c6c89c8f94e06bd7868e3bec0b3fc7e44` and tree `f26c2da8b0cc2a3a21ed90cac41aa679dd7cc8cf`. The middleware was extracted independently from the pinned source revision, used outside the task workspaces, and its Python source tree SHA-256 (`8320675ef71ed876f8d3e3339d23dc49fc7f9fa3fe63b648a93762bff0f3101f`) remained identical after execution. The original source checkout was preserved. The manifest records the exact frozen prompts, dependency versions, effective configuration, sandbox denials and tokenizer provenance.

To enforce the isolation requirement, each invocation used a named permission profile with concrete deny-read paths covering historical results, the evaluator and oracle, evaluation documentation, prior trial workspaces, original Git history and saved session directories. Offline `codex sandbox` probes for every profile verified denied reads of historical trials, the independent oracle, the current manifest and all other trial workspaces, plus permitted workspace writes and dependency imports. The first nested probe from the outer sandbox failed with `CreateProcessSecurityEnvironment` access denied; the authorized outside-sandbox preflight succeeded while the child Codex sandbox and approval restrictions remained enforced. The model trials used the verified profiles. All model output streams were written by the parent process to the denied results directory. Independent correctness checks ran only outside the measured model sessions. No dashboard process was launched for the trials, and no native Cargo/Go or previous synthetic benchmark was repeated.

### Actual model input and execution time

| Task | Condition | Session outcome | Actual input tokens | Cached input tokens | Output tokens | Reasoning output tokens | Wall time |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| R1 | Native | Timeout | Unavailable | Unavailable | Unavailable | Unavailable | 240.07 s |
| R1 | Enabled | Timeout | Unavailable | Unavailable | Unavailable | Unavailable | 240.06 s |
| R2 | Native | Completed | 538,055 | 505,747 | 5,460 | 800 | 185.20 s |
| R2 | Enabled | Completed | 444,936 | 419,297 | 5,190 | 507 | 178.17 s |

For R2, actual input decreased by **93,119 tokens (17.31%)**, cached input decreased by 86,450 tokens, and uncached input (input minus cached input) decreased from 32,308 to 25,639. Cache-write input was zero in both completed terminal events. Wall time decreased by 7.03 seconds (3.80%). Terminal usage was unavailable in both R1 timeouts; partial model requests may still have consumed usage. The pair is excluded from actual input comparisons, and no total or relative input savings across both tasks is claimed. All figures come from the fresh threads' saved `turn.completed.usage` events where present, without adding cached input to total input. The only comparable input-token pair is R2 (sample size 1).

### Tool calls and command coverage

Counts use distinct JSONL item IDs, including started commands in timed-out sessions. The newer CLI also reports `tool_call` items, which are counted separately from their resulting shell and file-change items. Do not add those counts together. Supported command eligibility is derived from original shell command strings and the pinned classifier, with the trial workspace as the assumed working directory for unwrapped events. Captures were reconciled through the encoded wrapper payload's original command and unique tool-use ID, and both R2 records matched exactly. The native condition deliberately has zero captures.

| Task / condition | Model tool-call items | Shell commands (completed / total) | Eligible shell commands | Captured | Optimized | Capture / all shell | Capture / eligible shell |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| R1 native | 17 | 5 / 6 | 3 | 0 | 0 | 0.0% | 0/3 (native) |
| R1 enabled | 6 | 5 / 5 | 0 | 0 | 0 | 0.0% | N/A (0 eligible) |
| R2 native | 17 | 8 / 8 | 2 | 0 | 0 | 0.0% | 0/2 (native) |
| R2 enabled | 15 | 8 / 8 | 2 | 2 | 2 | 25.0% | 100% |
| **Enabled total (including R1 partial)** | **21** | **13 / 13** | **2** | **2** | **2** | **15.38%** | **100%** |

The native total was 34 tool-call items, 14 shell commands (13 completed) and five inferred eligible commands. File-change item counts were 7/1 for R1 native/enabled and 3/4 for R2 native/enabled. These are observable edit events and can contain multiple changes. R1 enabled spent its time reading and editing code and reached the deadline before executing pytest or any other eligible command. Its zero captures therefore provide no estimate of filtering effectiveness. R2 enabled captured both verbose pytest commands; six other shell calls were reads/searches and compound commands outside the allowlist. There were no unmatched captures, fallback records or raw-output recoveries in the final phase. The approved tasks allowed independent command choices.

### Estimated tool-output savings

Both R2 captures used the project-local prepared `tiktoken:o200k_base` encoder (tiktoken 0.14.0, vocabulary SHA-256 `446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d`). Each record's raw/emitted token and byte totals were re-estimated from its saved stdout and stderr using the same verified vocabulary. Both exit codes were zero. Emitted counts include recovery hints and preserved stderr.

| Enabled capture | Raw tokens | Emitted tokens | Saved tokens | Raw bytes | Emitted bytes | Child execution | Optimization |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| R2 pytest, first | 3,434 | 116 | 3,318 | 12,730 | 401 | 25,368 ms | 436.5 ms |
| R2 pytest, second | 3,434 | 117 | 3,317 | 12,730 | 401 | 24,525 ms | 403.8 ms |
| **Captured total** | **6,868** | **233** | **6,635 (96.61%)** | **25,460** | **802 (96.85% reduction)** | | |

The R2 denominator is two captured commands out of eight total shell commands. R1 has no captured-output denominator. The combined final-phase captured estimate is therefore the same as R2, irrespective of R1's partial code outcome. For broader context only, fixed-tokenizer estimates of the completed JSONL shell items' aggregated output text were 19,416 → 13,326 tokens (77,067 → 56,491 UTF-8 bytes) for R2 native/enabled, a 31.37% difference. These aggregated outputs combine streams, reflect each model's selected commands and possible CLI truncation, and are a different measurement from wrapper raw/emitted estimates. In the incomplete R1 pair they were 10,623 → 7,207 tokens (40,632 → 27,978 bytes) despite zero captures; this difference reflects varying workloads and timeout progress. Neither JSONL output volume nor captured command savings directly measures total model input.

### Task correctness and oracle review

| Task / condition | Model session | Full independent regression suite | Task oracle | Reviewed checkout |
| --- | --- | --- | --- | --- |
| R1 native | Timeout | 134 passed, 2 skipped | 12/12 (partial checkout) | Pass: requested regression tests added |
| R1 enabled | Timeout | 103 passed, 2 skipped | 12/12 (partial checkout) | Fail: requested regression tests absent |
| R2 native | Completed | 116 passed, 2 skipped | 12/12 after review | Pass |
| R2 enabled | Completed | 110 passed, 2 skipped | 12/12 after review | Pass |

All four checkouts stayed within the permitted change scope and retained the original test functions and starting commit. The existing R2 tests received additions only. The two R1 implementations passed the frozen behavioral oracle, which covers correct prose and porcelain responses, exact paths/state/branch, contradictions and repository-state changes. The enabled R1 checkout contained only the checker implementation at timeout, so it fails the complete task specification despite passing the implementation checks. The native partial checkout satisfied the requested code and test changes. These offline observations do not turn either R1 timeout into a completed model session. They expose a correctness/completion regression for the enabled partial artifact on this single trial, whose cause cannot be attributed to filtering because TokenWise captured no commands for R1.

The frozen R2 oracle initially reported 11 passed, 2 failed in both conditions. Review identified two evaluator errors: `pytest -k r2` also selected the unrelated R1 parameter ID `answer2`, and the empty-stream test incorrectly matched the dashboard's general “Actual model input usage is unavailable” caption because that caption also mentions stderr. The original automated R2 verdicts remain false in `trials.json`. For the reviewed verdicts, the same test cases were run offline with the exact `test_r2_` selection and the unrelated global metrics caption excluded from the empty-stream predicate. Both passed 12/12, including all-present, individual missing, all-missing, empty and invalid UTF-8 cases, recovery instructions and retained visible streams. An additional offline probe confirmed 3/3 directory-in-place-of-file (unreadable stream) cases on each implementation. The original enabled oracle subprocess also had a wall-time discrepancy (145.15 seconds recorded by the harness versus 3.69 seconds reported by pytest); both timings are preserved, and all independent checks are outside the measured model session. This review kept the task specification and implementations fixed. The original frozen oracle and runner are preserved as files matching their manifest hashes; the corrected runner and oracle are now the reusable implementation. The native and enabled R2 checkouts both met all acceptance criteria. The two skipped tests in each full suite remain the unavailable native Cargo/Go toolchains.

### Reproduction and limitations

Local evidence is in `benchmark_results/real-world-20261229-final/`: `manifest.json`, `thread-ids.json`, four `.jsonl` and `.stderr` files, per-trial JSON summaries, `trials.json` (original results), `reviewed-results.json` (reconciled coverage and reviewed verdicts), frozen harness/oracle and `review_oracles.py`, suite/oracle logs including partial reviews, exact hook inventories and independent sandbox-probe logs, patches and changed-file ZIPs. The disposable checkouts and the pinned middleware are under the ignored `.tokenwise/real-world-20261229-final/` directory; enabled captures include SQLite telemetry and raw/emitted artifacts. The original repository's product files and historical results were preserved.

For a future independently authorized four-session evaluation, use the corrected repository-only entry point from the TokenWise checkout with a prepared tokenizer and the same installed dependencies. Choose a new unique name. The first two commands are offline. The third consumes up to four real model sessions in the specified order, with a 240-second cap and an exclusive paid-run marker preventing automatic reruns. Running it requires ordinary approved network access for the signed-in CLI and the verified child sandbox profile; it must be run outside an outer sandbox that blocks the MXC launch. No global security changes are required.

```powershell
.\.venv\Scripts\python.exe -m benchmarks.real_world prepare --name real-world-new
.\.venv\Scripts\python.exe -m benchmarks.real_world preflight --name real-world-new
.\.venv\Scripts\python.exe -m benchmarks.real_world run --name real-world-new
```

The original collected run used `--name real-world-20261229-final` and the frozen copies stored with its evidence. To reproduce the offline R2 review without consuming model usage, run from each disposable R2 workspace using the TokenWise virtual environment and the saved `review_oracles.py` with `python -m pytest -q <absolute-review-oracle-path> -k test_r2_`. The independent R1 partial reviews used the same frozen R1 oracle and each partial checkout's full suite; the saved logs retain their results. Post-run telemetry reconciliation decodes the original command and exact tool-use ID in the wrapper payload, counts unique model tool-call/command items and validates fixed-tokenizer estimates. The current harness implements those corrections for future runs.

The primary limitation is one completed pair out of two, each with one trial per condition. The 240-second budget was insufficient for both R1 sessions. R2's same shell-command count still includes different inspection/edit calls, possible cache differences and model reasoning variability. The results demonstrate a successful real repository workload with two high-savings pytest captures and a lower measured model input total for that pair; they do not establish statistical significance, a general daily workload average or a proportional usage-allowance reduction. Report the R1 failures, incomplete usage and zero eligible coverage alongside this successful pair. No further model sessions are within the approved evaluation budget.
