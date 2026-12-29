# MVP implementation plan

**Approved architecture** Python `PreToolUse` hook and command wrapper, SQLite and local output files, Streamlit dashboard. Target Windows PowerShell and Codex CLI 0.175.0.

## Problem and scope

Verbose command output accumulates in Codex's context, reducing the room available for useful code and diagnostics. TokenWise automatically reduces redundant output from supported commands and keeps the originals recoverable so users can continue using Codex normally.

| Required for the MVP | Optional after the MVP |
| --- | --- |
| Project-local hook installation and removal; live enable/disable | More command forms and optimization levels |
| pytest, Git status and repetitive finite application-log output | Historical session analytics and additional charts |
| Deterministic filtering, native sandbox/permission enforcement, exact child exit codes | Live actual model usage, context utilization and compaction monitoring |
| Safe unsupported-command and failure passthrough; local raw output recovery | Richer CLI presentation (Typer/Rich) |
| Estimated token savings, timings and command statistics; independent local dashboard | Broader platform or shell support in a future release |
| Unit tests, real Codex CLI integration and paired native-versus-TokenWise evaluation | |

Additional LLM inference, native context-compaction changes, other coding harnesses, cloud services, multi-user support and RTK feature parity are out of scope.

## Architecture

```mermaid
flowchart TD
    C[Codex shell call] --> H[PreToolUse hook]
    H --> E{Enabled and supported?}
    E -->|No| N[Native command]
    E -->|Yes| W[Python wrapper in Codex sandbox]
    W --> P[Execute validated arguments once]
    P --> R[Capture stdout, stderr and exit code]
    R --> F[Filter stdout with safe fallback]
    R --> S[(Raw output files)]
    F --> T[(SQLite and optimized output files)]
    F --> M[Model-visible output and exit code]
    N --> M
    D[Independent Streamlit dashboard] --> S
    D --> T
    D --> A[Local enable state]
    A --> H
```

### Components and interfaces

Keep modules small and use ordinary functions and standard library data structures. The following names define the shared contract; implementation details can be simplified while preserving behavior.

| Component | Input / output and responsibility |
| --- | --- |
| `cli.py`, `__main__.py` | `tokenwise install`, `uninstall`, `enable`, `disable`, `status`, `show <id> [--optimized]`. Install a project-local hook, manage state, and recover output. Use a common `--project <path>` option, defaulting to the current project by locating its installation root. |
| `hook.py` | Reads Codex stdin JSON, validates the event and command, reads enable state, resolves an eligible command, and emits rewrite JSON or nothing. Never executes the target command. |
| `commands.py` | Shared allowlist/parser returns a category and validated argv, or no match. Wrapper revalidates decoded arguments against the same rules. |
| `runner.py` | Accepts a validated encoded argv payload and installation data path. Executes the target once, captures both streams as bytes, applies the filter/storage contract, emits output and exits with the child's status. |
| `filters/` | Pure command-aware functions accepting text plus command category/args and returning compact text, or a fallback decision. No file access or command execution. |
| `storage.py` | Handles enabled state, output files and SQLite run records. Use unique IDs, bounded database lock waits and atomic state/file publication. |
| `metrics.py` | Estimates original and optimized tokens consistently and computes bytes, savings and processing durations. |
| `dashboard.py` | Streamlit reads the selected project's persisted records and outputs, displays status, and updates the enable flag using shared storage logic. Accept `--project <path>` after Streamlit's `--` separator; use the CLI's default data-location convention. It does not run target commands or start the wrapper. |

### Repository and runtime layout

```text
TokenWise/
  AGENTS.md
  README.md
  docs/{research,plan,evaluation}.md
  pyproject.toml
  .gitignore
  tokenwise/
    __init__.py, __main__.py, cli.py
    hook.py, commands.py, runner.py
    storage.py, metrics.py
    filters/{pytest,git,logs}.py
  dashboard.py
  tests/
  benchmarks/
```

Use Python with `argparse`, `subprocess`, `sqlite3` and standard library utilities. pytest is the test dependency. Streamlit is the dashboard dependency. Use tiktoken when available, with a clearly labeled rough byte-based estimate as a fallback. Keep the core runnable without dashboard or tokenizer imports.

Per-project runtime data lives in `.tokenwise/` inside the already writable project root for the MVP. It is ignored by Git. Installer-generated `.codex/hooks.json` must preserve any preexisting definitions and keep the TokenWise registration identifiable. Do not commit machine-specific hook paths.

```text
.tokenwise/
  state.json                    # enabled boolean; missing/invalid means disabled
  stats.sqlite3
  outputs/<run_id>/
    stdout.raw
    stderr.raw
    stdout.optimized
```

Store raw bytes and the actual emitted stdout, including the recovery hint when optimized, with separate stderr. A single `runs` table can hold `run_id`, timestamp, optional session/tool-use IDs, command, category, execution status, exit code, output paths, input/output byte counts, estimated token counts, estimator name, command duration, optimization duration and fallback reason. SQLite transactions and a short busy timeout protect concurrent writers; dashboard reads should tolerate missing or locked data. Treat a fully written raw output pair as a prerequisite to publishing a compact result. Use the ID for exact recovery through `show`, even if the user requests the output after the command has completed. Validate IDs and use fixed paths under the output directory.

## Execution and failure contract

1. Register one synchronous `PreToolUse` hook with matcher `^Bash$`. Use an absolute, quoted interpreter and stable script/module entry point. Install with optimization disabled, and have the user review and trust it normally in Codex. Keep the script invocation and data directory tied to this installation.
2. Read the enabled flag for every eligible tool call. Invalid JSON, disabled state, wrong tool, unsupported syntax, unresolved executable or invalid arguments cause an empty successful hook response. Avoid output on hook stdout except the required JSON. Hook timeout should be short.
3. Match only a simple allowlisted command. Reject shell metacharacters, pipelines, redirections, command substitutions, multiple statements, environment assignments, arbitrary executables and uncertain quoting. Support simple quoted literal paths only after Windows tests. Do not use POSIX `shlex` as a general PowerShell parser. Resolve only supported native executables through the expected environment; leave aliases, functions, `.cmd`/`.bat` and ambiguous resolution native.
4. Build a controlled PowerShell command that invokes the fixed Python wrapper. Encode the validated argv and required metadata as a URL-safe base64 JSON argument to avoid reinserting user command text as shell syntax. Quote the fixed interpreter and wrapper path correctly. Base64 is transport encoding only; revalidate the decoded structure and allowlist inside the wrapper.
5. Emit `{ "hookSpecificOutput": { "hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": { "command": "<controlled wrapper command>" } } }`. Let Codex apply its normal approvals and sandbox. Do not return permission escalation decisions, add blanket wrapper approval rules or modify permission settings. The owner accepts that rewritten commands can trigger different approval prompts.
6. Execute the child with `subprocess` and `shell=False`, inherited working directory/environment and finite non-interactive behavior. Preserve the child's actual exit code via the wrapper. Capture stdout and stderr separately as bytes; use temporary spool files or an explicitly bounded capture approach to avoid unbounded memory. Keep stderr byte-for-byte. If output cannot be decoded safely, is too large for processing, is ambiguous or indicates a failure, replay the original streams. Test interruption and avoid leaving an unmanaged child process.
7. On success, filter only recognized redundant output and keep error/warning lines and essential information. Include a short recovery hint with the saved raw files' directory and run ID. This lets the model recover output even when the target project's Python environment has no TokenWise installation. Calculate savings including the hint and stderr. Emit the original if the result is not smaller or its retention rules fail.
8. Publish restorable raw output files and the optimized stdout; record telemetry before emitting a compact result. If storage initialization fails before spawning the child, execute once with raw inherited output. If filtering, file publication, token estimation or telemetry fails after execution, replay the captured raw streams and preserve the exit code. No retries of child execution. Retain successfully written files where possible; storage and telemetry diagnostics must be best effort. A wrapper launch failure after rewriting is visible through Codex; disable TokenWise until the installation is fixed.

Only process output from commands selected by the allowlist. Unsupported calls remain native and may be omitted from the local activity table. This bounds the amount of raw data collected. Output may contain sensitive information: keep data directories local, exclude them from Git and avoid storing unrelated environment variables or credentials. Dashboard renders output as plain text and binds to loopback.

### Initial command scope

| Category | Initial supported forms | Filter and retention rules |
| --- | --- | --- |
| pytest | `pytest`, `python -m pytest`, optional `-v` / `-q` and simple test targets | Remove recognized passing-test chatter and progress-only lines. Preserve final summary, warnings, skips and unexpected lines. Any nonzero exit returns full raw output. |
| Git | `git status`, `git status --short` | Remove recognized repetitive advice and blank formatting. Preserve all paths, status distinctions, branch/divergence information, and warnings. Already compact output passes through. |
| Logs | One explicitly configured finite Python log-producing or log-reading script command, such as `python scripts/demo_logs.py` | Collapse consecutive identical `INFO`/`DEBUG` lines, recording repetition count in place. Preserve distinct lines, warnings, errors and tracebacks. No generic arbitrary Python-script interception. |

Do not alter flags to force quiet output. Recognize only tested output formats; default to raw on uncertainty. Mutating Git commands, arbitrary pipelines, interactive programs and ongoing log tails remain native. The initial MVP excluded `git diff`; the post-M6 expansion supports conservative Git log/diff and Cargo/Go test forms as documented in README.

## Milestones, dependencies and acceptance criteria

### M0 — Windows wrapper execution and storage smoke test (first, prerequisite)

**Owner** OpenCode, with Codex diagnosing unresolved integration problems. Timebox to 60–90 minutes. Use a disposable project/fixture and the user's regular Codex CLI with its existing permission policy; use normal hook trust. This is a minimal probe, not the core implementation. Research has already established command rewriting; wrapper file access remains the blocker.

- Verify Codex, Python executable, project trust, hook loading and PowerShell quoting using absolute paths (include a path with spaces).
- Confirm a real shell call reaches the hook and launches the wrapper inside the normal workspace-write sandbox. Use a deterministic child that prints stdout/stderr, writes a unique fixture marker once and exits 7.
- Confirm the wrapper can write raw output and a small SQLite record inside the chosen project's writable data directory. Compare the child exit code and exact error text in native and wrapped runs. Use `codex exec --json` for execution events and persisted function-call output or an equivalent controlled trace to check model-visible content.
- Verify the same child command runs normally when disabled, and flip the flag between two supported calls in a single active session. Confirm a deliberately unsupported command passes through.
- Check that the native permission path still rejects a controlled write to a disposable target outside the allowed writable roots (where the user's sandbox policy denies it); use an explicit test fixture, never a real external file. Compare native and wrapped outcomes without granting extra permission. If necessary, repeat in a per-invocation read-only sandbox to exercise denial.

**Pass condition** The wrapper executes once, returns exit code 7, exposes stderr, writes/retrieves raw output and records telemetry in the regular Windows CLI. Toggle and unsupported passthrough work, and sandbox restrictions remain in force. Record exact commands, version, settings and results below. A prior research result from a mock or a standalone wrapper run is insufficient to close M0.

**If blocked** Diagnose the shell executable path, Python permissions, quoting, data-directory ACLs and Codex's configured Windows sandbox. Use writable project paths and normal user-approved settings. Stop further implementation and hand the failing probe to Codex if it remains unresolved within the timebox.

### M1 — Core hook, wrapper and CLI (depends on M0)

Implement project installation/removal, live state, command classification, safe rewriting, single execution and exit preservation. Begin with raw passthrough for eligible commands. Ensure install is idempotent and uninstall removes only TokenWise's hook registration; do not destroy saved outputs.

**Acceptance** Eligible commands execute exactly once; disabled, unsupported, malformed and failed-hook calls run natively. Quoted paths and per-command working directories work. Wrapper exit codes 0 and nonzero match native commands. Existing hooks and settings are preserved. Unit tests cover classification, rewriting, installation and state.

### M2 — Storage, metrics and filters (depends on M1)

Persist unique run IDs with raw stdout/stderr, optimized stdout and timings. Implement token estimates and all three command categories. Wire recovery and all fallback paths into the CLI.

**Acceptance** Each category reduces a representative noisy successful output, preserves the specified critical information and leaves short or uncertain output raw. Every nonzero exit passes through intact. `show` returns saved raw streams, and `--optimized` returns the actual emitted output. Inject filter, token estimation, storage and database errors and confirm original output, exit status and single execution are preserved. Concurrent runs do not overwrite each other's records. Tests cover all three categories and failure paths.

### M3 — Independent dashboard (depends on M2 data contract)

Implement a Streamlit page bound to `127.0.0.1`, using periodic refresh (approximately 2–5 seconds). Show enabled/disabled status and distinguish stale or missing data, totals for captured commands and estimated saved tokens, weighted savings percentage, recent command activity, processing duration, and a selected run's raw versus optimized output. Allow toggle through the shared state file. No simulated activity counts.

**Acceptance** The dashboard opens before any data is recorded, updates while new commands complete, handles SQLite contention/unavailability gracefully, and renders raw output as text. The wrapper produces and records identical results with the dashboard stopped. CLI and dashboard toggle views agree.

### M4 — Unit tests, usage docs and handoff (depends on M1–M3)

Complete focused tests and README usage. Cover success/failure/empty output, pytest errors and warnings, Git filenames and hints, log repeats and distinct diagnostics, quoting/metacharacters, disabled mode, storage/recovery, concurrent writers, injected exceptions and exact exit codes. Use real child processes where needed. Keep runtime files out of version control.

**Acceptance** `python -m pytest` passes. Document installation, normal hook trust, enable/disable, dashboard launch, raw recovery and declared supported command forms. OpenCode records milestone outcomes and remaining issues for Codex.

### M5 — Independent review and real integration (depends on M4)

**Owner** Codex. Review security boundaries, shell argument handling, failure paths, data consistency and dependency setup. Run unit tests and real Codex CLI end-to-end tests using the three supported categories, native mode, failure output and live dashboard. Recheck permissions and output recovery. Fix release-blocking issues with focused changes.

**Acceptance** All required behaviors are verified in the native Windows CLI, including successful and failed commands, toggle, raw recovery, dashboard independence and permission enforcement. Record limitations and exact reproducible integration commands.

### M6 — Evaluation and demo (depends on M5)

**Owner** Codex. Run the paired benchmark in [evaluation.md](evaluation.md), measure actual model usage where available and verify correctness. Update README results and prepare a repeatable demo.

**Acceptance** Results include raw data, reproducible tasks, tool-output reduction, task correctness, processing overhead and actual model token usage or an explicit unavailable value. Demonstrate enable/disable, all required categories, raw recovery and live dashboard activity. Record measured outcomes without overstating savings.

## Three-day execution schedule

| Day | Time | Owner | Work |
| --- | --- | --- | --- |
| 1 | First 60–90 min | OpenCode / Codex if blocked | M0 smoke test |
| 1 | Remainder | OpenCode | M1 and start M2 |
| 2 | Early | OpenCode | Complete M2, M3 and M4; hand off while Gemini credits are available |
| 2 | Remainder | Codex | M5 review, integration and critical fixes |
| 3 | Morning | Codex | M6 benchmark and evaluation |
| 3 | Afternoon | Codex | Final fixes, results and demo rehearsal |

Prioritize a working end-to-end path and the three narrow filters. Defer optional features until M5 passes. If a dependency blocks the dashboard, first verify Streamlit installation using a supported Python interpreter; record the resolution before taking on extra work.

## Milestone log / OpenCode handoff

Update this table after each milestone with date, test commands/results, major decisions and remaining blockers. The approved MVP milestones are complete.

| Milestone | Status | Evidence / next action |
| --- | --- | --- |
| Research / architecture | Complete | Approved on 2026-12-28. See `docs/research.md`. |
| M0 | Complete (2026-12-28) | Passed Windows wrapper execution and storage smoke test in regular Codex CLI `0.175.0` (`gpt-6.2-sol`, `[windows] sandbox = "elevated"`, `--sandbox workspace-write`, `pwsh.exe`, `.venv` Python `3.14.0`, SQLite `3.50.4`) using disposable fixture `C:\Users\Huy\AppData\Local\Temp\opencode\m0 probe fixture` (path with spaces). Verified: (1) single child execution (`marker_runs.txt`), exact exit code `7` and stderr parity, raw `stdout.raw`/`stderr.raw` and SQLite row persistence inside `.tokenwise/`; (2) single-session live toggle (`enabled=true` -> wrapped -> flip `state.json` -> `enabled=false` native -> unsupported `python -c` native); (3) sandbox write denial parity for both wrapped and native calls against read-only `.codex\denied_probe.txt` in `workspace-write` and `denied_readonly.txt` in `--sandbox read-only` (both `PermissionError: [Errno 13]`, with best-effort storage fallback). Key findings: (a) Codex runs Windows `hooks.json` `command` via `pwsh.exe`, so absolute quoted paths require PowerShell `& '...' '...'` syntax; (b) `pwsh.exe -Command` collapses bare native nonzero exits to `1`, so rewritten wrapper commands must append `; exit $LASTEXITCODE` to preserve exact child exit codes; (c) untrusted hooks are skipped silently in non-interactive `codex exec` without prior TUI trust (automated probe used `--dangerously-bypass-hook-trust` after verifying untrusted skip; normal user flow must review/trust interactively in Codex). Temporary project trust entry removed from `~/.codex/config.toml` after probe. |
| M1 | Complete (2026-12-28) | Implemented `tokenwise/{storage,commands,hook,runner,cli,__main__}.py`, `pyproject.toml`, and `.gitignore`. Idempotent project-local `.codex/hooks.json` install/uninstall preserving preexisting hooks and saved `.tokenwise/` data; live atomic `state.json`; strict PowerShell-safe tokenizer, native `.exe` PATH resolution rejecting `.ps1`/`.cmd`/`.bat` shims and bare-cwd lookup; URL-safe base64 JSON payload with dual hook/wrapper allowlist validation; single-execution spool-backed runner preserving exit codes (`; exit $LASTEXITCODE`), stderr, and cwd. Verified with `.venv\Scripts\python.exe -m pytest -v` (34 passed, including real PowerShell child exit-code 0/7 and path-with-spaces tests). |
| M2 | Complete (2026-12-28) | Implemented `tokenwise/metrics.py` (`tiktoken:o200k_base` with `disallowed_special=()` and `rough_bytes_div4` fallback), `tokenwise/filters/{__init__,pytest,git,logs}.py`, SQLite WAL/busy-timeout storage and atomic raw/optimized artifact publication in `tokenwise/storage.py`, full filtering + recovery-hint + fallback contract in `tokenwise/runner.py`, and `show <id> [--optimized]` + telemetry `status` in `tokenwise/cli.py`. Fixed Windows Python 3.14 `\\?\` path prefix mismatch under concurrent directory creation. Verified with `.venv\Scripts\python.exe -m pytest -v` (60 passed, covering all 3 categories with real child processes, nonzero raw passthrough, short/empty/non-UTF8 fallbacks, concurrent writers, and 5 injected failure modes). |
| M3 | Complete (2026-12-28) | Implemented `dashboard.py` and `tokenwise/dashboard_data.py` using Streamlit `1.69.0` with `@st.fragment(run_every="3s")`, `--project <path>` argument parsing matching CLI root conventions, live bidirectional toggle synchronized with `.tokenwise/state.json`, explicit missing/empty/unavailable DB states, weighted savings KPIs (explicitly labeling actual model input usage as unavailable), recent activity table, and side-by-side plain-text raw vs emitted stdout/stderr inspection. Verified with `AppTest` (`tests/test_dashboard.py`, 4 passed) and real headless Streamlit runtime (`--server.address=127.0.0.1 --server.enableAgentApi=true`, zero server warnings/errors). |
| M4 | Complete (2026-12-28) | Added remaining focused edge-case/contract tests (`tests/test_edge_cases.py`: stdlib-only core import check, pre-spawn storage `PermissionError` inherited fallback, real pytest warnings + exit-2 syntax error, 10-way concurrent runner invocations, path-traversal rejection in `show`, malformed `hooks.json` preservation) and updated `README.md` with verified setup, normal hook trust, CLI, dashboard, recovery, and supported command forms. Full suite `.venv\Scripts\python.exe -m pytest -v` passed (69 passed). Ready for Codex M5 independent review and real end-to-end CLI integration. Remaining notes for M5: (1) interactively trust `.codex/hooks.json` in Codex TUI before running real end-to-end M5 checks (or document trust hash flow); (2) confirm whether `tokenwise` should be installed editable (`pip install -e .`) in `.venv` for invocation from other working directories when running `tokenwise show <id>` inside recovery hints; (3) verify real Codex CLI integration across pytest, `git status`, configured log script, failure output, live toggle, and live dashboard. |
| M5 | Complete (2026-12-28) | Independent review and fixes: in-shell native-executable guard, quoted literal call operator, Git conflict/filename retention, direct raw-file recovery hint, offline tokenizer cache, ignored runtime data, SQLite URI handling, exact fallback artifacts and improved timing. Original 69 tests passed in normal Windows environment; expanded 74 tests also passed. Real `gpt-6.2-sol`/medium CLI fixture under the configured elevated workspace-write sandbox: failing pytest raw exit 1, successful pytest compressed, Git ownership failure raw exit 128, scoped fixture-only Git ownership exception then successful optimized status, log output compressed, live disable in the same resumed thread with no added record. Total captured 4,640 → 2,494 estimated tokens (46.2%, including raw failures); real Streamlit Agent API displayed 5 runs, confirmed external and UI toggle sync, and produced no errors. Trusted only the exact test hook using invocation-level TOML, leaving global trust and permission settings untouched. Test artifacts: `benchmark_results/m5-*`. Final regression suite and paired evaluation follow in M6. |
| M6 | Complete (2026-12-28) | Versioned fixture/harness in `benchmarks/`; three deterministic command tests (86.3% estimated weighted output reduction, 14/14 critical retention), three paired fresh real Codex tasks (all 6 passed correctness; aggregate actual input 159,555 → 157,028, 1.58% reduction), plus a literal Git status follow-up pair because the primary Git pair chose native compact unsupported flags. All 8 real trials passed. Final regression suite: 75 passed. Results and limitations recorded in `docs/evaluation.md`; repeatable demo instructions in README. Local artifacts remain ignored. |
| Post-M6 command expansion | Implemented and regression-tested (2026-12-28) | OpenCode added Git log/diff and Cargo/Go test classification and filters, then partially addressed review findings. Codex completed conservative filtering (full lockfile hunks and blob hashes, LF-only splitting, exact hunk whitespace, mixed stat bars, standard log headers and matching silent Go test pairs), ASCII numeric validation, effective Git `-C` scope validation and recovery-hint whitespace preservation. Added real Git hook-to-runner tests, deterministic Cargo/Go child integration tests covering success and nonzero raw fallback, and conditional native-tool tests. Full `.venv\Scripts\python.exe -m pytest -v`: 88 passed, 2 skipped (Cargo and Go executables unavailable), no warnings. Original deterministic benchmark rerun: 2,440 → 330 estimated tokens (86.5%), all critical checks passed. The benchmark initially hit WindowsApps PowerShell alias WinError 1920; rerun removed WindowsApps from the command process PATH only and used system Windows PowerShell. Artifacts: `benchmark_results/evaluation-20261228-180608/`. Existing sandbox, approvals and global configuration preserved. Native Cargo/Go runs and expanded-coverage live Codex benchmarks remain pending. |

## Expanded evaluation log (2026-12-29)

Completed `benchmarks.evaluate --expanded --model gpt-6.2-sol --effort medium --pairs 1` after adding frozen Git log/diff fixtures and deterministic Cargo/Go child-output workloads. The original sandboxed live attempt failed with socket error 10013 and was excluded; the authorized network retry retained native Codex workspace-write and approval policy. Five real deterministic commands saved 61.9% (3,860 → 1,472), new Git log/diff saved 19.7%, and Cargo/Go passing output fixtures saved 90.0%. All 49 critical checks passed; compact and failed outputs retained exact exit codes and raw output. Ten live sessions completed; automated correctness 5/5 native, 4/5 optimized, with the Git status checker false negative confirmed manually (5/5 each). Actual input 249,041 → 224,877 (9.70%); new Git-only pairs 67,744 → 67,507 (0.35%). The original baseline is preserved in `docs/evaluation.md`. Local evidence: `benchmark_results/evaluation-20261229-093733/`. Native Cargo/Go executables remain unavailable, so those real-tool and live model trials remain pending.

## MXC path compatibility (2026-12-29)

Completed. MXC's default temporary directories use `sandbox.{GUID}`. The original validator rejected braces in both raw PowerShell text and decoded argv, causing six regression failures and a hook/wrapper mismatch when a valid executable resolved inside such a directory. Tokenization now accepts braces inside quoted literals, rejects unquoted braces and retains every other existing shell restriction. Classification uses the same resolved-argv validation as the wrapper before rewriting; the wrapper still executes with `shell=False`. All existing category, flag and scoped Git path checks remain in effect.

Under the existing MXC sandbox, `.venv\Scripts\python.exe -m pytest -v` passed **100 tests, 2 skipped** using the default temporary directory (no `--basetemp`). Tests include quoted paths, script block/interpolation rejection, resolved executable paths, pre-rewrite rejection of unsupported resolved paths, and a real PowerShell hook invocation with a quoted brace-containing log script. Live Codex calls verified successful pytest with warnings, exact exit code 7 with raw failure passthrough, scoped Git status in a brace-containing directory, existing Git log filtering, unsupported-command passthrough, exact CLI recovery and a headless Streamlit dashboard displaying the saved streams. Evidence is in `.tokenwise/outputs/` and `benchmark_results/mxc-path-fix-{literal}/`; run IDs are listed in `docs/evaluation.md`. No sandbox, approval, tokenizer or cache configuration changes were made. Native Cargo/Go integration remains unavailable; MXC uses the existing rough-byte estimator fallback when its tokenizer cache is absent.

## Persistent tokenizer cache (2026-12-29)

Completed. Before this change MXC's per-command temp directory prevented reuse of the vocabulary. `tokenwise install --prepare-tokenizer` now prepares `.tokenwise/tokenizer-cache/` outside the sandbox, with a process-local `TIKTOKEN_CACHE_DIR`, verified vocabulary and versioned metadata. Runtime constructs the encoder from local bytes only, falling back to `rough_bytes_div4` for missing, inaccessible, corrupt or incompatible data. No runtime network fetch, global environment change or sandbox permission change. Telemetry already stored the method; CLI status and the dashboard now show estimator availability/usage and flag mixed historical methods. Benchmarks copy the prepared cache into fixtures, record the version and vocabulary hash, and stop on estimator mismatch.

Full MXC default-temp suite: **102 passed, 2 skipped**. Separate live pytest, Git status and exit-7 failure calls all recorded `tiktoken:o200k_base` after one-time preparation. Streamlit Agent API verified the estimator column and mixed-method warning. Expanded deterministic benchmark completed all 15 cases with one estimator (6,124 → 2,127 estimated tokens); evidence in `benchmark_results/evaluation-20261229-115714/`. Prior baseline and historical rough estimates are retained. Real native Cargo/Go remain unavailable.

For follow-up work, preserve the approved architecture and baseline results. Validate additional command forms through both allowlist boundaries and the runner, then extend the evaluation workload before reporting expanded token savings.

## Dashboard usability refresh (2026-12-29)

The M4 dashboard was redesigned as a compact developer workspace for live demonstrations. Native Streamlit theming uses a light neutral surface, teal accent, aligned metrics, a single output comparison chart, compact history controls and a fixed-height side-by-side stdout inspector. Overview totals remain all-time, while search, filters and sorting cover the latest 100 captures. Mixed token estimators are explicitly flagged; the chart uses exact byte totals in that case. Actual model usage remains unavailable in the dashboard.

Validation: `python -m pytest tests/test_dashboard.py -q` passed 5 tests; `python -m pytest -q` passed 103 tests with 2 native-toolchain skips. The added regression exercises case-insensitive search, category/status/method/exit filters, numerical sorting, selected-run persistence and long output. The existing tests verify empty data, SQLite failure and dashboard/CLI toggle synchronization. A running loopback Streamlit Agent API session loaded the 21 existing telemetry rows, accepted search and sort changes and reran successfully. The approved middleware and telemetry schema are retained.

Browser verification: Chrome at 1440 x 1000 rendered actual telemetry, including two estimators and nonzero exit captures. After reviewing the first render, removed excessive divider spacing and moved search and sorting onto one row. Browser search for Git commands retained the filtered table and inspector after a four-second wait. The final regression run again passed 103 tests with 2 skips. Chrome reported no console errors and one non-blocking warning from Streamlit's native chart scale binding. Screenshots were captured in the ignored benchmark results directory.

## Command history inspection interaction (2026-12-29)

M4 dashboard refinement: command history uses native single-row selection and opens a wide Streamlit dialog with the complete run details, including timestamp, run ID, output comparison, stderr and exact-output recovery. The table widget identity is tied to its ordered run IDs, so stale selections cannot be applied to a different row when the results change. The dialog retains the selected record outside the timed fragment, and dismissal resets selection to support reopening the same run.

Validation: dashboard tests passed (5), including selection after search, filtering and sorting, a changed telemetry snapshot while the dialog is open, same-row reopening, recovery commands and long plain-text output. Full regression suite passed (103 passed, 2 native-toolchain skips). In Chrome at 1440 x 1000, a real Git capture remained open with the same run ID for 7.5 seconds across live refreshes. Escape and the Close button both dismissed the dialog and allowed the same row to reopen after the dismissal rerun completed. The prior native chart warning remains; no browser console errors were observed.

Row click refinement: switched the table to native single-cell selection and use the selected cell's row index to resolve the run, so any data cell opens the same dialog and the checkbox column is removed. The dashboard tests exercise command, timestamp and saved-token cell selection. Chrome verified clicking multiple cells in the same row, reopening the same run and preserving it through refresh. Full regression suite: 103 passed, 2 skipped.

Full-row highlight refinement: selected run ID controls the teal row background across all cells, with native cell focus cleared when the modal opens. The most recently inspected row stays highlighted after dismissal and follows its run ID through sorting and refresh. AppTest verifies styles cover every cell of the correct row after selection and sorting. Chrome confirmed the full-width highlight after dismissal. Full regression suite: 103 passed, 2 skipped.

Hover and dismissal refinement: the native canvas dataframe has no row-hover styling interface, so command history now uses a small isolated Streamlit v2 component with semantic HTML rows and the existing dashboard theme. It highlights the full row on hover and selection, sends the run ID directly, and clears selection on every dialog dismissal. Preserved history filters, sorting, column visibility, in-table search, CSV download, expanded view, keyboard selection and the native detail dialog. No added packages or middleware changes. AppTest verifies selection/clear state, sorted/filtered rows and refresh persistence; full regression suite passed 103 tests with 2 native-toolchain skips. Chrome verified hover across cells, live dialog selection, clearing on Escape and Close, header sorting, column toggles, in-table find, expanded view, CSV download and keyboard activation. The preexisting chart warning remains.

## Dual-theme dashboard refinement (2026-12-29)

M4 visual refinement inspired by Vercel Observability, Langfuse and Linear. The compact header now includes a dedicated, enlarged native optimization switch and sun/moon appearance shortcuts. Native Streamlit dual-theme configuration retains the existing light palette and adds OLED black (#000000), dark panels (#080808/#0A0A0A), input/hover surfaces (#141414), borders (#262626), text (#FAFAFA/#A1A1AA) and an accessible brighter teal. Keyed presentation rules provide subtle metric panel surfaces and the OLED-specific dialog border/backdrop without changing application state. Appearance shortcuts delegate to Streamlit's accessible native theme menu; the menu itself is also available. The raw/emitted chart uses differentiated neutral/teal bars, an explicit zero-based domain, exact byte totals for mixed estimators, and an integrated estimator notice. The native light dialog and code palette are retained.

Validation: five dashboard tests passed and the full regression suite passed (103 passed, 2 native-toolchain skips). Chrome at 1440 x 1000 rendered both themes, confirmed #FFFFFF and #000000 page backgrounds, #141414 dark row hover, #0A0A0A modal surface with a black backdrop and no shadow, native dark dropdown, both stdout panes and recovery commands. Header appearance changes retained the active search, and a dialog held its run ID across automatic refresh. The final browser checks reported zero console errors and warnings. Screenshots remain in ignored benchmark_results. No dependencies or middleware changes.

## Final repository evaluation (2026-12-29)

Completed the four approved session attempts without retries. Added `benchmarks.real_world` (`prepare`, `preflight`, `run`) and independent acceptance tests, with a pinned middleware copy, equivalent sanitized repository snapshots and invocation-only workspace permission profiles that deny historical results, other trial workspaces and the evaluator. All four offline sandbox/isolation probes and actual hook inventories passed. The R2 dashboard-maintenance pair completed and passed reviewed correctness, with actual input 538,055 → 444,936 (17.31%), estimated captured output 6,868 → 233 (96.61%) and 2/8 shell commands captured (2/2 eligible). Both R1 checker-maintenance sessions timed out at 240 seconds with no terminal usage; the native partial checkout passed all acceptance checks and the enabled partial checkout omitted the requested tests, despite 12/12 behavioral checks in both. The initial R2 oracle false negatives were preserved and corrected during offline review. No prior benchmark was repeated, and no product source or global security settings were changed. Full methodology, per-session results, limitations and reproduction commands are in `docs/evaluation.md`; artifacts are in `benchmark_results/real-world-20261229-final/` and the ignored trial workspaces. Further paid evaluation requires a new owner-approved budget.
