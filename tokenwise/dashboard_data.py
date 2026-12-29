"""Read-only data loader and formatting helpers for the TokenWise Streamlit dashboard."""

from __future__ import annotations

import argparse
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from tokenwise.cli import is_hook_installed
from tokenwise.storage import (
    RunRecord,
    SummaryStats,
    get_data_dir,
    get_db_path,
    get_summary_stats,
    list_runs,
    read_config,
    read_enabled_state,
    read_run_streams,
    resolve_project_root,
    write_enabled_state,
)


@dataclass(frozen=True)
class DashboardSnapshot:
    project_root: Path
    data_dir: Path
    hook_installed: bool
    enabled: bool
    state_status: str  # "ok" | "missing" | "invalid"
    log_scripts: tuple[str, ...]
    db_status: str  # "ok" | "missing" | "empty" | "unavailable"
    db_error: str | None
    stats: SummaryStats | None
    runs: tuple[RunRecord, ...]
    refreshed_at_utc: str


def parse_dashboard_project(argv: Sequence[str] | None = None) -> Path:
    """Parse optional ``--project <path>`` CLI argument using CLI root conventions."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--project", default=None)
    args, _unknown = parser.parse_known_args(list(argv) if argv is not None else [])
    return resolve_project_root(args.project)


def load_dashboard_snapshot(project_root: Path, *, limit: int = 50) -> DashboardSnapshot:
    """Load current state, summary metrics, and recent runs without raising on DB errors."""
    resolved_project = project_root.resolve()
    data_dir = get_data_dir(resolved_project)
    hook_installed = is_hook_installed(resolved_project)
    enabled, state_status = read_enabled_state(data_dir)
    config = read_config(data_dir)
    log_scripts = tuple(config.get("log_scripts", []))
    refreshed_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    db_path = get_db_path(data_dir)
    if not db_path.is_file():
        return DashboardSnapshot(
            project_root=resolved_project,
            data_dir=data_dir,
            hook_installed=hook_installed,
            enabled=enabled,
            state_status=state_status,
            log_scripts=log_scripts,
            db_status="missing",
            db_error=None,
            stats=None,
            runs=(),
            refreshed_at_utc=refreshed_at,
        )

    try:
        stats = get_summary_stats(data_dir)
        runs = tuple(list_runs(data_dir, limit=limit))
    except (sqlite3.Error, OSError) as exc:
        return DashboardSnapshot(
            project_root=resolved_project,
            data_dir=data_dir,
            hook_installed=hook_installed,
            enabled=enabled,
            state_status=state_status,
            log_scripts=log_scripts,
            db_status="unavailable",
            db_error=str(exc),
            stats=None,
            runs=(),
            refreshed_at_utc=refreshed_at,
        )

    db_status = "empty" if (stats is None or stats.total_runs == 0) else "ok"
    return DashboardSnapshot(
        project_root=resolved_project,
        data_dir=data_dir,
        hook_installed=hook_installed,
        enabled=enabled,
        state_status=state_status,
        log_scripts=log_scripts,
        db_status=db_status,
        db_error=None,
        stats=stats,
        runs=runs,
        refreshed_at_utc=refreshed_at,
    )


def set_dashboard_enabled(project_root: Path, enabled: bool) -> None:
    """Update the shared live enabled flag atomically."""
    write_enabled_state(get_data_dir(project_root.resolve()), enabled)


def load_run_output_texts(
    data_dir: Path, run_id: str
) -> dict[str, Any]:
    """Read raw stdout, emitted stdout, and raw stderr as plain UTF-8-decoded text."""
    result: dict[str, Any] = {
        "raw_stdout": None,
        "optimized_stdout": None,
        "raw_stderr": None,
        "error": None,
    }
    try:
        raw_out, raw_err = read_run_streams(data_dir, run_id, optimized=False)
        result["raw_stdout"] = raw_out.decode("utf-8", errors="replace")
        result["raw_stderr"] = raw_err.decode("utf-8", errors="replace")
    except Exception as exc:
        result["error"] = f"Raw output unavailable: {exc}"
        return result

    try:
        opt_out, _ = read_run_streams(data_dir, run_id, optimized=True)
        result["optimized_stdout"] = opt_out.decode("utf-8", errors="replace")
    except Exception:
        result["optimized_stdout"] = None
    return result


def build_activity_rows(runs: Sequence[RunRecord]) -> list[dict[str, Any]]:
    """Build clean tabular rows for the recent command activity dataframe."""
    rows: list[dict[str, Any]] = []
    for run in runs:
        savings_pct = (
            (run.saved_tokens / run.input_tokens * 100.0)
            if run.input_tokens > 0
            else 0.0
        )
        rows.append(
            {
                "Timestamp": run.timestamp,
                "Category": run.category,
                "Command": run.command,
                "Status": run.status,
                "Estimator": run.estimator,
                "Exit": run.exit_code,
                "Input tokens": run.input_tokens,
                "Output tokens": run.output_tokens,
                "Saved tokens": run.saved_tokens,
                "Savings %": round(savings_pct, 1),
                "Cmd ms": round(run.command_duration_ms, 1),
                "Opt ms": round(run.optimization_duration_ms, 2),
                "Run ID": run.run_id,
            }
        )
    return rows


def format_freshness(latest_timestamp: str | None) -> str:
    """Return a human-readable freshness description for the newest recorded run."""
    if not latest_timestamp:
        return "No runs recorded yet"
    try:
        ts = datetime.fromisoformat(latest_timestamp)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        delta_s = max(0, int((datetime.now(timezone.utc) - ts).total_seconds()))
    except ValueError:
        return latest_timestamp
    if delta_s < 5:
        return "Updated just now"
    if delta_s < 60:
        return f"Last run {delta_s}s ago"
    if delta_s < 3600:
        return f"Last run {delta_s // 60}m ago"
    return f"Last run {delta_s // 3600}h ago"
