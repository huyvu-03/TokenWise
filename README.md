# TokenWise

TokenWise is a lightweight, toggleable context-optimization middleware for Codex CLI on Windows PowerShell. It uses a project-local `PreToolUse` hook and Python command wrapper to deterministically filter verbose output from supported commands while preserving exact exit codes, stderr, native Codex sandbox/permission enforcement, and recoverable raw outputs.

## Current status

Milestones **M0–M6** are complete, including independent review, real Codex CLI integration, live dashboard verification and paired end-to-end evaluation. The tested environment is Codex CLI 0.175.0, Python 3.14.0 and Streamlit 1.69.0 on Windows. The subsequent path-compatibility update also passes the full suite and live command integration under Codex's MXC sandbox.

## Evaluation results

| Measurement | Verified result |
| --- | ---: |
| Deterministic estimated output reduction (original three MVP workloads) | **86.3%** (2,440 → 334 tokens) |
| Actual model input reduction (three primary paired tasks) | **1.58%** (159,555 → 157,028 tokens) |
| Real-model task correctness | **3/3 native, 3/3 enabled** |
| Critical diagnostic retention (deterministic fixtures) | **14/14** |
| Latest regression suite (MXC default temp directory) | **102 passed, 2 skipped** |

Each original primary task had one paired trial, with an additional controlled Git pair. The wrapper adds measurable startup and processing time. The full results, raw-output coverage, cache metrics and limitations are documented in [evaluation.md](docs/evaluation.md). Estimates do not establish proportional ChatGPT allowance savings.

### Expanded evaluation (2026-12-29)

| Measurement | Verified result |
| --- | ---: |
| Five real deterministic commands | **61.9%** estimated reduction (3,860 → 1,472 tokens) |
| New Git log/diff workloads | **19.7%** estimated reduction |
| Cargo/Go passing output fixtures | **90.0%** estimated reduction (native toolchains unavailable) |
| Actual model input across five paired tasks | **9.70%** reduction (249,041 → 224,877 tokens) |
| Actual model input, new Git pairs only | **0.35%** reduction |
| Critical retention across deterministic and fixture cases | **49/49** |
| Live task correctness | **5/5 native, 4/5 enabled automated; 5/5 each after manual review** |

The original three workloads retained 86.4% estimated reduction. The aggregate model comparison includes a difference in pytest tool-call count; the new Git pairs each used identical literal commands. The enabled Git status answer passed manual review after the frozen checker rejected its correct porcelain notation. Full evidence and reproduction instructions are in [evaluation.md](docs/evaluation.md#expanded-command-evaluation--2026-12-29).

### Real-world repository evaluation (2026-12-29)

Four fresh Codex 0.180.0 sessions were attempted on isolated copies of the TokenWise repository, with one pair per maintenance task. The dashboard inspection pair completed and passed reviewed correctness checks in both conditions. Actual model input decreased from **538,055 to 444,936 tokens (17.31%)**. Two captured verbose pytest commands saved **96.61% of estimated tool-output tokens** (6,868 → 233), covering 2 of 8 enabled shell commands and both eligible commands. Wall time was 185.20 → 178.17 seconds. Both Git checker sessions timed out at 240 seconds with unavailable actual input usage; their partial implementations passed the behavioral oracle, but the enabled checkout lacked requested regression tests. No sessions were retried. The one completed pair is descriptive, and historical synthetic results remain separate. See [evaluation.md](docs/evaluation.md#measured-real-world-repository-evaluation--2026-12-29) for the reviewed oracle results, coverage, isolation and reproduction commands.

## Setup

TokenWise's core middleware (`hook`, `runner`, `cli`, `filters`, `storage`, `metrics`) uses the Python standard library and runs without Streamlit or `tiktoken`. Optional packages enable accurate local token estimation (`tiktoken`), the local dashboard (`streamlit`), and unit tests (`pytest`):

```powershell
# Activate or use your project virtual environment (Python 3.11+)
.\.venv\Scripts\python.exe -m pip install -e ".[dashboard,tokenizer,dev]"
# Optional: prepare the persistent project tokenizer during installation.
.\.venv\Scripts\python.exe -m tokenwise install --prepare-tokenizer
```

You can also run TokenWise directly from a checkout without editable installation by invoking `.\.venv\Scripts\python.exe -m tokenwise ...` from the repository root (installed hooks point to absolute interpreter and script paths).

Run `tokenwise install --prepare-tokenizer` from a normal terminal outside Codex's sandbox when accurate token estimation is desired. This idempotent installation option prepares a checksum-verified vocabulary and encoding metadata in `.tokenwise/tokenizer-cache/`, using a process-local `TIKTOKEN_CACHE_DIR`. It may download the vocabulary once during setup. Command execution loads the verified local data directly and never invokes the network-capable tokenizer loader. If the package, cache, or matching metadata is unavailable, TokenWise uses the existing byte-based estimate. Repeat preparation after upgrading tiktoken. `tokenwise status` reports the available estimator; the dashboard displays the actual method per record and warns when historical estimates use mixed methods.

Once installed, activate the virtual environment and use the shorter `tokenwise` command in place of `python -m tokenwise` (for example, `tokenwise install`, `tokenwise enable`, `tokenwise status`, and `tokenwise disable`).

## Usage

### 1. Install the project-local hook

Run from the target project root, or pass `--project <path>`:

```powershell
tokenwise install --project C:\path\to\target-repo
```

To enable filtering for one or more finite Python log scripts inside the target project, pass `--log-script` (repeatable, relative to the project root):

```powershell
tokenwise install --project C:\path\to\target-repo --log-script scripts/demo_logs.py
```

`install` is idempotent, preserves any preexisting hooks in `.codex/hooks.json`, creates `.tokenwise/`, and starts with optimization **disabled** (`{"enabled": false}`).

The data directory includes a local `.gitignore` to exclude the saved output and database from Git. For target repositories, also exclude generated `.codex/hooks.json` from commits when it contains local machine paths. If Windows Codex runs Git as a separate sandbox identity, Git may reject the repository's ownership; use a narrowly scoped ownership exception for the trusted repository and keep the native security checks enabled.

### 2. Review and trust the hook in Codex

Open Codex interactively in the target project and review/trust the newly registered `PreToolUse` hook using Codex's normal hook trust flow:

```powershell
cd C:\path\to\target-repo
codex
```

> **Note:** Codex does not run untrusted project hooks automatically (in non-interactive `codex exec`, untrusted hooks are skipped unless previously trusted in Codex). TokenWise never modifies `~/.codex/config.toml` or adds blanket approval rules.

### 3. Enable, check status, or disable live

```powershell
tokenwise enable --project C:\path\to\target-repo
tokenwise status --project C:\path\to\target-repo
tokenwise disable --project C:\path\to\target-repo
```

If you run commands from inside the target project (or a subdirectory of it), `--project` is optional and TokenWise automatically locates the project root containing `.tokenwise/` or `.codex/hooks.json`.

Changes to `enable` / `disable` take effect immediately on the next Codex shell call without restarting Codex.

### 4. Recover original or emitted output

Whenever TokenWise optimizes stdout, it appends a short hint with the saved output directory and unique run ID:

```text
TokenWise: raw output in .tokenwise/outputs/<run_id>/ (stdout.raw, stderr.raw)
```

The model can read these files directly, even if the target project's Python environment lacks TokenWise. Recover the exact saved raw stdout/stderr or inspect the exact emitted stdout using the installed CLI:

```powershell
tokenwise show <run_id>
tokenwise show <run_id> --optimized
```

### 5. Launch the independent local dashboard (optional)

The dashboard reads `.tokenwise/` and updates the shared `state.json` toggle. It is completely optional — the wrapper operates identically when the dashboard is stopped.

```powershell
python -m streamlit run dashboard.py --server.address 127.0.0.1
```

To monitor a different target project, pass `--project` after Streamlit's `--` separator:

```powershell
python -m streamlit run dashboard.py --server.address 127.0.0.1 -- --project C:\path\to\target-repo
```

The sun and moon buttons in the header select Streamlit's native light and OLED-black themes. The light theme retains TokenWise's original palette; the dark theme uses black surfaces, subtle borders, and a brighter teal accent. Appearance can also be changed using Streamlit's main menu. The dashboard refreshes every three seconds. The header shows the current optimization state and hook registration; the toggle updates the state for the next eligible Codex command. Overview totals cover all captured runs and distinguish estimated tool-output savings from unavailable actual model input usage. Mixed estimator histories carry a warning and show bytes in the output comparison chart.

Command history shows the latest 100 captures, newest first. Search command text, filter by category, processing status, exit outcome or estimation method, and sort by time, estimated tokens saved or reduction percentage. Hover over a history row to highlight it, then click anywhere in the row to open its command details in a wide dialog. The selection highlight clears when the dialog closes. Compare original and emitted stdout in equal-height, scrollable text panes, inspect stderr and timing, and copy the exact-output recovery commands. The dialog retains the selected run ID during live refreshes. Close it to return to the filtered history and select another row.

### 6. Uninstall

```powershell
tokenwise uninstall --project C:\path\to\target-repo
```

`uninstall` removes only TokenWise's registration from `.codex/hooks.json` while preserving preexisting hooks and all saved outputs/telemetry under `.tokenwise/`.

## Supported command scope

TokenWise keeps a conservative allowlist and validates arguments at both hook and wrapper boundaries:

| Category | Supported forms | Filtering behavior |
| --- | --- | --- |
| **pytest** | `pytest`, `python -m pytest`, optional `-v` / `-q`, simple test targets (including quoted paths) | Removes recognized passing-test chatter and pure-dot progress lines. Preserves final summary, warnings, skips, xfails, and unexpected lines. Any nonzero exit returns full raw output. |
| **Git** | `git status [--short]`, `git log` (`-n N`, `-N`, `--max-count=N`, `--stat`, `--oneline`, `--name-status`, `--name-only`, `--no-merges`, `--first-parent`), and `git diff` (`--staged`/`--cached`, `--stat`, `--name-status`, `--name-only`); simple refs/paths and optional project-scoped `-C <path>` and/or `-c safe.directory=<path>` | `status` removes repetitive advice. `log` compacts standard commit headers and preserves messages. `diff` removes redundant file labels, retaining all hunks, lockfile changes, blob hashes and metadata. Single-direction stat bars are compacted with `(+)` or `(-)`; mixed bars retain their proportions. Compact status/log/diff forms pass through raw. |
| **Cargo** | `cargo test` with `--workspace`, `--all-targets`, `--lib`, `--bins`, `--tests`, `--doc`, `--no-fail-fast`, `-q`/`--quiet`, `-p`/`--package`, `--test`, `--bin` and simple test filters | Removes recognized passing-test lines; preserves summaries, ignored tests and diagnostics. |
| **Go** | `go test` (`-v`, `-count`, `-race`, `-short`, `-timeout`, `-run`, simple package paths including `./...`) | Removes adjacent matching RUN/PASS pairs for silent tests; preserves diagnostic attribution, skipped tests, interleaved output and summaries. |
| **Logs** | Explicitly configured finite Python scripts (`python <configured_script.py>`) | Collapses consecutive identical `INFO`/`DEBUG` lines in place with `(repeated N times)`. Preserves distinct lines, `WARNING`, `ERROR`, `CRITICAL`, and tracebacks. |

All other commands — including pipelines, redirections, command substitutions, shell metacharacters, environment assignments, `.ps1`/`.cmd`/`.bat` shims, mutating Git commands, arbitrary `git -c` keys, `git diff --output`/`--ext-diff`, unsupported test flags, `python -c`, and unconfigured Python scripts — remain completely native.

Quote literal paths containing braces, for example `python -m pytest -v 'tests/sandbox.{guid}/test_app.py'` or `git -C 'project {literal}' status`. TokenWise also supports native executables resolved from brace-containing directories on `PATH`, including MXC's temporary directory structure. Unquoted braces, PowerShell script blocks, and interpolation are rejected from rewriting. The hook checks the same resolved-argument allowlist as the wrapper before emitting a rewrite.

## Safety and telemetry notes

- **Single execution & exact exit codes:** Eligible commands execute once with `shell=False` inside Codex's normal sandbox/approval path. Nonzero exits always emit raw stdout/stderr verbatim and propagate the exact child exit code.
- **Command semantics:** Git configuration, repository-defined diff drivers, Cargo build scripts and Go test code retain their native behavior under the existing sandbox. TokenWise never adds `safe.directory` overrides or test flags. Unsupported shell syntax and options run natively.
- **Raw-first recovery & safe fallback:** Complete `stdout.raw` and `stderr.raw` files are published before any compact output is emitted. Filter, token-estimation, storage, or SQLite failures fall back cleanly to raw output without re-running the child command.
- **Local-only runtime artifacts:** Runtime state (`state.json`), SQLite telemetry (`stats.sqlite3`), and saved outputs (`outputs/<run_id>/`) stay local inside `.tokenwise/` (ignored by Git). The dashboard binds to `127.0.0.1` and renders command outputs as plain text.
- **Estimated vs. actual token savings:** TokenWise reports local estimated tool-output token reductions (`tiktoken:o200k_base` when prepared, or `rough_bytes_div4` fallback), calculated including recovery hints and stderr. Actual model input token usage is reported separately during paired evaluation and labeled unavailable in local hook telemetry. Formal benchmarks require the prepared vocabulary, copy it into each fixture and stop on an estimator mismatch.

## Running unit tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Integration tests exercise real Git and the hook/runner/storage pipeline with deterministic Cargo and Go child fixtures. Native Cargo and Go integration tests run when the corresponding installed executables are available; they use dependency-free projects and offline settings. The expanded evaluation includes real Git log/diff trials and Cargo/Go output fixtures. Native Cargo/Go and their live model-usage measurements remain pending.

## Demo

From the TokenWise checkout, use the existing M5 integration fixture to open the dashboard populated with real command results:

```powershell
$demo = (Get-Content .\benchmark_results\m5-discovery.json -Raw | ConvertFrom-Json).fixture
.\.venv\Scripts\python.exe -m streamlit run dashboard.py -- --project $demo
```

For a fresh demo, create a disposable project with the three reproducible workloads:

```powershell
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
$demo = Join-Path $PWD ('benchmark_results\demo-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
& $python -c "import sys; from pathlib import Path; from benchmarks.fixtures import create_fixture; create_fixture(Path(sys.argv[1]), 'smoke')" $demo
& (Join-Path (Split-Path $python) "tokenwise.exe") install --project $demo --log-script scripts/demo_logs.py
& (Join-Path (Split-Path $python) "tokenwise.exe") enable --project $demo
Write-Output $demo
```

Open the dashboard against that project as above. In another terminal from the checkout, activate `.venv` or use the absolute interpreter path, set `$demo` to the printed directory and launch the regular CLI with the fixture-scoped Git ownership exception:

```powershell
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python -c "import subprocess,sys; from pathlib import Path; from benchmarks.evaluate import project_env; root=Path(sys.argv[1]); subprocess.run(['codex'], cwd=root, env=project_env(root), check=True)" $demo
```

Review/trust the TokenWise hook in Codex using `/hooks`. Ask it to run `python -m pytest -v`, fix the intentional failure in `app.py`, rerun the tests, run `git status` and `python scripts/demo_logs.py`. Inspect saved raw output in the dashboard and turn TokenWise off before repeating the log command. The next command should return full native output and add no new capture record. This exercise uses real model calls; dashboard viewing alone uses local data.

## Project documentation

| Document | Purpose |
| --- | --- |
| [AGENTS.md](AGENTS.md) | Shared instructions and agent handoff |
| [Research](docs/research.md) | Local verification, technical references and remaining risks |
| [Implementation plan](docs/plan.md) | Architecture, contracts, milestones and schedule |
| [Evaluation](docs/evaluation.md) | Benchmark tasks, controls and success measures |

Technical references: [RTK](https://github.com/rtk-ai/rtk), [Context Mode](https://github.com/mksglu/context-mode), [Codex Hooks](https://developers.openai.com/codex/hooks).
