"""Tests for the TokenWise Streamlit dashboard data loader and UI behavior."""

from __future__ import annotations

import io
import json
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from tokenwise import dashboard_data, runner
from tokenwise.cli import install_project, main as cli_main
from tokenwise.hook import encode_payload
from tokenwise.storage import get_data_dir, get_db_path, read_enabled_state

DASHBOARD_FILE = str(Path(__file__).resolve().parent.parent / "dashboard.py")


def history_components(at: AppTest) -> list:
    return [element for element in at.get("bidi_component") if element.key == "history_table"]


def history_payload(at: AppTest) -> dict:
    return json.loads(history_components(at)[0].proto.json)


def history_ids(at: AppTest) -> list[str]:
    return [row["Run ID"] for row in history_payload(at)["rows"]]


def select_history_row(at: AppTest, row: int) -> AppTest:
    """Seed the component's transient run-ID selection."""
    at.session_state["history_table"] = {"selected": history_ids(at)[row]}
    return at.run()


class _BytesStream:
    def __init__(self) -> None:
        self.buffer = io.BytesIO()

    def write(self, text: str) -> int:
        data = text.encode("utf-8")
        self.buffer.write(data)
        return len(text)

    def flush(self) -> None:
        self.buffer.flush()


def test_parse_dashboard_project_and_missing_db_snapshot(tmp_path: Path) -> None:
    proj = tmp_path / "dash proj"
    proj.mkdir()
    parsed = dashboard_data.parse_dashboard_project(["--project", str(proj)])
    assert parsed == proj.resolve()

    snap = dashboard_data.load_dashboard_snapshot(proj)
    assert snap.db_status == "missing"
    assert snap.enabled is False
    assert snap.state_status == "missing"
    assert snap.runs == ()


def test_dashboard_opens_before_any_data_and_syncs_toggle_with_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "empty_proj"
    project.mkdir()
    install_project(project)

    monkeypatch.setattr(sys, "argv", ["dashboard.py", "--project", str(project)])
    at = AppTest.from_file(DASHBOARD_FILE, default_timeout=15).run()
    assert not at.exception
    assert len(at.metric) == 4
    assert at.metric[0].value == "0"
    assert at.info  # waiting-for-telemetry notice shown
    assert at.toggle(key="tokenwise_enabled_toggle").value is False

    # Flip toggle ON via dashboard -> shared state.json becomes enabled
    at.toggle(key="tokenwise_enabled_toggle").set_value(True).run()
    assert not at.exception
    assert read_enabled_state(get_data_dir(project)) == (True, "ok")

    # Disable via CLI -> dashboard reflects disabled on next refresh
    assert cli_main(["disable", "--project", str(project)]) == 0
    at.run()
    assert not at.exception
    assert at.toggle(key="tokenwise_enabled_toggle").value is False


def test_dashboard_displays_recorded_runs_and_renders_plain_text_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "active_proj"
    project.mkdir()
    script = project / "emit_html_like_logs.py"
    script.write_text(
        "for _ in range(25):\n"
        "    print('INFO <script>alert(1)</script> heartbeat')\n"
        "print('WARNING <img src=x onerror=1> alert')\n",
        encoding="utf-8",
    )
    install_project(project, log_scripts=["emit_html_like_logs.py"])

    # Run wrapper while dashboard is completely stopped
    py_exe = str(Path(sys.executable).resolve())
    payload = encode_payload(
        {
            "v": 1,
            "category": "logs",
            "argv": [py_exe, "emit_html_like_logs.py"],
            "original_command": "python emit_html_like_logs.py",
        }
    )
    out, err = _BytesStream(), _BytesStream()
    rc = runner.run_wrapped_command(
        project_root=project,
        encoded_payload=payload,
        cwd=project,
        stdout_stream=out,
        stderr_stream=err,
    )
    assert rc == 0

    monkeypatch.setattr(sys, "argv", ["dashboard.py", "--project", str(project)])
    at = AppTest.from_file(DASHBOARD_FILE, default_timeout=15).run()
    assert not at.exception
    assert at.metric[0].value == "1"
    assert int(at.metric[1].value.replace(",", "")) > 0
    assert len(history_components(at)) == 1
    assert len(history_ids(at)) == 1

    select_history_row(at, 0)
    assert not at.exception
    # Raw & optimized outputs are rendered via st.code (plain text, not HTML)
    assert all(element.value.strip().startswith('<style>') and '<script' not in element.value for element in at.html)
    code_blocks = [c.value for c in at.code]
    assert any("<script>alert(1)</script>" in c for c in code_blocks)
    assert any("(repeated 25 times)" in c for c in code_blocks)


def test_dashboard_handles_sqlite_unavailability_gracefully(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "locked_proj"
    project.mkdir()
    install_project(project)
    db_path = get_db_path(get_data_dir(project))
    db_path.write_text("not a valid sqlite database", encoding="utf-8")

    monkeypatch.setattr(sys, "argv", ["dashboard.py", "--project", str(project)])
    at = AppTest.from_file(DASHBOARD_FILE, default_timeout=15).run()
    assert not at.exception
    assert at.warning
    assert any("SQLite telemetry could not be read" in w.value for w in at.warning)

    # Also test simulated OperationalError ("database is locked")
    with patch(
        "tokenwise.dashboard_data.get_summary_stats",
        side_effect=sqlite3.OperationalError("database is locked"),
    ):
        snap = dashboard_data.load_dashboard_snapshot(project)
        assert snap.db_status == "unavailable"
        assert "database is locked" in (snap.db_error or "")

def test_dashboard_history_controls_and_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace
    from tokenwise.storage import RunRecord, SummaryStats

    project = tmp_path / "history"
    project.mkdir()
    install_project(project)
    data = get_data_dir(project)
    base = RunRecord(
        run_id="first", timestamp="2026-12-29T10:00:00+00:00",
        session_id=None, tool_use_id=None, command="git status",
        category="git", status="optimized", exit_code=0,
        stdout_raw_path="", stderr_raw_path="", stdout_optimized_path="",
        input_bytes=400, output_bytes=40, input_tokens=100, output_tokens=10,
        saved_tokens=90, estimator="rough_bytes_div4", command_duration_ms=10,
        optimization_duration_ms=2,
    )
    failed = replace(base, run_id="second", timestamp="2026-12-29T11:00:00+00:00",
                     command="python -m pytest", category="pytest", status="fallback_nonzero",
                     exit_code=7, saved_tokens=0, output_tokens=100, estimator="tiktoken:o200k_base")
    third = replace(base, run_id="third", timestamp="2026-12-29T12:00:00+00:00",
                    command="git log", input_tokens=200, output_tokens=80, saved_tokens=120)
    snapshot = replace(
        dashboard_data.load_dashboard_snapshot(project), db_status="ok",
        runs=(third, failed, base),
        stats=SummaryStats(3, 2, 0, 1, 1200, 480, 400, 190, 210, 52.5, 2,
                           third.timestamp, ("rough_bytes_div4", "tiktoken:o200k_base")),
    )
    monkeypatch.setattr(dashboard_data, "load_dashboard_snapshot", lambda *a, **kw: snapshot)
    long_output = "INFO heartbeat\n" * 2000
    monkeypatch.setattr(dashboard_data, "load_run_output_texts", lambda *a: {
        "raw_stdout": long_output, "optimized_stdout": "INFO heartbeat (repeated 2000 times)",
        "raw_stderr": "", "error": None,
    })
    monkeypatch.setattr(sys, "argv", ["dashboard.py", "--project", str(project)])
    at = AppTest.from_file(DASHBOARD_FILE, default_timeout=15).run()
    assert not at.exception
    assert history_ids(at) == ["third", "second", "first"]
    assert not at.code
    assert not any(w.key == "selected_run_id" for w in at.selectbox)
    select_history_row(at, 2)
    assert not at.exception
    assert at.session_state["inspected_run"].run_id == "first"
    assert history_payload(at)["selected"] == "first"
    assert any(c.value.rstrip() == long_output.rstrip() for c in at.code)
    assert any(c.value == "tokenwise show first" for c in at.code)
    at.button(key="close_command_details").click().run()
    assert "inspected_run" not in at.session_state
    assert history_payload(at)["selected"] is None
    at.selectbox(key="history_sort").set_value("Tokens saved (high to low)").run()
    assert history_ids(at) == ["third", "first", "second"]
    assert history_payload(at)["selected"] is None
    at.selectbox(key="history_sort").set_value("Reduction (high to low)").run()
    assert history_ids(at) == ["first", "third", "second"]
    at.text_input(key="history_search").set_value("GIT").run()
    at.multiselect(key="history_category").set_value(["git"]).run()
    at.multiselect(key="history_status").set_value(["optimized"]).run()
    at.multiselect(key="history_method").set_value(["rough_bytes_div4"]).run()
    at.run()
    assert history_ids(at) == ["first", "third"]
    select_history_row(at, 1)
    assert at.session_state["inspected_run"].run_id == "third"
    assert history_payload(at)["selected"] == "third"
    # A new record changes row positions during a refresh. The open dialog
    # keeps the original run record even when it leaves the recent window.
    newer = replace(base, run_id="new", timestamp="2026-12-29T13:00:00+00:00")
    snapshot = replace(snapshot, runs=(newer, failed, base))
    at.run()
    assert at.session_state["inspected_run"].run_id == "third"
    assert any(c.value == "git log" for c in at.code)
    at.button(key="close_command_details").click().run()
    assert "inspected_run" not in at.session_state
    assert history_payload(at)["selected"] is None
    select_history_row(at, 0)
    assert at.session_state["inspected_run"].run_id == "new"
    at.button(key="close_command_details").click().run()
    select_history_row(at, 0)
    assert at.session_state["inspected_run"].run_id == "new"
    at.button(key="close_command_details").click().run()
    assert at.text_input(key="history_search").value == "GIT"
    at.selectbox(key="history_exit").set_value("Nonzero exit").run()
    assert not history_components(at)
    assert any("No matching commands" in notice.value for notice in at.info)
    at.selectbox(key="history_exit").set_value("All").run()
    assert not at.exception
