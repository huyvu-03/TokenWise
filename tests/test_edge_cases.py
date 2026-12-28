"""Additional focused edge-case and contract tests for M4."""

from __future__ import annotations

import io
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tokenwise import runner
from tokenwise.cli import install_project, main as cli_main
from tokenwise.hook import encode_payload
from tokenwise.storage import get_data_dir, get_hooks_path, list_runs


class _BytesStream:
    def __init__(self) -> None:
        self.buffer = io.BytesIO()

    def write(self, text: str) -> int:
        data = text.encode("utf-8")
        self.buffer.write(data)
        return len(text)

    def flush(self) -> None:
        self.buffer.flush()

    def getvalue(self) -> bytes:
        return self.buffer.getvalue()


def test_core_modules_do_not_import_streamlit_or_tiktoken_at_import_time() -> None:
    code = (
        "import sys, tokenwise.cli, tokenwise.hook, tokenwise.runner, "
        "tokenwise.commands, tokenwise.storage, tokenwise.metrics, tokenwise.filters; "
        "assert 'streamlit' not in sys.modules; "
        "assert 'tiktoken' not in sys.modules"
    )
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_pre_spawn_storage_error_runs_child_once_inherited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "readonly_sim"
    project.mkdir()
    script = project / "once.py"
    marker = project / "runs.txt"
    script.write_text(
        "import pathlib, sys\n"
        "with pathlib.Path('runs.txt').open('a', encoding='utf-8') as fh:\n"
        "    fh.write('1\\n')\n"
        "sys.exit(5)\n",
        encoding="utf-8",
    )
    install_project(project, log_scripts=["once.py"])

    def fail_temp(*args, **kwargs):
        raise PermissionError("simulated read-only sandbox")

    monkeypatch.setattr(runner.tempfile, "TemporaryFile", fail_temp)

    py_exe = str(Path(sys.executable).resolve())
    payload = encode_payload(
        {
            "v": 1,
            "category": "logs",
            "argv": [py_exe, "once.py"],
            "original_command": "python once.py",
        }
    )
    rc = runner.run_wrapped_command(project_root=project, encoded_payload=payload, cwd=project)
    assert rc == 5
    assert len(marker.read_text(encoding="utf-8").splitlines()) == 1


def test_real_pytest_warnings_preserved_and_collection_error_exit2_raw(tmp_path: Path) -> None:
    project = tmp_path / "pytest_warn_err"
    tests_dir = project / "tests"
    tests_dir.mkdir(parents=True)

    lines = ["import warnings\n"]
    for i in range(20):
        if i == 0:
            lines.append(
                "def test_w_0():\n"
                "    warnings.warn('keep this custom warning', UserWarning)\n"
                "    assert True\n"
            )
        else:
            lines.append(f"def test_w_{i}():\n    assert True\n")
    (tests_dir / "test_warn.py").write_text("\n".join(lines), encoding="utf-8")
    (tests_dir / "test_syntax_err.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
    install_project(project)

    py_exe = str(Path(sys.executable).resolve())

    # 1. Passing suite with warning -> optimized, warning preserved!
    p_warn = encode_payload(
        {
            "v": 1,
            "category": "pytest",
            "argv": [py_exe, "-m", "pytest", "-v", "tests/test_warn.py"],
            "original_command": "python -m pytest -v tests/test_warn.py",
        }
    )
    out_w, err_w = _BytesStream(), _BytesStream()
    rc_w = runner.run_wrapped_command(
        project_root=project,
        encoded_payload=p_warn,
        cwd=project,
        stdout_stream=out_w,
        stderr_stream=err_w,
    )
    assert rc_w == 0
    txt_w = out_w.getvalue().decode("utf-8")
    assert "keep this custom warning" in txt_w
    assert "20 passed" in txt_w
    assert "test_w_10 PASSED" not in txt_w
    assert "TokenWise: raw output" in txt_w

    # 2. Collection syntax error -> exit code 2, raw output preserved!
    p_err = encode_payload(
        {
            "v": 1,
            "category": "pytest",
            "argv": [py_exe, "-m", "pytest", "tests/test_syntax_err.py"],
            "original_command": "python -m pytest tests/test_syntax_err.py",
        }
    )
    out_e, err_e = _BytesStream(), _BytesStream()
    rc_e = runner.run_wrapped_command(
        project_root=project,
        encoded_payload=p_err,
        cwd=project,
        stdout_stream=out_e,
        stderr_stream=err_e,
    )
    assert rc_e == 2
    txt_e = out_e.getvalue().decode("utf-8")
    assert "SyntaxError" in txt_e
    assert "TokenWise: raw output" not in txt_e


def test_concurrent_runner_invocations_do_not_drop_records(tmp_path: Path) -> None:
    project = tmp_path / "conc_runner"
    project.mkdir()
    script = project / "burst.py"
    script.write_text(
        "for _ in range(25):\n"
        "    print('INFO burst event')\n",
        encoding="utf-8",
    )
    install_project(project, log_scripts=["burst.py"])

    py_exe = str(Path(sys.executable).resolve())
    payload = encode_payload(
        {
            "v": 1,
            "category": "logs",
            "argv": [py_exe, "burst.py"],
            "original_command": "python burst.py",
        }
    )

    def invoke(_i: int) -> int:
        return runner.run_wrapped_command(
            project_root=project,
            encoded_payload=payload,
            cwd=project,
            stdout_stream=_BytesStream(),
            stderr_stream=_BytesStream(),
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(invoke, range(10)))

    assert codes == [0] * 10
    runs = list_runs(get_data_dir(project), limit=50)
    assert len(runs) == 10
    assert len({r.run_id for r in runs}) == 10


def test_cli_show_rejects_traversal_and_install_preserves_malformed_hooks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "malformed_proj"
    project.mkdir()

    # Path traversal rejected by `show`
    assert cli_main(["show", "../secret", "--project", str(project)]) == 1
    assert "Invalid run ID" in capsys.readouterr().err

    # Malformed `.codex/hooks.json` is NOT overwritten by install
    hooks_path = get_hooks_path(project)
    hooks_path.parent.mkdir(parents=True, exist_ok=True)
    hooks_path.write_text("{ malformed json", encoding="utf-8")

    assert cli_main(["install", "--project", str(project)]) == 1
    assert hooks_path.read_text(encoding="utf-8") == "{ malformed json"
