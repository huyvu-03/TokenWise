"""Tests for the TokenWise Streamlit dashboard data loader and UI behavior."""

from __future__ import annotations

import io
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
    assert len(at.dataframe) == 1
    assert len(at.dataframe[0].value) == 1

    # Raw & optimized outputs are rendered via st.code (plain text, not HTML)
    assert not at.html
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
