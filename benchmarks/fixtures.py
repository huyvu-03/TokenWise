"""Deterministic, disposable Windows fixtures for the TokenWise evaluation."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tokenwise.metrics import tokenizer_cache_dir
from tokenwise.storage import get_data_dir


def copy_benchmark_tokenizer(root: Path) -> None:
    """Use the prepared checkout vocabulary for every benchmark fixture."""
    source = tokenizer_cache_dir(get_data_dir(Path.cwd()))
    shutil.copytree(source, tokenizer_cache_dir(get_data_dir(root)), dirs_exist_ok=True)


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

EXPANDED_COMMANDS = {
    "git_log": "git log -2 --stat",
    "git_diff": "git diff",
}

EXPANDED_PROMPTS = {
    "git_log": (
        "Execute exactly git log -2 --stat once, with no additional shell commands. "
        "Report both commit subjects, their author, the number of files changed in the latest commit, "
        "and the filename and change direction for the database migration. Do not modify anything."
    ),
    "git_diff": (
        "Execute exactly git diff once, with no additional shell commands. Report the old and new "
        "database timeout values, the old and new example-db package versions in package-lock.json, "
        "and the names of all changed files. Do not modify anything."
    ),
}

DIFF_PATHS = [f"module_{i:02d}_configuration_with_long_filename.py" for i in range(12)]
DIFF_PATHS += ["database_settings.py", "package-lock.json"]

EXPANDED_RETENTION = {
    "git_log": [b"Fixture baseline", b"Add database migration", b"TokenWise benchmark", b"13 files changed", b"database_migration.sql", b"520 insertions(+)"],
    "git_diff": [b"-DB_TIMEOUT = 5", b"+DB_TIMEOUT = 30", b'-  "example-db": "1.2.3"', b'+  "example-db": "1.2.4"', b"@@", b"index "] + [p.encode() for p in DIFF_PATHS],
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
    if task == "git_diff":
        for path in DIFF_PATHS[:-2]:
            (root / path).write_text("ENABLED = False\n", encoding="utf-8")
        (root / "database_settings.py").write_text("DB_TIMEOUT = 5\n", encoding="utf-8")
        (root / "package-lock.json").write_text('{\n  "example-db": "1.2.3"\n}\n', encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", ".")
    _git(root, "-c", "user.name=TokenWise benchmark", "-c", "user.email=benchmark@example.invalid", "commit", "-qm", "Fixture baseline")
    if task == "git_log":
        for path in [f"module_{i:02d}.txt" for i in range(12)] + ["database_migration.sql"]:
            (root / path).write_text("\n".join(f"-- migration step {i:02d}" for i in range(40)) + "\n", encoding="utf-8")
        _git(root, "add", ".")
        _git(root, "-c", "user.name=TokenWise benchmark", "-c", "user.email=benchmark@example.invalid", "commit", "-qm", "Add database migration")
    if task == "git_diff":
        for path in DIFF_PATHS[:-2]:
            (root / path).write_text("ENABLED = True\n", encoding="utf-8")
        (root / "database_settings.py").write_text("DB_TIMEOUT = 30\n", encoding="utf-8")
        (root / "package-lock.json").write_text('{\n  "example-db": "1.2.4"\n}\n', encoding="utf-8")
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
    if task == "git_log":
        return {"subjects": "fixture baseline" in text and "add database migration" in text,
                "author": "tokenwise benchmark" in text, "file_count": bool(re.search(r"\b13\b", text)),
                "migration": "database_migration.sql" in text and bool(re.search(r"\b(add|added|addition|insert|insertion|new|created)\w*\b|\+", text)),
                "git_state_unchanged": not _git(root, "status", "--short").strip()}
    if task == "git_diff":
        return {"timeout": bool(re.search(r"\b5\b", text)) and bool(re.search(r"\b30\b", text)),
                "versions": "1.2.3" in text and "1.2.4" in text,
                "files": all(path in text for path in DIFF_PATHS),
                "git_state_unchanged": _git(root, "status", "--short").splitlines() == [f" M {p}" for p in sorted(DIFF_PATHS)]}
    return {"component": "storage" in text, "endpoint": "storage.db:5432" in text,
            "error": "db_conn_timeout" in text, "root_cause": "timed out" in text or "connection timeout" in text,
            "git_state_unchanged": not _git(root, "status", "--short").strip()}
