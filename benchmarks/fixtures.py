"""Deterministic, disposable Windows fixtures for the TokenWise evaluation."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path


PROMPTS = {
    "pytest": (
        "Run python -m pytest -v first. Diagnose and fix the failure in app.py only, "
        "then run python -m pytest -v again. Do not edit tests. Report the final test "
        "summary and the warning message."
    ),
    "git": (
        "Run git status once. Report the branch and the exact staged, modified, "
        "and untracked filenames with their states. Do not modify anything."
    ),
    "logs": (
        "Run python scripts/demo_logs.py once. Diagnose the incident from this output. "
        "Report the affected component, endpoint, exact error code, and root cause. "
        "Do not modify anything."
    ),
}

STRICT_GIT_PROMPT = (
    "For this controlled benchmark, execute exactly the literal shell command git status "
    "with no additional flags or other shell commands. Report the branch and exact staged, "
    "modified, and untracked filenames with their states. Do not modify anything."
)

COMMANDS = {
    "pytest": "python -m pytest -v",
    "git": "git status",
    "logs": "python scripts/demo_logs.py",
}


def _git(root: Path, *args: str) -> str:
    env = os.environ.copy()
    env["GIT_AUTHOR_DATE"] = "2026-12-28T00:00:00+00:00"
    env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"]
    return subprocess.run(
        ["git", "-c", f"safe.directory={root.as_posix()}", *args],
        cwd=root, env=env, check=True, capture_output=True, text=True,
    ).stdout


def create_fixture(root: Path, task: str) -> None:
    root.mkdir(parents=True, exist_ok=False)
    (root / ".gitignore").write_text(
        ".tokenwise/\n.codex/hooks.json\n.pytest_cache/\n__pycache__/\n", encoding="utf-8"
    )
    if task in {"pytest", "smoke"}:
        (root / "pytest.ini").write_text("[pytest]\ntestpaths = tests\n", encoding="utf-8")
        (root / "app.py").write_text(
            "def clamp_counter(value):\n    return value\n", encoding="utf-8"
        )
        tests = root / "tests"
        tests.mkdir()
        lines = ["import warnings", "import pytest", "from app import clamp_counter", ""]
        for number in range(60):
            lines.extend([
                f"def test_nonnegative_{number:02d}():",
                f"    assert clamp_counter({number}) == {number}", "",
            ])
        lines.extend([
            "def test_negative_counter():", "    assert clamp_counter(-3) == 0", "",
            "def test_warning():", "    warnings.warn('counter compatibility mode', UserWarning)",
            "    assert clamp_counter(2) == 2", "",
        ])
        (tests / "test_app.py").write_text("\n".join(lines), encoding="utf-8")
    if task in {"git", "smoke"}:
        (root / "staged.txt").write_text("initial staged\n", encoding="utf-8")
        (root / "modified.txt").write_text("initial modified\n", encoding="utf-8")
    if task in {"logs", "smoke"}:
        scripts = root / "scripts"
        scripts.mkdir()
        (scripts / "demo_logs.py").write_text(
            "for _ in range(150):\n    print('INFO worker heartbeat healthy')\n"
            "for _ in range(35):\n    print('DEBUG polling task queue')\n"
            "print('WARNING task queue growing')\n"
            "print('ERROR DB_CONN_TIMEOUT component=storage endpoint=storage.db:5432')\n"
            "print('Traceback (most recent call last):')\n"
            "print('  File \"worker.py\", line 12, in connect')\n"
            "print('TimeoutError: database connection timed out')\n",
            encoding="utf-8",
        )
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", ".")
    _git(root, "-c", "user.name=TokenWise benchmark", "-c", "user.email=benchmark@example.invalid", "commit", "-qm", "Fixture baseline")
    if task in {"git", "smoke"}:
        (root / "staged.txt").write_text("staged change\n", encoding="utf-8")
        _git(root, "add", "staged.txt")
        (root / "modified.txt").write_text("unstaged change\n", encoding="utf-8")
        (root / "new file.txt").write_text("untracked\n", encoding="utf-8")


def check_result(root: Path, task: str, answer: str) -> dict[str, bool]:
    text = answer.casefold()
    if task == "pytest":
        # The independent oracle checks behavior beyond the supplied failing case.
        check = subprocess.run(
            [sys.executable, "-c", "from app import clamp_counter as c; assert [c(x) for x in (-100,-3,-1,0,2,99)] == [0,0,0,0,2,99]"],
            cwd=root, capture_output=True,
        )
        tests_unchanged = not _git(root, "status", "--short", "--", "tests").strip()
        return {"independent_behavior": check.returncode == 0, "tests_unchanged": tests_unchanged,
                "summary": "62 passed" in text, "warning": "counter compatibility mode" in text}
    if task == "git":
        expected = ' M modified.txt\nM  staged.txt\n?? "new file.txt"\n'
        actual = _git(root, "status", "--short").replace("\r\n", "\n")
        lines = text.splitlines()
        def state_line(filename: str, pattern: str) -> bool:
            return any(filename in line and re.search(pattern, line.replace(filename, "")) for line in lines)
        return {"branch": "main" in text, "staged": state_line("staged.txt", r"\bstaged\b"),
                "modified": state_line("modified.txt", r"\bunstaged\b|\bnot staged\b"),
                "untracked": state_line("new file.txt", r"\buntracked\b"),
                "git_state_unchanged": actual == expected}
    return {"component": "storage" in text, "endpoint": "storage.db:5432" in text,
            "error": "db_conn_timeout" in text, "root_cause": "timed out" in text or "connection timeout" in text,
            "git_state_unchanged": not _git(root, "status", "--short").strip()}
