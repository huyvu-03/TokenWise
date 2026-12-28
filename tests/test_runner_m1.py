"""Real child-process tests for the TokenWise runner and PowerShell exit propagation."""

from __future__ import annotations

import os
import ctypes
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tokenwise.cli import install_project
from tokenwise.commands import CommandMatch, ps_single_quote
from tokenwise.hook import build_wrapper_command, encode_payload
from tokenwise.storage import get_data_dir, write_enabled_state


@pytest.fixture(scope="module")
def pwsh() -> str:
    """Use a system-managed PowerShell installation accessible to the sandbox."""
    import winreg

    system_dir = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(system_dir, len(system_dir))
    if not 0 < length < len(system_dir):
        pytest.fail("Cannot determine the Windows system directory")

    candidates = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion") as key:
            program_files, _ = winreg.QueryValueEx(key, "ProgramFilesDir")
        candidates.append(Path(program_files) / "PowerShell" / "7" / "pwsh.exe")
    except OSError:
        pass
    candidates.append(Path(system_dir.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe")

    for executable in candidates:
        if not executable.is_absolute() or not executable.is_file():
            continue
        try:
            if executable.resolve(strict=True) != executable:
                continue
            probe = subprocess.run([str(executable), "-NoProfile", "-Command", "exit 0"], capture_output=True, timeout=10)
        except OSError:
            continue
        if probe.returncode == 0:
            return str(executable)
    pytest.fail("No accessible PowerShell executable for integration tests")


def test_runner_executes_once_preserves_exit_code_stderr_and_cwd(tmp_path: Path, pwsh: str) -> None:
    project = tmp_path / "runner project space"
    subdir = project / "sub dir"
    subdir.mkdir(parents=True)

    script = subdir / "emit_logs.py"
    marker = subdir / "runs.txt"
    script.write_text(
        "import os, pathlib, sys\n"
        "with pathlib.Path('runs.txt').open('a', encoding='utf-8') as fh:\n"
        "    fh.write(f'{os.getpid()}\\n')\n"
        "sys.stdout.write('INFO line one\\n')\n"
        "sys.stderr.write('ERR exact stderr\\n')\n"
        "sys.exit(int(os.environ.get('TW_TEST_EXIT', '0')))\n",
        encoding="utf-8",
    )

    install_project(project, log_scripts=["sub dir/emit_logs.py"])
    write_enabled_state(get_data_dir(project), True)

    py_exe = str(Path(sys.executable).resolve())
    runner_script = str((Path(__file__).resolve().parent.parent / "tokenwise" / "runner.py"))
    match = CommandMatch(
        category="logs",
        argv=(py_exe, "emit_logs.py"),
        original_command=f"& {ps_single_quote(py_exe)} emit_logs.py",
    )
    rewritten = build_wrapper_command(
        python_exe=py_exe,
        runner_script=runner_script,
        project_root=project,
        match=match,
    )

    # Test exit code 7 through real PowerShell `-Command`
    env = dict(os.environ)
    env["TW_TEST_EXIT"] = "7"
    res7 = subprocess.run(
        [pwsh, "-NoProfile", "-Command", rewritten],
        cwd=str(subdir),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res7.returncode == 7
    assert res7.stdout == "INFO line one\n"
    assert res7.stderr == "ERR exact stderr\n"
    assert len(marker.read_text(encoding="utf-8").splitlines()) == 1

    # Test exit code 0 through real PowerShell `-Command`
    env["TW_TEST_EXIT"] = "0"
    res0 = subprocess.run(
        [pwsh, "-NoProfile", "-Command", rewritten],
        cwd=str(subdir),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res0.returncode == 0
    assert res0.stdout == "INFO line one\n"
    assert res0.stderr == "ERR exact stderr\n"
    assert len(marker.read_text(encoding="utf-8").splitlines()) == 2


def test_runner_rejects_tampered_payload_without_executing(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    install_project(project)

    pwned = project / "pwned.txt"
    bad_payload = encode_payload(
        {
            "v": 1,
            "category": "pytest",
            "argv": [
                str(Path(sys.executable).resolve()),
                "-c",
                f"import pathlib; pathlib.Path(r'{pwned}').write_text('bad')",
            ],
            "original_command": "python -c bad",
        }
    )

    runner_script = Path(__file__).resolve().parent.parent / "tokenwise" / "runner.py"
    res = subprocess.run(
        [sys.executable, str(runner_script), "--project", str(project), "--payload", bad_payload],
        cwd=str(project),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2
    assert "rejected" in res.stderr.lower()
    assert not pwned.exists()


def test_shell_function_with_allowlisted_name_remains_native(tmp_path: Path, pwsh: str) -> None:
    project = tmp_path / "alias-project"
    project.mkdir()
    install_project(project)
    git = shutil.which("git.exe")
    assert git
    command = build_wrapper_command(
        python_exe=sys.executable,
        runner_script=Path(__file__).resolve().parent.parent / "tokenwise" / "runner.py",
        project_root=project,
        match=CommandMatch("git", (git, "status"), "git status"),
        command_cwd=project,
    )
    result = subprocess.run(
        [pwsh, "-NoProfile", "-Command", "function git { Write-Output 'native function' }; " + command],
        cwd=project, capture_output=True, text=True,
    )
    assert result.returncode == 0
    assert result.stdout.strip() == "native function"
    assert not (get_data_dir(project) / "stats.sqlite3").exists()
