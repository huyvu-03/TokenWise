# TokenWise

TokenWise is a lightweight, toggleable context-optimization middleware for Codex CLI on Windows PowerShell. It uses a project-local `PreToolUse` hook and Python command wrapper to deterministically filter verbose output from supported commands while preserving exact exit codes, stderr, native Codex sandbox/permission enforcement, and recoverable raw outputs.

## Current status

Milestones **M0–M6** are complete, including independent review, real Codex CLI integration, live dashboard verification and paired end-to-end evaluation. The tested environment is Codex CLI 0.175.0, Python 3.14.0 and Streamlit 1.69.0 on Windows.

## Evaluation results

| Measurement | Verified result |
| --- | ---: |
| Deterministic estimated output reduction (three supported commands) | **86.3%** (2,440 → 334 tokens) |
| Actual model input reduction (three primary paired tasks) | **1.58%** (159,555 → 157,028 tokens) |
| Real-model task correctness | **3/3 native, 3/3 enabled** |
| Critical diagnostic retention (deterministic fixtures) | **14/14** |
| Final regression suite | **75 passed** |

Each primary task had one paired trial, with an additional controlled Git pair. The wrapper adds measurable startup and processing time. The full results, raw-output coverage, cache metrics and limitations are documented in [evaluation.md](docs/evaluation.md). Estimates do not establish proportional ChatGPT allowance savings.

## Setup

TokenWise's core middleware (`hook`, `runner`, `cli`, `filters`, `storage`, `metrics`) uses the Python standard library and runs without Streamlit or `tiktoken`. Optional packages enable accurate local token estimation (`tiktoken`), the local dashboard (`streamlit`), and unit tests (`pytest`):

```powershell
# Activate or use your project virtual environment (Python 3.11+)
.\.venv\Scripts\python.exe -m pip install -e ".[dashboard,tokenizer,dev]"
# Optional: prewarm the token encoding cache once during setup.
.\.venv\Scripts\python.exe -c "import tiktoken; tiktoken.get_encoding('o200k_base')"
```

You can also run TokenWise directly from a checkout without editable installation by invoking `.\.venv\Scripts\python.exe -m tokenwise ...` from the repository root (installed hooks point to absolute interpreter and script paths).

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

### 6. Uninstall

```powershell
tokenwise uninstall --project C:\path\to\target-repo
```

`uninstall` removes only TokenWise's registration from `.codex/hooks.json` while preserving preexisting hooks and all saved outputs/telemetry under `.tokenwise/`.

## Supported command scope

TokenWise intentionally keeps its initial allowlist narrow and validates arguments at both hook and wrapper boundaries:

| Category | Supported forms | Filtering behavior |
| --- | --- | --- |
| **pytest** | `pytest`, `python -m pytest`, optional `-v` / `-q`, simple test targets (including quoted paths) | Removes recognized passing-test chatter and pure-dot progress lines. Preserves final summary, warnings, skips, xfails, and unexpected lines. Any nonzero exit returns full raw output. |
| **Git** | `git status`, `git status --short`, with optional project-scoped `-C <path>` and/or `-c safe.directory=<path>` | Removes recognized repetitive Git advice hints and blank formatting lines. Preserves all paths, status distinctions, branch/divergence lines, and warnings. Already-compact output (including `--short`) passes through raw. |
| **Logs** | Explicitly configured finite Python scripts (`python <configured_script.py>`) | Collapses consecutive identical `INFO`/`DEBUG` lines in place with `(repeated N times)`. Preserves distinct lines, `WARNING`, `ERROR`, `CRITICAL`, and tracebacks. |

All other commands — including pipelines, redirections, command substitutions, shell metacharacters, environment assignments, `.ps1`/`.cmd`/`.bat` shims, `git diff`, mutating Git commands, unsupported pytest flags, and unconfigured Python scripts — remain completely native.

## Safety and telemetry notes

- **Single execution & exact exit codes:** Eligible commands execute once with `shell=False` inside Codex's normal sandbox/approval path. Nonzero exits always emit raw stdout/stderr verbatim and propagate the exact child exit code.
- **Raw-first recovery & safe fallback:** Complete `stdout.raw` and `stderr.raw` files are published before any compact output is emitted. Filter, token-estimation, storage, or SQLite failures fall back cleanly to raw output without re-running the child command.
- **Local-only runtime artifacts:** Runtime state (`state.json`), SQLite telemetry (`stats.sqlite3`), and saved outputs (`outputs/<run_id>/`) stay local inside `.tokenwise/` (ignored by Git). The dashboard binds to `127.0.0.1` and renders command outputs as plain text.
- **Estimated vs. actual token savings:** TokenWise reports local estimated tool-output token reductions (`tiktoken:o200k_base` when installed, or `rough_bytes_div4` fallback), calculated including recovery hints and stderr. Actual model input token usage is reported separately during paired evaluation and labeled unavailable in local hook telemetry.

## Running unit tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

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
