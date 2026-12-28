"""Local state, configuration, output artifacts, and SQLite telemetry for TokenWise."""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DATA_DIR_NAME = ".tokenwise"
STATE_FILE_NAME = "state.json"
CONFIG_FILE_NAME = "config.json"
DB_FILE_NAME = "stats.sqlite3"
OUTPUTS_DIR_NAME = "outputs"
HOOKS_REL_PATH = Path(".codex") / "hooks.json"

STDOUT_RAW_NAME = "stdout.raw"
STDERR_RAW_NAME = "stderr.raw"
STDOUT_OPT_NAME = "stdout.optimized"

SQLITE_BUSY_TIMEOUT_MS = 2000
SQLITE_CONNECT_TIMEOUT_S = 2.0

_RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}")

_RUNS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    session_id TEXT,
    tool_use_id TEXT,
    command TEXT NOT NULL,
    category TEXT NOT NULL,
    status TEXT NOT NULL,
    exit_code INTEGER NOT NULL,
    stdout_raw_path TEXT NOT NULL,
    stderr_raw_path TEXT NOT NULL,
    stdout_optimized_path TEXT NOT NULL,
    input_bytes INTEGER NOT NULL,
    output_bytes INTEGER NOT NULL,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    saved_tokens INTEGER NOT NULL,
    estimator TEXT NOT NULL,
    command_duration_ms REAL NOT NULL,
    optimization_duration_ms REAL NOT NULL,
    fallback_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_timestamp ON runs (timestamp DESC);
"""


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    timestamp: str
    session_id: str | None
    tool_use_id: str | None
    command: str
    category: str
    status: str
    exit_code: int
    stdout_raw_path: str
    stderr_raw_path: str
    stdout_optimized_path: str
    input_bytes: int
    output_bytes: int
    input_tokens: int
    output_tokens: int
    saved_tokens: int
    estimator: str
    command_duration_ms: float
    optimization_duration_ms: float
    fallback_reason: str | None = None


@dataclass(frozen=True)
class SummaryStats:
    total_runs: int
    optimized_runs: int
    passthrough_runs: int
    fallback_runs: int
    total_input_bytes: int
    total_output_bytes: int
    total_input_tokens: int
    total_output_tokens: int
    total_saved_tokens: int
    weighted_savings_pct: float
    avg_optimization_ms: float
    latest_timestamp: str | None
    estimators: tuple[str, ...]


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write bytes atomically using a temporary file in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = f".{path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
    tmp_path = path.parent / tmp_name
    try:
        with tmp_path.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str) -> None:
    """Write UTF-8 text atomically."""
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_copy_file_obj(src_file: Any, dest_path: Path, chunk_size: int = 65536) -> int:
    """Atomically publish bytes from a seekable binary file object to *dest_path*."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = f".{dest_path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
    tmp_path = dest_path.parent / tmp_name
    total = 0
    try:
        src_file.seek(0)
        with tmp_path.open("wb") as fh:
            while True:
                chunk = src_file.read(chunk_size)
                if not chunk:
                    break
                fh.write(chunk)
                total += len(chunk)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, dest_path)
        return total
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def resolve_project_root(
    project: str | Path | None = None,
    *,
    cwd: str | Path | None = None,
    for_install: bool = False,
) -> Path:
    """Locate the target project root directory.

    When *project* is explicitly provided, resolve and return it.
    Otherwise, for non-install commands walk upward from *cwd* looking for an
    existing ``.tokenwise`` directory or ``.codex/hooks.json``. Fall back to *cwd*.
    """
    if project is not None:
        return Path(project).expanduser().resolve()

    start = Path(cwd).expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    if for_install:
        return start

    for candidate in (start, *start.parents):
        if (candidate / DATA_DIR_NAME).is_dir() or (candidate / HOOKS_REL_PATH).is_file():
            return candidate
    return start


def get_data_dir(project_root: Path) -> Path:
    return project_root / DATA_DIR_NAME


def get_state_path(data_dir: Path) -> Path:
    return data_dir / STATE_FILE_NAME


def get_config_path(data_dir: Path) -> Path:
    return data_dir / CONFIG_FILE_NAME


def get_db_path(data_dir: Path) -> Path:
    return data_dir / DB_FILE_NAME


def get_outputs_dir(data_dir: Path) -> Path:
    return data_dir / OUTPUTS_DIR_NAME


def get_hooks_path(project_root: Path) -> Path:
    return project_root / HOOKS_REL_PATH


def generate_run_id() -> str:
    """Generate a unique, filesystem-safe, chronologically sortable run ID."""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    return f"{stamp}_{secrets.token_hex(6)}"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_run_id(run_id: str) -> str:
    """Validate that *run_id* is a safe fixed identifier with no path traversal."""
    if not isinstance(run_id, str) or not _RUN_ID_RE.fullmatch(run_id):
        raise ValueError(f"Invalid run ID: {run_id!r}")
    return run_id


def _strip_win_extended(path_str: str) -> str:
    if path_str.startswith("\\\\?\\"):
        return path_str[4:]
    return path_str


def get_run_output_dir(data_dir: Path, run_id: str) -> Path:
    """Return the fixed output directory under ``.tokenwise/outputs/<run_id>``."""
    safe_id = validate_run_id(run_id)
    outputs_root = Path(_strip_win_extended(os.path.abspath(str(get_outputs_dir(data_dir)))))
    run_dir = Path(_strip_win_extended(os.path.abspath(str(outputs_root / safe_id))))
    if os.path.normcase(str(run_dir.parent)) != os.path.normcase(str(outputs_root)):
        raise ValueError(f"Invalid run ID path: {run_id!r}")
    return run_dir


def publish_raw_outputs(
    data_dir: Path,
    run_id: str,
    *,
    stdout_file: Any,
    stderr_file: Any,
) -> tuple[Path, Path]:
    """Atomically publish ``stdout.raw`` and ``stderr.raw`` for *run_id*."""
    run_dir = get_run_output_dir(data_dir, run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    stdout_raw_path = run_dir / STDOUT_RAW_NAME
    stderr_raw_path = run_dir / STDERR_RAW_NAME
    atomic_copy_file_obj(stdout_file, stdout_raw_path)
    atomic_copy_file_obj(stderr_file, stderr_raw_path)
    return stdout_raw_path, stderr_raw_path


def publish_optimized_stdout(
    data_dir: Path,
    run_id: str,
    data: bytes | None = None,
    *,
    src_file: Any | None = None,
) -> Path:
    """Atomically publish ``stdout.optimized`` (actual emitted stdout)."""
    run_dir = get_run_output_dir(data_dir, run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    opt_path = run_dir / STDOUT_OPT_NAME
    if data is not None:
        atomic_write_bytes(opt_path, data)
    elif src_file is not None:
        atomic_copy_file_obj(src_file, opt_path)
    else:
        raise ValueError("Either data or src_file must be provided")
    return opt_path


def read_run_streams(
    data_dir: Path,
    run_id: str,
    *,
    optimized: bool = False,
) -> tuple[bytes, bytes]:
    """Load saved stdout (raw or optimized) and raw stderr for *run_id*."""
    run_dir = get_run_output_dir(data_dir, run_id)
    stdout_path = run_dir / (STDOUT_OPT_NAME if optimized else STDOUT_RAW_NAME)
    stderr_path = run_dir / STDERR_RAW_NAME
    for path in (stdout_path, stderr_path):
        if not path.is_file():
            raise FileNotFoundError(f"Saved output not found: {path}")
    stdout_bytes = stdout_path.read_bytes()
    stderr_bytes = stderr_path.read_bytes()
    return stdout_bytes, stderr_bytes


def read_enabled_state(data_dir: Path) -> tuple[bool, str]:
    """Return ``(enabled, state_status)``.

    Missing or invalid state files always fail closed to ``False``.
    ``state_status`` is one of ``"ok"``, ``"missing"``, or ``"invalid"``.
    """
    state_path = get_state_path(data_dir)
    if not state_path.exists():
        return False, "missing"
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False, "invalid"
    if not isinstance(raw, dict) or not isinstance(raw.get("enabled"), bool):
        return False, "invalid"
    return raw["enabled"], "ok"


def is_enabled(data_dir: Path) -> bool:
    """Return True only when state.json exists and explicitly sets enabled=true."""
    enabled, _ = read_enabled_state(data_dir)
    return enabled


def write_enabled_state(data_dir: Path, enabled: bool) -> Path:
    """Persist the live enabled/disabled boolean atomically."""
    state_path = get_state_path(data_dir)
    payload = json.dumps({"enabled": bool(enabled)}, indent=2) + "\n"
    atomic_write_text(state_path, payload)
    return state_path


def read_config(data_dir: Path) -> dict[str, Any]:
    """Read optional local TokenWise config (such as configured log scripts)."""
    config_path = get_config_path(data_dir)
    if not config_path.exists():
        return {"log_scripts": []}
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {"log_scripts": []}
    if not isinstance(data, dict):
        return {"log_scripts": []}
    scripts = data.get("log_scripts", [])
    if not isinstance(scripts, list):
        scripts = []
    clean_scripts = [str(s) for s in scripts if isinstance(s, str) and s.strip()]
    return {"log_scripts": clean_scripts}


def write_config(data_dir: Path, *, log_scripts: list[str]) -> Path:
    """Persist local TokenWise configuration atomically."""
    config_path = get_config_path(data_dir)
    deduped: list[str] = []
    seen: set[str] = set()
    for item in log_scripts:
        cleaned = item.strip()
        if not cleaned:
            continue
        key = os.path.normcase(os.path.normpath(cleaned))
        if key not in seen:
            seen.add(key)
            deduped.append(cleaned)
    payload = json.dumps({"log_scripts": deduped}, indent=2) + "\n"
    atomic_write_text(config_path, payload)
    return config_path


def _connect_db(db_path: Path, *, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=SQLITE_CONNECT_TIMEOUT_S)
    else:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=SQLITE_CONNECT_TIMEOUT_S)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
    if not readonly:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
        except sqlite3.Error:
            pass
    return conn


def init_db(data_dir: Path) -> Path:
    """Create the SQLite database and ``runs`` table if needed."""
    db_path = get_db_path(data_dir)
    conn = _connect_db(db_path, readonly=False)
    try:
        with conn:
            conn.executescript(_RUNS_SCHEMA_SQL)
    finally:
        conn.close()
    return db_path


def record_run(data_dir: Path, record: RunRecord) -> None:
    """Insert a completed run telemetry record transactionally."""
    db_path = get_db_path(data_dir)
    conn = _connect_db(db_path, readonly=False)
    try:
        with conn:
            conn.executescript(_RUNS_SCHEMA_SQL)
            conn.execute(
                """
                INSERT INTO runs (
                    run_id, timestamp, session_id, tool_use_id, command, category,
                    status, exit_code, stdout_raw_path, stderr_raw_path,
                    stdout_optimized_path, input_bytes, output_bytes,
                    input_tokens, output_tokens, saved_tokens, estimator,
                    command_duration_ms, optimization_duration_ms, fallback_reason
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    record.run_id,
                    record.timestamp,
                    record.session_id,
                    record.tool_use_id,
                    record.command,
                    record.category,
                    record.status,
                    record.exit_code,
                    record.stdout_raw_path,
                    record.stderr_raw_path,
                    record.stdout_optimized_path,
                    record.input_bytes,
                    record.output_bytes,
                    record.input_tokens,
                    record.output_tokens,
                    record.saved_tokens,
                    record.estimator,
                    record.command_duration_ms,
                    record.optimization_duration_ms,
                    record.fallback_reason,
                ),
            )
    finally:
        conn.close()


def _row_to_record(row: sqlite3.Row) -> RunRecord:
    return RunRecord(
        run_id=row["run_id"],
        timestamp=row["timestamp"],
        session_id=row["session_id"],
        tool_use_id=row["tool_use_id"],
        command=row["command"],
        category=row["category"],
        status=row["status"],
        exit_code=int(row["exit_code"]),
        stdout_raw_path=row["stdout_raw_path"],
        stderr_raw_path=row["stderr_raw_path"],
        stdout_optimized_path=row["stdout_optimized_path"],
        input_bytes=int(row["input_bytes"]),
        output_bytes=int(row["output_bytes"]),
        input_tokens=int(row["input_tokens"]),
        output_tokens=int(row["output_tokens"]),
        saved_tokens=int(row["saved_tokens"]),
        estimator=row["estimator"],
        command_duration_ms=float(row["command_duration_ms"]),
        optimization_duration_ms=float(row["optimization_duration_ms"]),
        fallback_reason=row["fallback_reason"],
    )


def get_run(data_dir: Path, run_id: str) -> RunRecord | None:
    """Fetch a single run record by validated ID, or None if missing."""
    safe_id = validate_run_id(run_id)
    db_path = get_db_path(data_dir)
    if not db_path.is_file():
        return None
    conn = _connect_db(db_path, readonly=True)
    try:
        row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (safe_id,)).fetchone()
        return _row_to_record(row) if row is not None else None
    finally:
        conn.close()


def list_runs(data_dir: Path, *, limit: int = 100) -> list[RunRecord]:
    """Return recent run records ordered newest-first."""
    db_path = get_db_path(data_dir)
    if not db_path.is_file():
        return []
    conn = _connect_db(db_path, readonly=True)
    try:
        rows = conn.execute(
            "SELECT * FROM runs ORDER BY timestamp DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [_row_to_record(r) for r in rows]
    finally:
        conn.close()


def get_summary_stats(data_dir: Path) -> SummaryStats | None:
    """Compute aggregate telemetry statistics across all recorded runs."""
    db_path = get_db_path(data_dir)
    if not db_path.is_file():
        return None
    conn = _connect_db(db_path, readonly=True)
    try:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_runs,
                SUM(CASE WHEN status = 'optimized' THEN 1 ELSE 0 END) AS optimized_runs,
                SUM(CASE WHEN status = 'passthrough' THEN 1 ELSE 0 END) AS passthrough_runs,
                SUM(CASE WHEN status LIKE 'fallback%' THEN 1 ELSE 0 END) AS fallback_runs,
                COALESCE(SUM(input_bytes), 0) AS total_input_bytes,
                COALESCE(SUM(output_bytes), 0) AS total_output_bytes,
                COALESCE(SUM(input_tokens), 0) AS total_input_tokens,
                COALESCE(SUM(output_tokens), 0) AS total_output_tokens,
                COALESCE(SUM(saved_tokens), 0) AS total_saved_tokens,
                COALESCE(AVG(optimization_duration_ms), 0.0) AS avg_optimization_ms,
                MAX(timestamp) AS latest_timestamp
            FROM runs
            """
        ).fetchone()
        if row is None or int(row["total_runs"]) == 0:
            return SummaryStats(
                total_runs=0,
                optimized_runs=0,
                passthrough_runs=0,
                fallback_runs=0,
                total_input_bytes=0,
                total_output_bytes=0,
                total_input_tokens=0,
                total_output_tokens=0,
                total_saved_tokens=0,
                weighted_savings_pct=0.0,
                avg_optimization_ms=0.0,
                latest_timestamp=None,
                estimators=(),
            )
        est_rows = conn.execute("SELECT DISTINCT estimator FROM runs ORDER BY estimator").fetchall()
        total_in_tok = int(row["total_input_tokens"])
        total_saved_tok = int(row["total_saved_tokens"])
        weighted = (total_saved_tok / total_in_tok * 100.0) if total_in_tok > 0 else 0.0
        return SummaryStats(
            total_runs=int(row["total_runs"]),
            optimized_runs=int(row["optimized_runs"] or 0),
            passthrough_runs=int(row["passthrough_runs"] or 0),
            fallback_runs=int(row["fallback_runs"] or 0),
            total_input_bytes=int(row["total_input_bytes"]),
            total_output_bytes=int(row["total_output_bytes"]),
            total_input_tokens=total_in_tok,
            total_output_tokens=int(row["total_output_tokens"]),
            total_saved_tokens=total_saved_tok,
            weighted_savings_pct=weighted,
            avg_optimization_ms=float(row["avg_optimization_ms"]),
            latest_timestamp=row["latest_timestamp"],
            estimators=tuple(str(r["estimator"]) for r in est_rows),
        )
    finally:
        conn.close()
