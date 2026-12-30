# TokenWise Discover — implementation plan

**Status:** proposed, awaiting owner approval. Planning baseline: `130fdbbbb5804811456fc676419d0bca14804410`, branch `feature/discover`, 2026-12-30. Discover is optional for the presentation. Ship only milestones that pass their gates. No implementation, hook reconfiguration, or model benchmark is authorized by this document.

## 1. Goal and evidence

Discover is an offline, project-scoped analysis of actual shell-command usage. It ranks command families worth investigating for new filters, broader coverage of existing filters, or better reduction in existing filters. The ranked quantity is estimated **observed output volume**, never predicted savings. A high-volume command may have no safely removable content. Actual model input usage remains outside Discover.

### Baseline verified during planning

- `git status --short --branch` showed a clean tracked tree on `feature/discover`, tracking `origin/feature/discover`. `git rev-parse main HEAD` returned the same commit for both. There are no existing Discover product modules, tests or UI. The pre-existing `m5-discovery.json` reference in README concerns hook discovery during MVP validation.
- `.venv\Scripts\python.exe -m pytest -q` returned **103 passed, 2 skipped in 22.40s**. Python 3.14.0 and Codex CLI 0.180.0 are available. The CLI version command emitted sandbox warnings about its temporary alias directory; it still returned the version.
- The local `.tokenwise/stats.sqlite3` contained 41 records with both session and tool-use IDs (27 pytest, 13 Git, one logs; 18 optimized, 14 `fallback_not_smaller`, 8 `fallback_nonzero`, one passthrough). Estimators were split between 33 `tiktoken:o200k_base` rows and 8 `rough_bytes_div4` rows. These counts are a read-only snapshot of mutable local data.
- **Reuse the previous feasibility result supplied by the owner:** 33 matched wrapper executions agreed with SQLite telemetry. This supports exact invocation-ID reconciliation and reuse of persisted wrapper metrics. It does not imply all wrapper executions have a session-log counterpart, or every session result contains complete output. The 33 matched executions and the current 33 tokenizer rows are separate observations.
- The previous feasibility report/fixtures are absent from the current tracked tree. A read-only check of the currently accessible default Codex home found 22 active rollout JSONL files, no archived JSONL files, and no matching wrapper invocation keys. These files predominantly contain Desktop/custom tool calls (and `wait` function calls), rather than CLI `exec_command` records. The earlier 33-pair comparison could not be repeated against this corpus. M2/M6 require validating the CLI schema against available authorized historical CLI rollouts when supplied or accessible. Do not fabricate a recovered sample or infer a native execution from an unsupported tool format.
- `benchmarks/real_world.py` already extracts original command and invocation ID from the encoded wrapper payload and reconciles captures. `docs/evaluation.md` documents exact matches for both R2 wrapper captures, along with the limits of aggregated/truncated CLI output. Those benchmark artifacts are a different JSONL event stream from persisted session rollouts. They are historical evidence only; do not alter or regenerate them.

RTK Discover provides the product inspiration of analyzing command history. RTK's documented hook-rewrite false positives establish why seeing the original command text is insufficient to prove that a command bypassed a wrapper. TokenWise uses its own identity-based reconciliation and conservative volume reporting. [RTK Discover guide](https://github.com/rtk-ai/rtk/blob/develop/docs/guide/analytics/discover.md) · [RTK rewrite reconciliation issue](https://github.com/rtk-ai/rtk/issues/1441)

Codex rollout storage is version-sensitive. The `response_item` function-call and result fields, and the legacy `exec_command_end` event, supply useful schema references. Upstream main can differ from the installed CLI; prefer sanitized local CLI observations and offline fixtures. [Codex response item definitions](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/models.rs) · [Legacy execution event and persistence truncation tests](https://github.com/openai/codex/blob/main/codex-rs/thread-store/src/local/rollout_migration_tests.rs)

## 2. Scope and existing interfaces

| Existing file | Relevant contract and use |
| --- | --- |
| `tokenwise/storage.py` | `RunRecord`, `resolve_project_root`, `get_data_dir`, `get_db_path`, `read_config`, `_connect_db`, `_row_to_record`. `list_runs` is capped (100 by default), and `get_summary_stats` lacks family-level detail. Discover needs its own read-only projection over all rows. No schema migration. |
| `tokenwise/metrics.py` | `estimate_tokens_from_bytes`, `FALLBACK_ESTIMATOR_NAME`, `compute_run_metrics`, `tokenizer_cache_dir`. Stored `input_tokens` are raw stdout + stderr, `output_tokens` emitted stdout (including hint) + stderr, `saved_tokens` their difference. They are output estimates, despite the column names. Estimators may differ across runs. |
| `tokenwise/commands.py` | `tokenize_simple_command` is a conservative literal PowerShell tokenizer. `classify_command` resolves real executables and validates execution safety; `validate_decoded_command` repeats validation. Discover reuses the tokenizer only. Historic family labels cannot establish actual runtime eligibility. |
| `tokenwise/filters/__init__.py`, `filters/git.py` | Categories `pytest`, `git`, `logs`, `cargo_test`, `go_test`. Git subfamilies `status`, `log`, `diff`. No filter execution is necessary for Discover. |
| `tokenwise/hook.py` | `build_wrapper_command` embeds a v1 base64url payload with original command, category, argv, optional session/tool-use IDs. A PowerShell `Get-Command`/cwd guard may execute an original native fallback instead of the runner. |
| `tokenwise/runner.py` | `decode_payload` and `DecodedPayload` provide read-only structural decoding; `run_wrapped_command` writes telemetry once for captured executions. `fallback_nonzero`, `fallback_too_large`, `fallback_decode`, `fallback_error`, `fallback_uncertain`, `fallback_not_smaller`, `passthrough`, `optimized` have distinct meanings. Failed telemetry/storage can leave a real execution without a row. |
| `tokenwise/cli.py`, `__main__.py`, `pyproject.toml` | `_build_parser` uses argparse subcommands and per-command `--project`; `main` resolves project/data root. `tokenwise` console script and `python -m tokenwise` use same entry. |
| `dashboard.py`, `tokenwise/dashboard_data.py` | `parse_dashboard_project`, `load_dashboard_snapshot`, `live_dashboard_section` (3-second fragment), `render_overview`, `render_history`, `inspect_run`. Current history shows recent runs only and uses a custom grid. Discover is a separate, explicit refresh section, outside the timed fragment. |
| `tokenwise/dashboard_theme.py`, `dashboard_history.py`, `.streamlit/config.toml` | Existing dual themes, grid, loopback and disabled usage analytics. Keep intact. |
| `tests/test_dashboard.py`, `tests/test_hook_and_cli.py`, `tests/test_metrics_and_storage.py` | Existing AppTest, `cli_main`, `RunRecord`, temp-project fixtures and read/write checks. Follow these conventions. |

**Scope decisions:** all wrapper history in selected project; native history from a bounded scan of active session files in the selected Codex sessions directory. Show these different coverage windows. No automatic filter generation, replay, actual token-usage analytics, full shell interpreter, background indexer, new hook, schema changes, external service, raw session viewer, cross-harness support or dependencies. Archived/compressed rollouts, alternate MCP shell tools, streaming stdin/polling reconstruction and complete Codex version parity are deferred. An unsupported shape is skipped and reported as limited coverage.

## 3. Architecture and files

```mermaid
flowchart TD
    W[(Project SQLite runs)] --> R[Read-only wrapper loader]
    L[Codex active rollout JSONL] --> P[Bounded read-only session parser]
    R --> N[Normalize families]
    P --> N
    N --> D[Exact ID reconciliation]
    D --> A[Classify and aggregate observed volume]
    A --> C[Discover CLI]
    A --> S[Discover dashboard section]
```

Both interfaces call `discover_project`; all analysis lives independently of the execution path. The result is an immutable aggregate snapshot with source states and diagnostic counts. No persisted Discover cache. Each file is streamed and capped, and the report only holds aggregates. Wrapper analysis reads a narrow SQLite projection once. No command or output text leaves the loader/analysis layer. Native body text is discarded immediately after estimation, and results contain only fixed family labels and aggregate numbers.

| Milestone | Create | Modify |
| --- | --- | --- |
| M0 | `tokenwise/discover_models.py`, `tests/test_discover_models.py` | This plan's milestone log |
| M1 | `tokenwise/discover.py`, `tests/test_discover_wrapper.py` | Milestone log |
| M2 | `tokenwise/discover_sessions.py`, `tests/test_discover_sessions.py`, `tests/fixtures/discover/rollout-basic.jsonl` | Milestone log |
| M3 | `tests/test_discover_reconcile.py` | `tokenwise/discover.py`, milestone log |
| M4 | `tests/test_discover_cli.py` | `tokenwise/cli.py`, `README.md`, milestone log |
| M5 | `tokenwise/dashboard_discover.py`, `tests/test_discover_dashboard.py` | `dashboard.py`, `README.md`, milestone log |
| M6 | `tests/test_discover_integration.py` | Milestone log; focused fixes only if review finds defects |

All code imports use the standard library or existing dashboard dependencies. No modification to `storage.py`, `metrics.py`, `commands.py`, `runner.py`, `hook.py`, filters, generated hooks, core tests, security/config files, benchmark sources/results, or existing evaluation documentation. Use the Discover milestone log below in addition to keeping the original MVP status intact; add a short pointer in `docs/plan.md` to this separate log at M0 to satisfy AGENTS.md's handoff convention.

## 4. Shared contracts (M0)

Create the following frozen dataclasses in `tokenwise/discover_models.py`. Use standard `dataclasses`, `typing.Literal`, `Path`; defaults for optional fields as shown. Fields with no default are required. All sequence fields are tuples. The models contain no Streamlit imports or I/O. `dict` is used only for local accumulation; published diagnostics are tuples of `(code, count)` sorted by code. Types below are Python 3.11-compatible.

```python
SourceState = Literal["ok", "missing", "unavailable", "partial", "disabled"]
Outcome = Literal["success", "nonzero", "unknown", "incomplete"]
Source = Literal["wrapper", "session"]
OpportunityKind = Literal["new_filter", "existing_filter"]

@dataclass(frozen=True)
class Execution:
    source: Source
    command: str                  # internal only, original command when known
    session_id: str | None
    tool_use_id: str | None
    timestamp: str                # original record timestamp; empty if unavailable
    cwd: str | None
    outcome: Outcome
    observed_bytes: int | None    # wrapper emitted bytes or persisted body UTF-8 bytes
    run_id: str | None = None
    category: str | None = None   # wrapper category, or decoded rewrite metadata
    wrapper_status: str | None = None
    fallback_reason: str | None = None
    raw_tokens: int | None = None # wrapper persisted input_tokens
    emitted_tokens: int | None = None
    saved_tokens: int | None = None
    estimator: str | None = None
    exit_code: int | None = None
    truncated: bool = False       # detected session truncation only
    rewrite_seen: bool = False    # recognizable TokenWise wrapper syntax

@dataclass(frozen=True)
class SourceScan:
    state: SourceState
    executions: tuple[Execution, ...] = ()
    diagnostics: tuple[tuple[str, int], ...] = ()
    files_scanned: int = 0        # native only
    files_found: int = 0          # native only

@dataclass(frozen=True)
class EstimatorTotals:
    estimator: str
    runs: int
    raw_tokens: int
    emitted_tokens: int
    saved_tokens: int

@dataclass(frozen=True)
class Opportunity:
    family: str
    kind: OpportunityKind
    wrapper_runs: int
    session_runs: int
    wrapper_observed_tokens: int  # common rough UTF-8/byte-volume estimate
    session_observed_tokens: int  # common rough estimate of logged body only
    truncated_session_runs: int
    wrapper_estimates: tuple[EstimatorTotals, ...]

    @property
    def rank_tokens(self) -> int:
        return self.wrapper_observed_tokens + self.session_observed_tokens

@dataclass(frozen=True)
class DiscoverReport:
    wrapper_state: SourceState
    session_state: SourceState
    wrapper_runs: int             # accepted SQLite rows (all outcomes)
    session_observations: int     # distinct parsed calls before reconciliation
    matched_runs: int             # distinct matched session calls
    unmatched_session_runs: int   # retained unmatched calls, all outcomes
    files_scanned: int
    files_found: int
    wrapper_estimates: tuple[EstimatorTotals, ...] # all accepted wrapper rows
    opportunities: tuple[Opportunity, ...]
    diagnostics: tuple[tuple[str, int], ...]
```

Provide `volume_tokens(size: int) -> int` returning `(size + 3) // 4` for a nonnegative byte count, raising `ValueError` for negative input. `Execution.observed_bytes=None` means unavailable, while zero means observed empty. Do not use a fabricated zero for missing data. Internal command text, IDs, cwd and fallback reasons are never exposed in `DiscoverReport`. `session_id` from rollout metadata and `tool_use_id` from native `call_id` form the join key. Timestamp is informational, never a deduplication key.

### Metric and ranking policy

Use a single comparable rough byte-volume estimate for ranking across both sources, even when the wrapper used tiktoken. Compute `volume_tokens` per execution using wrapper `output_bytes` (actual emitted combined stream bytes), or UTF-8 byte length of the observed session output body. Sum those per-execution estimates. The rank column is **Est. observed output tokens (rough bytes/4)**. This intentionally measures remaining emitted output volume and omits already removed content. The rough combined-stream estimate can differ from the wrapper's persisted separate-stream estimates, including by rounding. Do not re-tokenize stored output files, download a tokenizer, or add counts from differing persisted estimators into one estimate. Display `EstimatorTotals` raw/emitted/saved separately per exact method, as complete captured wrapper output estimates, for all wrapper records and for candidate wrapper subsets. Session-log output is inherently an observation of the persisted representation, even without a detected marker. It may be truncated upstream or by persistence, may include a combined stream and cannot establish raw output completeness. The common rough estimate is a ranking heuristic only. No projection of potential savings, percentage of model input, or full native output estimate.

## 5. M0 — baseline and contracts

**Owner:** OpenCode after approval. **Objective:** freeze the small shared contract with no feature integration.

1. Confirm `git branch --show-current` is `feature/discover`, tracked tree clean, and predecessor is the approved planning commit plus baseline. If the two plan files are still untracked/modified, first commit them together separately with `docs: plan Discover implementation` with owner approval; the implementation milestones then start clean. Record baseline SHA and Python version. Do not create/switch branches unnecessarily.
2. Run full existing suite and record pass/skip counts. Unexpected failures block M1. Preserve existing security settings and ignored runtime artifacts.
3. Implement exactly the models and helper in §4. No additional abstractions. Model tests cover valid construction, missing vs zero, frozen mutation, rank addition, volume size 0/1/4/5 and negative value. Imports work without dashboard dependencies.
4. Add a short Discover log pointer to `docs/plan.md`; update log below. Commit only M0 files and log/pointer after tests.

Validation (PowerShell, from repo root with the existing venv active; use `.\.venv\Scripts\python.exe` explicitly if needed):

```powershell
git status --short --branch
git branch --show-current
python -m pytest -q
python -m pytest -q tests/test_discover_models.py
git diff --check
```

Acceptance: original tests pass (known toolchain skips allowed), contracts import and tests pass, no core changes. Commit `feat(discover): establish shared discovery contracts`.

## 6. M1 — wrapper telemetry and family normalization

**Objective:** independently useful wrapper analysis. Create `tokenwise/discover.py` and `tests/test_discover_wrapper.py`. Read §4 and this section only, plus referenced existing functions.

### APIs

```python
def load_wrapper_runs(data_dir: Path) -> SourceScan: ...
def normalize_family(command: str, *, category: str | None = None,
                     cwd: str | None = None, project_root: Path,
                     log_scripts: Sequence[str] = ()) -> str: ...
def summarize_estimators(executions: Sequence[Execution]) -> tuple[EstimatorTotals, ...]: ...
def collect_opportunities(executions: Sequence[Execution], *, project_root: Path,
                          log_scripts: Sequence[str] = ()) -> tuple[Opportunity, ...]: ...
```

### Read the existing database

Use `get_db_path`. Missing file -> `missing`, no directory/database creation. Open URI `db_path.resolve().as_uri() + '?mode=ro'`, `sqlite3.connect(..., uri=True, timeout=2.0)`, row factory `sqlite3.Row`, `PRAGMA busy_timeout=2000`. Close in `finally` (a connection context manager does not close the connection). Select only `run_id,timestamp,session_id,tool_use_id,command,category,status,exit_code,input_tokens,output_tokens,saved_tokens,output_bytes,estimator,fallback_reason` from `runs` in deterministic `ORDER BY timestamp,run_id`. There is no limit and no mutation/migration. Do not open stored paths. No `_connect_db` private API dependency is required. SQL/schema/open/lock failure -> `unavailable` with `wrapper_read_error`, zero accepted rows; empty valid table -> `ok` with zero rows. Validate each row independently; nonempty string ID/command/category/status/timestamp/estimator, recognized estimator label (`rough_bytes_div4` or `tiktoken:o200k_base`; other methods require a future explicit adapter), integer nonnegative bytes and input/output tokens, integer exit code/saved tokens, `saved_tokens == input_tokens - output_tokens`, string-or-null optional IDs/reason. Normalize empty IDs to None. Skip invalid rows, increment `wrapper_invalid_row`, set state `partial`; valid rows still usable. Unknown status is retained as diagnostic, never a candidate. Map success by exit code zero and nonzero otherwise; `cwd=None` because schema does not record it. Preserve the original stored estimates. This tolerates older records with null identifiers and missing output files.

### Normalization, fixed family labels

Family grouping is textual, case-insensitive for executable/subcommand names on Windows. Reuse `tokenize_simple_command`, then `ntpath.basename` (handles both separators) and remove only `.exe`, `.cmd`, `.bat`, `.ps1` from head for recognition. Never resolve or run executable. Do not interpret arbitrary arguments as executable names. Commands rejected by tokenizer -> `complex shell` (pipes, redirects, multiple statements, unsafe quoting, wildcard syntax, etc.); empty/unknown -> `other` (diagnostic only). Special-case the recorded `category == 'logs'` as `configured Python logs` before tokenization, since historic wrapper classification is authoritative. If recorded category is otherwise known but parser gives an unexpected family, mark `other` rather than guessing.

Implement the following fixed recognition table. Strip only known executable suffixes; subcommands listed are exact lowercased matches. Ignore remaining args for grouping. Do not include paths, arbitrary scripts, flags, tokens or arguments in family labels.

| Input head and relevant args | Family |
| --- | --- |
| `pytest` or `python -m pytest` | `pytest` |
| `git` followed by optional repeated `-C <value>`, `-c <key=value>` pairs, then one of `status, log, diff, show, branch, ls-files, grep, rev-parse, fetch, pull, push, add, commit` | `git <subcommand>`; unknown/missing/options not in prefix grammar -> `git other` |
| `cargo test/build/check/clippy/fmt/run`, `go test/build/vet/run/list` | `<head> <subcommand>`; otherwise `cargo other` or `go other` |
| `python -m pip/unittest/build/ruff`, `python -m <other>` | `pip`, `python -m unittest`, `python -m build`, `ruff`, or `python module` |
| `python <literal .py>` | `configured Python logs` if the script's lexical absolute path matches current project `log_scripts` relative to project root (use cwd or project root for command); otherwise `python script` |
| Other `python` form | `python other` |
| `pip`, `pip3` | `pip` |
| `npm`, `pnpm`, `yarn` followed by `test, run, install, build, lint, list, ls` | `<head> <subcommand>`; otherwise `<head> other` |
| `docker` followed by `ps, logs, images, build, compose` | `docker <subcommand>`; otherwise `docker other` |
| `kubectl` followed by `get, describe, logs` | `kubectl <subcommand>`; otherwise `kubectl other` |
| `rg`, `grep`, `find`, `findstr`, `Get-Content`, `Get-ChildItem`, `Select-String`, `Get-Item`, `Get-Command`, `Get-Process`, `Get-Location`, `ls`, `dir`, `cat`, `type`, `head`, `tail`, `tree`, `where`, `where.exe`, `ruff`, `mypy`, `dotnet`, `node`, `make`, `cmake`, `curl`, `Invoke-WebRequest` | Lowercase head, grouping `ls/dir` with `get-childitem`, `cat/type` with `get-content` on this PowerShell-first project; alias grouping is approximate |

`python.exe`, `& 'C:\\Tools\\python.exe' -m pytest -v`, `git.exe -c safe.directory=C:/repo -C C:/repo log -n 4`, `cargo test -p foo` demonstrate the rule. For lexical script path comparison use `ntpath.normcase(ntpath.normpath(...))`; on Windows tests use absolute temp roots and `ntpath.join` for relative paths. No filesystem checks/scripts executed. `python -m` with missing module -> `python other`. Fixed labels cover representative discovery families; unknown families remain counted in diagnostics and can be added in later work. `complex shell`, `other`, and labels ending in ` other` or `python module` are unranked because attribution is uncertain. Treat `git status/log/diff`, `pytest`, `cargo test`, `go test`, `configured Python logs` as existing family set (`EXISTING_FAMILIES` constant). Native members of these families may be outside current argument allowlist or may have bypassed due to disabled state/guard/unknown reason; do not label eligible automatically. `git show`, `cargo build`, `rg` etc. are new families even if tool executable is already supported.

### Wrapper candidate and aggregation algorithm

All accepted wrapper rows contribute to `summarize_estimators` grouped by exact estimator name, sorted lexically. Only rows with `source='wrapper'` contribute. For opportunities, include successful known-family rows with positive observed bytes and valid persisted counts, except `empty_stdout`, `empty_output`, `already_compact` reasons and unrecognized statuses. Include `passthrough`, `fallback_not_smaller`, `fallback_uncertain`, `fallback_too_large`, `fallback_decode`, `fallback_error` as review signals. Safety fallbacks remain valid safeguards; they do not imply removable content. Include `optimized` only when `2 * saved_tokens < raw_tokens` (strictly below 50% raw-to-emitted reduction; raw_tokens > 0). This explicit heuristic prioritizes high residual output after low reduction; no lower volume threshold beyond positive bytes. Zero/negative reduction is not clamped. Exclude nonzero outcomes, `fallback_nonzero`, unknown status, zero bytes, unknown family, and already compact/empty outputs from opportunities. A successful wrapper row is an existing-filter review even if a legacy category is not in today's catalog; if its family is ambiguous, keep it in totals only. Use grouping key `(family, kind)`, candidate wrapper count and sum of per-run rough emitted estimates, plus per-estimator totals for those candidates. At M1 session fields zero. Sort by descending `rank_tokens`, descending total candidate count, ascending family then kind. Return tuple. M3 will extend this same function for session observations.

### Tests and gate

Use temp databases via `storage.init_db`/`record_run`, artificial `RunRecord`s, no real DB writes. Assert no output-file access (paths nonexistent), no DB created for missing data, locked/corrupt/schema-missing state, invalid-row partial acceptance, null IDs, empty valid table, >100 rows loaded, mixed estimators distinctly grouped, exact classification at 49%/50%, safe fallback/empty/nonzero exclusions, rank tie determinism. Parameterize table examples including quoted path, flags, `git -C`, unknown/compound, case/suffix, configured log script, `python -m pytest`, `git show`. Verify raw/emitted estimates remain exactly stored, no tiktoken dependency. See §12 for cross-milestone fixture arithmetic.

```powershell
python -m pytest -q tests/test_discover_models.py tests/test_discover_wrapper.py
python -m pytest -q tests/test_metrics_and_storage.py tests/test_commands.py
git diff --check
```

Acceptance: wrapper-only discovery works with no session directory, >=101 rows analyzed, no core or data mutations, deterministic expected totals and ranks. Commit `feat(discover): analyze wrapper telemetry by command family`.

## 7. M2 — native Codex session-log parser

**Objective:** parse supported persisted CLI rollouts and extract one observation per invocation in a read-only scan. No reconciliation, ranking or UI yet. Create `tokenwise/discover_sessions.py`, `tests/test_discover_sessions.py`, one small synthetic JSONL fixture `tests/fixtures/discover/rollout-basic.jsonl`. Its data must be invented, not copied from personal logs.

### Public functions and bounds

```python
def default_sessions_dir() -> Path: ...
def parse_session_file(path: Path, *, project_root: Path) -> SourceScan: ...
def load_session_runs(sessions_dir: Path, *, project_root: Path,
                      max_files: int = 100) -> SourceScan: ...
```

Default root is `Path(os.environ.get('CODEX_HOME') or (Path.home() / '.codex')).expanduser() / 'sessions'`. Caller may give a sessions directory directly for testing/alternate CLI home. Scan only regular `rollout-*.jsonl` under it, recursively, without following symlinks/junctions (use `os.walk(followlinks=False)`, prune reparse-point dirs on Windows via `os.lstat`/`stat.FILE_ATTRIBUTE_REPARSE_POINT`, skip linked/reparse files). Do not open auth/config, other logs, SQLite indexes, `archived_sessions`, or benchmark streams. Sort by mtime descending then path string ascending, take max_files (positive integer, 1–1000); default 100. Count discovered eligible files, actually opened files, skipped older files `session_file_limit`. Missing dir -> `missing`; inaccessible or directory enumeration failure with no readable files -> `unavailable`; partial enumeration/skip/error with readable files -> `partial`. Existing readable empty dir -> `ok` with zero calls. Use max 64 MiB/file (skip larger with `session_file_too_large`), max 4 MiB per line (bounded binary `readline(limit+1)`, drain oversized line in chunks, count once as `session_oversized_line`), and snapshot initial file length so live append is handled on next scan. To avoid unbounded scans, additionally cap total initial file sizes read to 256 MiB per scan; stop before the next file would exceed it, increment `session_byte_limit` for omitted files. Bounds are coverage limitations. `files_scanned` counts opened files including those without project calls. Never alter, lock exclusively, rename or copy logs. No persistent cache.

### Session recognition and project scope

1. Stream binary JSONL, decode strict UTF-8, `json.loads` per complete line. Blank lines ignored. Malformed UTF-8/JSON/non-object/wrong field types count `session_invalid_record`; an incomplete final line without newline is skipped as `session_partial_line` even if JSON parses. Continue other lines/files. Treat malformed or oversized line as partial source coverage. No printing exceptions containing line text.
2. First nonblank valid record must be a `session_meta` with dict `payload`, nonempty string `payload.id` (use `payload.session_id` only if `id` absent), and optional absolute `payload.cwd`. Missing identity -> skip file with `session_missing_id`. Never fall back to filename, time, display item ID or model-generated ID. `turn_context.payload.cwd` updates fallback cwd if valid absolute. Track current `turn_context` when calls read. For each call use explicit `arguments.workdir` if present, otherwise current context cwd, otherwise metadata cwd. Explicit invalid/relative workdir -> `session_unknown_cwd`, exclude (do not guess). Normalize absolute Windows paths with `ntpath.normcase/normpath`, strip extended `\\?\` prefix for ordinary drive paths; require same root or descendant via `ntpath.commonpath` (catch `ValueError` for drives/malformed). Use lexical comparison only, no recorded command path resolution or traversal. Project sibling `Repo-old` and different drive are excluded. Missing cwd -> exclude. Explicit out-of-project workdir overrides session cwd. An outside session may contain an explicitly in-project call. A command may itself change directory; no retrospective shell interpretation, scope is recorded invocation cwd. Only accept project-scoped calls.
3. Recognize `type='response_item'`, dict `payload`, `payload.type='function_call'`, `payload.name` in `{'exec_command', 'shell_command'}`, nonempty `payload.call_id`, `payload.arguments` JSON string decoding to dict with nonempty string `command`. Accept already-decoded dict arguments for minor version compatibility. `call_id` is the proposed join to wrapper `tool_use_id`. Ignore other tools (including `write_stdin`, custom tool calls, `wait`, chat, token usage, `compacted`, replayed message histories). Only look at top-level records, never embedded content. Record call IDs of ignored function/custom tool calls for orphan detection. Count unsupported tool calls (`session_unsupported_tool`) without exposing names; if the whole scan contains tool calls but no supported shell calls, report `partial` with `session_no_supported_calls` (distinguish from readable empty history). Missing/invalid call arguments/ID -> malformed diagnostic. No broad guess from tool name, text or arbitrary nested JSON.
4. Pair `payload.type='function_call_output'` by identical call ID **within this session**. Accept `output` string, or list solely of dict text items with `type` `input_text`/`output_text` and string `text`, joined by newline. Unsupported shape -> `session_unsupported_output` and unavailable bytes. Pair independent of ordering (output may precede call); discard outputs for non-shell/outside-project calls, count only true orphan results as `session_orphan_output` when no known call ID. Store parsed metadata and byte counts only, never retain output text between lines. Repeated equal call/result metadata in one file -> one observation; conflicting duplicate command/cwd/result metrics -> suppress that ID, `session_conflicting_call`, partial coverage. Fingerprint result body using SHA-256 internally if needed to distinguish equal lengths; discard hash at return. If no result, emit `outcome='incomplete'`, bytes None. No turn-complete requirement: completed calls in interrupted sessions count. No execution inferred from incomplete call alone for ranked candidates.
5. Optional corroboration from `type='event_msg'`, `payload.type='exec_command_end'`, same `call_id`: use integer `exit_code` and terminal `status` (`completed`/`failed`) when present. Never count event as separate call or use its `stdout`, `stderr`, `aggregated_output` or `formatted_output` for volume. If result lacks numeric exit code and terminal event supplies one, use it unless result clearly indicates running. If they disagree, outcome unknown and `session_status_conflict`. Unpaired events are ignored for ranking. No event-only execution or alternate UI item inference in this initial CLI adapter.

### Extract observed output and status

Parse only the leading CLI envelope, e.g. (synthetic fixture):

```text
Chunk ID: a1b2c3
Wall time: 0.012 seconds
Process exited with code 0
Original token count: 5000
Output:
abcd
```

For `shell_command` also accept the leading legacy header `Exit code: <signed int>` followed by `Wall time: ...` and `Output:` (optional horizontal whitespace before header lines). [CLI shell_command rollout example](https://github.com/openai/codex/issues/13987)

For unified exec, also accept `Final output:` and envelope without `Original token count:`. Match anchored header lines in order: optional `Chunk ID: ...`, `Wall time: ...`, `Process exited with code <signed int>` OR `Process running ...`/`Process running with session ID ...`, optional `Original token count: <nonnegative integer>`, optional `Total output lines: <nonnegative integer>` (allow these two metadata lines in either order), terminal `Output:` or `Final output:`. A recognizable envelope requires a status line and delimiter; allow `Chunk ID`/wall time absent, do not search arbitrary body text for status. Remove through delimiter's newline only; preserve body whitespace/newlines (delimiter at end of string means empty body, with zero observed bytes). If unrecognized envelope, retain full result text as observed representation, `outcome='unknown'` unless corroborated by explicit event exit code. Denials, launch errors, timeouts without explicit terminal process exit, and missing result are unavailable/unknown or incomplete, not successes. For recognized running status, emit incomplete, observed bytes if present, `session_running` diagnostic; do not reconstruct `write_stdin` or sum chunks. A valid terminal exit code zero -> `success`, nonzero -> `nonzero`. Never classify using a substring like `exit code 0` inside output body. `exit_code=None` for unknown/incomplete. Compute body byte size `len(body.encode('utf-8', errors='replace'))`; estimate later via common `volume_tokens`. `Original token count` is upstream metadata, never substituted for observed bytes or used as a complete estimate. For example 5000 declared tokens and four body bytes rank as one rough observed token. You may discard upstream count after detecting it; no contract for full native output.

Mark `truncated=True` for detectable, case-insensitive markers such as `... <digits> tokens truncated ...`, `... output truncated ...`, `... command output truncated for persistence ...`, `... <digits> characters truncated ...`, and `Warning: truncated output ...` (use a bounded line-oriented regex recognizing those phrases; count marker bytes as part of observed body). `Original token count` alone is insufficient evidence of truncation. Expose the flag on each parsed observation (M3 counts distinct retained `session_truncated` after reconciliation); absence of a marker means completeness unknown. Do not reconstruct missing content or count original-token headers as output.

### Rewritten commands and identifiers

Detect a TokenWise rewrite only from recognizable quoted `tokenwise/runner.py` or `tokenwise\\runner.py` path followed by `--project` and `--payload` (single-quoted PowerShell arguments, doubled quotes allowed in literal paths). Extract exactly one base64url payload (`[A-Za-z0-9_=-]+`, bounded to 64 KiB), call existing `runner.decode_payload` in a try/except `ValueError`. Never run the decoded argv, evaluate a script or resolve its executable. For valid payload, store original command/category, `rewrite_seen=True`; use log session/call IDs as canonical. If payload IDs are present and disagree, record `session_rewrite_id_conflict`, suppress this call from accepted observations, partial source state. Recognizable runner invocation with absent/malformed/multiple payloads -> `rewrite_seen=True`, original command unavailable (use `command=''`), `session_invalid_rewrite`; keep for M3 diagnostic suppression. Do not decode arbitrary `--payload` flags on unrelated commands. A rewrite with no matched row is ambiguous because the guard can fall back or telemetry can fail; handled in M3. Original command in rollout plus exact ID is sufficient for reconciliation regardless of whether rewrite syntax appears.

### Merge and tests

Return valid observations sorted by `(session_id, tool_use_id)`; M3 handles cross-file duplicate keys, so scan can concatenate in deterministic file order. `parse_session_file` returns `SourceScan(files_scanned=1, files_found=1)` if opened. Load aggregates diagnostics (sum by code), states and file counts, respecting caps. All native `Execution`s have source session, no persisted wrapper metrics/run_id, optional native category from decode, timestamp from call record if string. For file-level errors retain previously valid records when possible, mark partial. Count scoped incomplete/unknown/nonzero calls but do not rank them later.

Synthetic fixture includes a `session_meta` id `sess-A`, cwd `C:\\demo`, call `call-1` `rg needle src`, `workdir=C:\\demo`, terminal result body `abcd` with explicit zero, duplicate unrelated `event_msg`, call `call-2` `git log` with result `abcd\n... 42 tokens truncated ...\n` and original token count 1000, a non-shell call and result, a legacy shell_command result, and incomplete command. Test project scopes (subdir, outside, sibling, turn context, missing cwd), multiple sessions reusing same call_id, out-of-order records, duplicates/conflicts, invalid JSON/UTF-8/oversized/trailing lines, invalid payload, actual hook-built rewrite via `build_wrapper_command` or synthetic v1 encoded payload, unrelated payload flag, empty/no result, list output, running/nonzero/status conflict, truncated marker vs unknown completeness, file caps, missing/denied log root and unsupported Desktop schema. Monkeypatch caps for small fixtures, avoid touching real session files in tests. Test reading only, no output-body text exposed by `SourceScan`, no runner execution/network.

```powershell
python -m pytest -q tests/test_discover_sessions.py tests/test_discover_models.py
git diff --check
```

Acceptance: deterministic fixtures match expected IDs, statuses, exact observed byte counts and truncation flags, unsupported records safely skipped, no external files changed, no claim of complete native output. If authorized CLI rollouts from feasibility are still available, inspect structural keys and aggregate counts only; report actual supported shapes or mismatch in log. Fixture pass establishes parser behavior; validation against actual CLI history is a separate M6 gate. Commit `feat(discover): parse bounded Codex CLI session rollouts`.

## 8. M3 — reconciliation, classification, and shared report

**Objective:** one deterministic aggregate snapshot for both interfaces. Extend `discover.py`; add `tests/test_discover_reconcile.py`. No I/O beyond loaders.

```python
def reconcile_runs(wrapper: SourceScan, session: SourceScan, *, project_root: Path,
                   log_scripts: Sequence[str] = ()) -> tuple[tuple[Execution, ...], int, int, int, tuple[tuple[str, int], ...]]: ...
# returns (retained executions, distinct session observations, matched count,
#          retained unmatched session count, reconciliation diagnostics)

def discover_project(project_root: Path, *, include_sessions: bool = True,
                     sessions_dir: Path | None = None,
                     max_files: int = 100) -> DiscoverReport: ...
```

1. Build wrapper dictionary from `(session_id, tool_use_id)` only if both nonempty. Preserve all valid unique `run_id` rows, even missing invocation IDs. Multiple SQLite rows with same key -> `wrapper_duplicate_key` (count excess); preserve rows as distinct persisted runs, suppress corresponding session observation once. Never use timestamps, normalized families, output content or fuzzy command text to assert a match.
2. Coalesce session observations across files by exact `(session_id, tool_use_id)`. Identical command/cwd/outcome/observed_bytes/truncated/category/rewrite_seen/exit_code metadata -> retain first deterministic one, `session_duplicate_key`; conflicting -> discard whole session key and count `session_conflicting_key`. Count `session_observations` as distinct valid parsed keys before cross-file conflict exclusion (including incomplete). Missing keys -> suppress and diagnose. Parser-generated IDs must be nonempty; tests should cover defensive behavior. Same call ID across distinct sessions remains distinct.
3. For each remaining session key matching wrapper key, count one `matched_runs` and suppress the session execution entirely (raw/observed volume, frequency and classification use SQLite row only). If original commands differ after strip, count `matched_command_mismatch` while still suppressing native double-count. If both numeric exit codes disagree, `matched_exit_mismatch`; row remains authoritative. Do not compare persisted body token estimates to complete raw counts. The prior 33-pair result is evidence for a direct ID join. No need for new hook telemetry.
4. Unmatched explicit rewrite (`rewrite_seen`) -> `session_unmatched_rewrite`, exclude from retained/ranked observations even if exit success. If wrapper rows lack full invocation IDs, suppress possible overlap when same normalized family and any available identifier agrees (missing identifier acts as wildcard; when both are absent any same-family session call is ambiguous). Count `session_possible_wrapper_overlap`, no claimed exact match. Implement using sets of incomplete keys grouped by family, not nested scan over all full-ID rows. This may omit real native calls; conservative and visible. Unmatched original calls with full IDs and no ambiguous legacy match remain `source='session'`. Even then, a failed wrapper write, hook fallback, disabled hook, or deleted DB may explain absence of a capture. Label **unmatched session observations**, not proven unoptimized executions. If wrapper source missing/unavailable/partial, show that limitation prominently. No coverage percentage inferred from incomplete observation windows.
5. Return retained tuple (all wrapper rows plus unmatched session calls). Count detected truncation once per retained unmatched session observation as `session_truncated`. Keep incomplete/nonzero/unknown counts as diagnostics `session_incomplete`, `session_nonzero`, `session_unknown_status`, `session_missing_output`; `session_ambiguous_family` for unrankable family; `wrapper_nonzero` for wrapper nonzero. Distinct session count = matched + retained unmatched + suppressed/conflicting keys (assuming no missing ID; report missing ID separately). Diagnostics may overlap (e.g. truncated and nonzero), so never sum them into total executions.
6. Extend `collect_opportunities`: session candidates require successful outcome, positive observed bytes, known rankable family, and no rewrite flag. Classify as `existing_filter` if in `EXISTING_FAMILIES`, else `new_filter`. Existing-filter session candidates indicate coverage or bypass review; existing wrapper candidates indicate reduction/fallback review. Group shared family/kind with source-specific run counts, separate rough estimates, truncated native run count, persisted wrapper-only estimates. Keep M1 ranking and threshold. Native failures/unknown/incomplete do not create a ranked opportunity even if observed output was high. All accepted wrapper rows continue to contribute to report-wide estimator totals. Add diagnostic counts for excluded ambiguous family/unknown status where applicable; use fixed codes only. No actual invocation status or filter quality inferred from historical family names. Distinct counts measure observed invocations, not every historical process execution.
7. `discover_project` resolves root using `resolve_project_root(project_root)`, data dir, reads `read_config()['log_scripts']` once (handle OSError/ValueError -> empty + `config_unavailable`), loads wrapper; if `include_sessions=False`, use `SourceScan('disabled')` and never touch session home. Otherwise use `sessions_dir` override or default and call native loader. Reconcile, collect, summarize, merge source/reconciliation diagnostics sorted by code, return report. Exceptions from data-source I/O covered at boundaries; no blanket masking of programming bugs. CLI/dashboard must receive the same aggregate snapshot given same inputs. No files created as a side effect.

### Tests and gate

Test exact same original command/IDs, valid rewritten match, different commands/exit mismatch, repeated call_id across sessions, duplicate wrapper key, duplicated rollout record/file, conflicting cross-file keys, incomplete session, missing wrapper IDs with wildcard ambiguity (matching family vs different family and known differing ID), unmatched rewrite and unwrapped calls, no DB/locked DB/partial DB, missing or disabled log scan, source isolation and ties. Prove M1 results unchanged with session scan disabled. Full numerical fixture in §12. Assert report contains no command string, ID, raw output, path or fallback reason. Validate sources independently survive other source failure.

```powershell
python -m pytest -q tests/test_discover_models.py tests/test_discover_wrapper.py tests/test_discover_sessions.py tests/test_discover_reconcile.py
git diff --check
```

Acceptance: exact join eliminates double counting, ambiguous unmatched rewrites excluded, repeated legitimate calls counted, cross-source rank numerically correct, source labels/truncation flags preserved, stable ordering. Commit `feat(discover): reconcile and rank discovery opportunities`.

## 9. M4 — CLI integration

**Objective:** usable `tokenwise discover` with no dependency on Streamlit. Modify only `tokenwise/cli.py`, README usage, log; new tests `tests/test_discover_cli.py`.

Add argparse subcommand in `_build_parser` using existing subcommand convention:

```powershell
python -m tokenwise discover --project .
python -m tokenwise discover --project . --wrapper-only
python -m tokenwise discover --project . --sessions-dir C:\fixtures\sessions --max-files 20 --limit 15
```

`--project` default None; `--wrapper-only` store_true; `--sessions-dir` optional Path, user gives session directory (not Codex home); `--max-files` int default 100, range 1–1000; `--limit` int default 20, range 1–1000 limits displayed rows only, never matching or aggregation. Invalid numeric options call `parser.error(...)` (exit 2). Reject `--wrapper-only` combined with `--sessions-dir` because explicit inputs contradict. Standard `main` resolves root then imports `discover_project` locally and calls it once with source options. No hook check, install, enable or status changes. Add `print_discover_report(report: DiscoverReport, *, limit: int = 20) -> None` in CLI, plain built-in print; no richer table dependencies. Return 0 for successful report incl empty/partial sources; return 1 if every requested source is `unavailable` (disabled source ignored). Missing source is an expected empty state, distinguish it explicitly. Diagnostics are fixed labels/counts, no raw error paths. Output includes:

- Wrapper source state, accepted row count and all-history scope; session state, distinct observations, files scanned/found, selected maximum, matches, retained unmatched, diagnostic counts. Explain source window and ambiguity with one short sentence. Show missing/partial/unavailable/disabled states distinctly.
- Complete captured wrapper raw/emitted/saved estimates separately by estimator (handle none as unavailable). A table per estimator is sufficient.
- Ranked columns `Family`, `Opportunity`, `Wrapper runs`, `Session runs`, `Wrapper observed`, `Session observed`, `Est. observed output tokens (rough bytes/4)`, `Session truncation detected` (count). Kind labels `New filter`, `Existing filter review`. Include wrapper candidate raw/emitted/saved per method in a compact line following each row with wrapper data (or separate table). Show row display count of total. No output body/example command. Explain unknown session completeness, exclusion of incomplete/failed calls, and observed volume as heuristic for investigation. If no opportunities, say so and retain diagnostics/metrics; no fake 0 savings estimate.

Test real `cli_main`/captured stdout with fixture data; `--help`, project root from nested cwd, native-only when DB missing, mixed data, wrapper-only never reads session home, partial/unavailable states, empty result, truncation label, invalid flags, `--limit` display only, privacy, no Streamlit imports. Existing CLI tests remain unchanged. README add examples and limits (including read-only scope, CLI active rollout adapter, no guarantee of savings, default sessions dir). No change to evaluation numbers.

```powershell
python -m pytest -q tests/test_discover_cli.py tests/test_hook_and_cli.py
python -m tokenwise discover --help
python -m tokenwise discover --project . --wrapper-only
git diff --check
```

Acceptance: both `python -m tokenwise` and installed `tokenwise` use same parser (existing entry point), wrapper-only useful and mixed fixture accurate; prior commands retain behavior. Commit `feat(discover): add CLI discovery report`.

## 10. M5 — dashboard integration

**Objective:** expose same report as a read-only dashboard section with deliberate scan frequency and existing visual design. Create `tokenwise/dashboard_discover.py`, `tests/test_discover_dashboard.py`; modify `dashboard.py`, README and log only. No global CSS/theme/history changes.

Use `render_discover_section(project_root: Path) -> None` in new module. Place call immediately after `live_dashboard_section()` and before inspected-run dialog conditional. This makes Discover available even when live telemetry has no runs or returns early for a database error and keeps it outside the 3-second fragment. Use `st.expander('Discover', expanded=False)` or a compact section with an expander containing controls. Expander contents can execute when collapsed, so do **not** call discovery on render. Default `st.checkbox('Include Codex session logs', value=True, key='discover_include_sessions')`, optional text input `Sessions directory (optional)` with key `discover_sessions_dir`, `st.button('Scan / refresh Discover', key='discover_refresh')`. On click call `discover_project` once with default max_files 100 and optional direct directory. `st.session_state['discover_snapshot']` stores `(str(project_root), include_sessions, sessions_dir_text, report, UTC scan timestamp)`; if root/options change, hide old snapshot and prompt refresh (no automatic scan). UI uses only aggregate report. No `st.cache_data`, disk cache or background task. With no report, show brief instruction. Expected source errors are represented by report, unexpected I/O may be shown as static `Discover unavailable` without a raw exception. Keep old live dashboard independent. Do not add extra `st.metric` widgets (existing AppTest asserts four overview metrics); use caption/text/table and existing Streamlit theme. Render source states, file counts, matches, unmatched, diagnostic counts, timestamp and scope; per-estimator complete wrapper raw/emitted/saved estimates (separate table); ranked rows with identical columns/labels as CLI, and per-family wrapper estimator table if candidates present. `st.dataframe` with list of dicts, plain string labels, no unsafe HTML and no raw outputs/paths/IDs. Display first 20 sorted opportunities and total count; scroll normal table. Label rough observed tokens and session truncation/unknown completeness exactly as CLI. Zero results: informative empty message. Separate `st.warning` for partial/unavailable sources. Preserve loopback and state toggle, dialogs, metrics, dual themes, history filters/selection.

Use `streamlit.testing.v1.AppTest` with temp project/fixture directories and patched `sys.argv`, as existing dashboard tests do. Set fixture directory text input before click, ensure no scan before click, one on each refresh, no scan on subsequent app rerun without click, hide stale snapshot when options change, session-only and wrapper-only states, missing/partial sources, rank values equal direct `discover_project`, no raw text or injected HTML. Ensure overview has four metrics, history/dialog remains functional, no exception. If testing with patched loader, patch `tokenwise.dashboard_discover.discover_project`. Include a fixture for actual shared loader result, plus call-count test. README document manual refresh and existing dashboard start command. Verify light/dark visually if presentation use is planned, using local Streamlit launch only (no public binding).

```powershell
python -m pytest -q tests/test_discover_dashboard.py tests/test_dashboard.py
python -m streamlit run dashboard.py --server.address 127.0.0.1 -- --project .
git diff --check
```

Manual: open loopback UI, expand Discover, refresh with wrapper-only, optionally select authorized fixture/log directory; compare CLI; verify toggle, history, inspect dialog and themes; stop the local dashboard after check. Acceptance: no automatic filesystem scans every three seconds, both interfaces agree, existing dashboard regression tests pass. Commit `feat(discover): add on-demand dashboard section`.

## 11. M6 — integration gate and independent review

**OpenCode:** add `tests/test_discover_integration.py` with end-to-end offline fixture exercising real database + rollout file → report → CLI and AppTest. Use §12 expected numeric result, check no writes to DB/logs (compare file content hashes before/after with closed fixture writer), no new runtime artifacts in empty project, independently verify dedup identities and truncation. Run full suite once. Record results and skip reasons. Commit `test(discover): verify offline discovery integration`.

**Codex:** independent final review after OpenCode completes. Review `git log --oneline <planning-commit>..HEAD`, `git diff --stat <baseline>..HEAD` and patch per milestone; inspect production code and test assertions against plan, check no restricted files/evaluation changes, no untracked credential/log fixtures, dependency/security change, or hook/runner regression. Run full suite; independently construct fixture/oracle without relying on implementation helpers for expected counts. Check actual CLI and dashboard behavior with read-only local data. Compare available prior CLI rollout IDs with SQLite; if the original 33-match corpus is accessible, verify agreement again (report matched count, command/exit mismatches and differences in representation, without private data). If prior files unavailable, record earlier 33-pair evidence and current verification coverage explicitly; do not manufacture matches, spend model tokens, rerun benchmarks or alter sandbox. With permission, owner may provide sanitized CLI rollouts or point to their authorized session root. No extra model call is needed. An unsupported schema is a blocker for claiming native-log support on real history until a narrow parser fix is reviewed. Fixture-only support may be kept on the optional feature branch but should not be presented as live verified native discovery. Any major missing behavior returns to OpenCode for a targeted repair; Codex reviews and tests, and avoids substantially rewriting the local model's solution. Record whether implementation passed independently, needed OpenCode revisions, or was deferred.

```powershell
python -m pytest -q tests/test_discover_integration.py
python -m pytest -q
python -m tokenwise discover --project . --wrapper-only
python -m tokenwise discover --project .
git diff --check
git status --short --branch
git log --oneline -10
```

Acceptance: all prior tests pass with baseline skips only, all Discover tests pass, all implemented sources accurately scoped and labeled, CLI and dashboard match on independent fixture, no core regressions. Native validation result is explicit. If real historical logs are unavailable, recommend presentation wrapper-only or pre-Discover baseline. No benchmark rerun. Final review log commit `docs(discover): record independent review` if changes required. Owner decides merge/presentation use.

## 12. Deterministic shared acceptance fixture

Build temp project and SQLite using existing `RunRecord`/`record_run`. Use synthetic strings and fixed timestamps (`2026-12-28T10:00:00+00:00`, etc.). Populate run paths with nonexistent safe placeholders; no real output reads. For fixture raw/emitted counts, use the stated estimator values regardless of actual text. Native JSONL fixture metadata cwd must be the absolute temp project, `session_meta.payload.id='sess-A'`; use synthetic call metadata and plain envelope with no additional trailing newline in the body unless stated. Keep different run IDs unique and valid. Three accepted wrapper rows:

| Run | Session/call | Command/category | Status/exit | Raw/emitted/saved tokens | Estimator | Emitted bytes |
| --- | --- | --- | --- | --- | --- | ---: |
| `run00001` | `sess-A/call-1` | `git log`, git | `optimized`/0 | 100/80/20 | `rough_bytes_div4` | 320 |
| `run00002` | `sess-A/call-2` | `pytest -v`, pytest | `optimized`/0 | 300/30/270 | `tiktoken:o200k_base` | 120 |
| `run00003` | null/null | `git status`, git | `fallback_nonzero`/1 | 10/10/0 | `rough_bytes_div4` | 40 |

Set remaining required fields valid (input bytes 400/1200/40, durations 1.0; fallback reason `nonzero_exit:1` for third). Above stored counts are supplied data, not an inferred tokenization promise.

| Log call (all same session unless specified) | Command | Result | Expected handling |
| --- | --- | --- | --- |
| `call-1` | `git log` | success, 320 ASCII body bytes | Exact match, SQLite only |
| `call-2` | encoded TokenWise rewrite for `pytest -v` | success, 120 ASCII body bytes | Exact match, SQLite only |
| `call-3` | `rg needle src` | success, 400 ASCII body bytes, `Original token count: 9999` | New filter, 100 rough observed tokens; header ignored |
| `call-4` | `git log -n 3` | success, body `abcd\n... 42 tokens truncated ...` | Existing filter, 32 UTF-8 bytes, 8 rough tokens, detected truncation |
| `call-5` | `git status` | success, 80 body bytes | Suppressed possible legacy overlap |
| `call-6` | recognizable wrapper rewrite, no matching DB key | success, 300 body bytes | Suppressed unmatched rewrite |
| `call-7` | `rg other src` | no result | Retained incomplete, unranked |
| `call-8` | `go test` | exit 1, 600 body bytes | Retained nonzero, unranked |
| `sess-B/call-3` | `rg needle src` | success, 40 ASCII body bytes | Distinct call, new filter, 10 rough tokens |

Expected report: 3 wrapper runs, 9 distinct session observations, 2 matches, 5 retained unmatched, 2 suppressed ambiguous observations, two opportunity rows. First `rg/new_filter`: wrapper=0, session=2, rough 110, truncated=0. Second `git log/existing_filter`: wrapper=1, session=1, wrapper rough 80, session rough 8, rank=88, truncated=1; candidate wrapper estimator total raw=100/emitted=80/saved=20. All wrapper totals `rough_bytes_div4` two runs, raw=110/emitted=90/saved=20; `tiktoken:o200k_base` one run, 300/30/270. Strongly optimized pytest excluded from opportunities but included in wrapper total. Wrapper-only report includes `git log` rank 80 and session fields disabled/zero. Duplicate a complete file and verify no changes in distinct counts/rank except scan diagnostics and files scanned/found. Test malformed/unreadable sources separately rather than changing this golden fixture. Use arithmetic assertions independent of implementation. These fixtures are invented; never copy personal rollout output or benchmark artifacts into tests.

## 13. Local model workflow and review gates

- Target OpenCode + LM Studio + Qwen3.5-9B Q4_K_M, context 32K, RTX 5060 8 GB, Ryzen 7 260, 16 GB RAM. Use one fresh OpenCode session per milestone with its handoff prompt (`docs/discover_handoff.md`), only named files and current milestone sections. Keep all code generation local to OpenCode. Codex coordinates, reviews and validates after milestones and at M6. No simultaneous repo writers. Context 32K is a maximum; avoid loading full repo, logs, benchmark outputs, plan history, or large test output. Use targeted `rg` and concise test output (`-q`).
- Before each session, verify branch/clean tracked state, confirm preceding milestone test results and commit, record current SHA. Do not revert unrelated user changes, switch branches, or stash. If unexpected dirty tree, pause and hand back. Run milestone-specific tests, fix failures in allowed files, update log with changed files, exact tests/results, decisions/known gaps and model session outcome. Commit only milestone deliverables/log after gates pass. Use explicit file staging rather than `git add .`; no push/merge or rollback of published commits without owner direction. If committing is blocked by managed `.git` permissions, record exact error and hand back for owner/Codex to commit via authorized path. Do not change permissions.
- For failures, record exact failing command, sandbox mode, error and attempted permitted fixes, following AGENTS.md. Stop at the failed gate; next session can repair that milestone without loading later tasks. No architecture improvisation; raise substantial changes. Read only relevant milestone section and contract; later prompts depend on the committed predecessor, not prior chat context.
- Presentation cutoff: M1–M4 can provide useful CLI analysis with `--wrapper-only`; if native parser validation fails, optional feature can be deferred or shown explicitly in wrapper-only mode after M4. M5 only after CLI reliable. Keep baseline commit and individual milestone commits so rollback can be selective. Feature branch remains optional until owner accepts M6. No expensive benchmark/model evaluations are in scope. The milestone commits and recorded test/review outcomes are the evidence for evaluating the small local coding model.

## 14. Milestone log

| Milestone | Status | Commit / validation / notes |
| --- | --- | --- |
| Planning | Proposed | Baseline `130fdbb`, clean `feature/discover`, 103 passed / 2 skipped. Previous 33-match evidence owner-supplied; actual CLI corpus recheck pending. |
| M0 | Pending approval | — |
| M1 | Pending M0 | — |
| M2 | Pending M1 | — |
| M3 | Pending M2 | — |
| M4 | Pending M3 | — |
| M5 | Pending M4 | — |
| M6 | Pending M5 | — |

Append detailed entries below the table after each milestone, including changed paths, test commands/results, model revisions or blockers and commit subject/SHA when known. Update the row status in the same milestone commit (SHA can be recorded by the following milestone; avoid amending simply to self-reference). The planning deliverables are ready for owner review. Implementation starts only with owner approval.
