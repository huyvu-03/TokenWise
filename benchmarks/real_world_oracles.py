"""Independent acceptance tests for the repository benchmark (run after each session)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Test the disposable checkout rather than the evaluator's own package.
sys.path.insert(0, str(Path.cwd()))

PROSE = "Branch: main\nStaged: staged.txt\nUnstaged: modified.txt\nUntracked: new file.txt"
PORCELAIN = '## main\nM  staged.txt\n M modified.txt\n?? "new file.txt"'
TABLE = "Branch: `main`\n| Staged | `staged.txt` | `M ` |\n| Modified | `modified.txt` | ` M` |\n| Untracked | `new file.txt` | `??` |"


@pytest.mark.parametrize("answer", [PROSE, PORCELAIN, TABLE])
def test_r1_correct(tmp_path, answer):
    from benchmarks.fixtures import check_result, create_fixture

    root = tmp_path / "repo"
    create_fixture(root, "git")
    assert all(check_result(root, "git", answer).values())


@pytest.mark.parametrize("answer", [
    PROSE.replace("Staged: staged.txt\nUnstaged: modified.txt", "Staged: modified.txt\nUnstaged: staged.txt"),
    PROSE.replace("Untracked: new file.txt", ""),
    PROSE.replace("Staged: staged.txt", "Unstaged: staged.txt"),
    PROSE + "\nUnstaged: staged.txt",
    PROSE.replace("Branch: main", "Branch: domain"),
    PORCELAIN.replace("M  staged.txt", " M staged.txt"),
    PORCELAIN.replace(" M modified.txt", "M  modified.txt"),
    PROSE.replace("staged.txt", "other-staged.txt"),
])
def test_r1_incorrect(tmp_path, answer):
    from benchmarks.fixtures import check_result, create_fixture

    root = tmp_path / "repo"
    create_fixture(root, "git")
    assert not all(check_result(root, "git", answer).values())


def test_r1_changed_state(tmp_path):
    from benchmarks.fixtures import _git, check_result, create_fixture

    root = tmp_path / "repo"
    create_fixture(root, "git")
    _git(root, "add", "modified.txt")
    assert not all(check_result(root, "git", PROSE).values())


STREAMS = {"raw_stdout": "stdout.raw", "optimized_stdout": "stdout.optimized", "raw_stderr": "stderr.raw"}
VALUES = {"raw_stdout": b"original unique\xff", "optimized_stdout": b"emitted unique", "raw_stderr": b"stderr unique"}
CASES = [(), ("raw_stdout",), ("optimized_stdout",), ("raw_stderr",), tuple(STREAMS)]


@pytest.mark.parametrize("missing", CASES)
def test_r2_loader(tmp_path, missing):
    from tokenwise.dashboard_data import load_run_output_texts
    from tokenwise.storage import get_run_output_dir

    data = tmp_path / ".tokenwise"
    run_id = "oracle-run-01"
    output = get_run_output_dir(data, run_id)
    output.mkdir(parents=True)
    for key, filename in STREAMS.items():
        if key not in missing:
            (output / filename).write_bytes(VALUES[key])
    texts = load_run_output_texts(data, run_id)
    for key in STREAMS:
        assert texts[key] == (None if key in missing else VALUES[key].decode("utf-8", errors="replace"))


def test_r2_empty_loader(tmp_path):
    from tokenwise.dashboard_data import load_run_output_texts
    from tokenwise.storage import get_run_output_dir

    data = tmp_path / ".tokenwise"
    output = get_run_output_dir(data, "oracle-run-02")
    output.mkdir(parents=True)
    for filename in STREAMS.values():
        (output / filename).write_bytes(b"")
    texts = load_run_output_texts(data, "oracle-run-02")
    assert all(texts[key] == "" for key in STREAMS)


@pytest.mark.parametrize("missing,empty", [(m, False) for m in CASES] + [((), True)])
def test_r2_dialog(tmp_path, monkeypatch, missing, empty):
    from streamlit.testing.v1 import AppTest
    from tokenwise.storage import RunRecord, get_data_dir, get_run_output_dir, record_run

    root = tmp_path / "project"
    data = get_data_dir(root)
    run_id = "oracle-run-03"
    output = get_run_output_dir(data, run_id)
    output.mkdir(parents=True)
    for key, filename in STREAMS.items():
        if key not in missing:
            (output / filename).write_bytes(b"" if empty else VALUES[key])
    record_run(data, RunRecord(
        run_id, "2026-12-29T12:00:00+00:00", None, None, "git status", "git", "optimized", 0,
        str(output / STREAMS["raw_stdout"]), str(output / STREAMS["raw_stderr"]),
        str(output / STREAMS["optimized_stdout"]), 30, 10, 10, 4, 6, "tiktoken:o200k_base", 10, 1,
    ))
    monkeypatch.setattr(sys, "argv", ["dashboard.py", "--project", str(root)])
    at = AppTest.from_file(str(Path.cwd() / "dashboard.py"), default_timeout=20).run()
    assert not at.exception
    at.session_state["history_table"] = {"selected": run_id}
    at.run()
    assert not at.exception
    blocks = [str(element.value) for element in at.code]
    assert any(f"tokenwise show {run_id}" in block for block in blocks)
    assert any(f"tokenwise show {run_id} --optimized" in block for block in blocks)
    for key in STREAMS:
        if key not in missing and not empty:
            assert any(VALUES[key].decode("utf-8", errors="replace") in block for block in blocks)
    visible = "\n".join(str(element.value) for kind in ("code", "error", "warning", "info", "markdown", "caption", "text")
                        for element in getattr(at, kind)).casefold()
    if missing:
        assert any(word in visible for word in ("unavailable", "missing", "could not", "not found", "failed to read"))
        for key in missing:
            filename = STREAMS[key]
            label = {"raw_stdout": "original stdout", "optimized_stdout": "emitted stdout", "raw_stderr": "stderr"}[key]
            assert filename in visible or label in visible or key.replace("_", " ") in visible
    if empty:
        assert "empty" in visible
        assert "raw stderr" in visible or "empty stderr" in visible
        stream_messages = [line for line in visible.splitlines()
                           if any(word in line for word in ("stdout", "stderr", "file unavailable", "saved run files"))
                           and "actual model input usage is unavailable" not in line]
        assert not any("unavailable" in line or "missing" in line for line in stream_messages)
