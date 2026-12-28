"""Unit tests for pure deterministic pytest, git status, and logs filters."""

from __future__ import annotations

from tokenwise.filters import apply_filter
from tokenwise.filters.git import filter_git_status_output
from tokenwise.filters.logs import filter_logs_output
from tokenwise.filters.pytest import filter_pytest_output


def test_pytest_filter_removes_verbose_passing_and_preserves_warnings_skips_and_summary() -> None:
    sample = (
        "============================= test session starts =============================\n"
        "platform win32 -- Python 3.14.0, pytest-9.2.0, pluggy-1.7.0\n"
        "cachedir: .pytest_cache\n"
        "rootdir: C:\\repo\n"
        "configfile: pyproject.toml\n"
        "collecting ... collected 6 items\n"
        "\n"
        "tests/test_a.py::test_one PASSED [ 16%]\n"
        "tests/test_a.py::test_two[param with spaces] PASSED [ 33%]\n"
        "tests/test_a.py::test_three PASSED [ 50%]\n"
        "tests/test_a.py::test_skip SKIPPED (win32 only) [ 66%]\n"
        "tests/test_a.py::test_xfail XFAIL [ 83%]\n"
        "tests/test_a.py::test_four PASSED [100%]\n"
        "\n"
        "============================== warnings summary ===============================\n"
        "tests/test_a.py::test_one\n"
        "  C:\\repo\\app.py:12: DeprecationWarning: old_api is deprecated\n"
        "\n"
        "-- Docs: https://docs.pytest.org/en/stable/how-to/capture.html\n"
        "============= 4 passed, 1 skipped, 1 xfailed, 1 warning in 0.42s ==============\n"
    )
    res = filter_pytest_output(sample, ("pytest", "-v"))
    assert res.applied is True
    assert res.text is not None
    assert "test_one PASSED" not in res.text
    assert "test_two[param with spaces] PASSED" not in res.text
    assert "platform win32" not in res.text
    # Critical info preserved
    assert "SKIPPED (win32 only)" in res.text
    assert "XFAIL" in res.text
    assert "warnings summary" in res.text
    assert "DeprecationWarning: old_api is deprecated" in res.text
    assert "4 passed, 1 skipped, 1 xfailed, 1 warning in 0.42s" in res.text
    assert len(res.text) < len(sample)


def test_pytest_filter_removes_dot_progress_and_keeps_unexpected_lines() -> None:
    sample = (
        "============================= test session starts =============================\n"
        "platform win32 -- Python 3.14.0\n"
        "collecting ... collected 40 items\n"
        "\n"
        "tests/test_math.py .................... [ 50%]\n"
        "tests/test_text.py .................... [100%]\n"
        "CUSTOM_DIAGNOSTIC: cache rebuilt\n"
        "============================= 40 passed in 1.12s ==============================\n"
    )
    res = filter_pytest_output(sample)
    assert res.applied is True
    assert res.text is not None
    assert "...................." not in res.text
    assert "CUSTOM_DIAGNOSTIC: cache rebuilt" in res.text
    assert "40 passed in 1.12s" in res.text


def test_pytest_filter_rejects_failures_and_unrecognized_output() -> None:
    failed_sample = (
        "============================= test session starts =============================\n"
        "tests/test_a.py::test_bad FAILED [100%]\n"
        "=================================== FAILURES ==================================\n"
        "assert 1 == 2\n"
        "=========================== 1 failed in 0.10s =================================\n"
    )
    assert filter_pytest_output(failed_sample).applied is False
    assert filter_pytest_output("usage: pytest [options] [file_or_dir]").applied is False
    assert filter_pytest_output("").applied is False


def test_git_status_filter_strips_advice_and_blanks_preserves_paths_and_status() -> None:
    sample = (
        "On branch feature/tokenwise\n"
        "Your branch and 'origin/feature/tokenwise' have diverged,\n"
        "and have 2 and 1 different commits each, respectively.\n"
        '  (use "git pull" to merge the remote branch into yours)\n'
        "\n"
        "Changes to be committed:\n"
        '  (use "git restore --staged <file>..." to unstage)\n'
        "\tnew file:   src/new module.py\n"
        "\trenamed:    old_name.py -> new_name.py\n"
        "\n"
        "Changes not staged for commit:\n"
        '  (use "git add/rm <file>..." to update what will be committed)\n'
        '  (use "git restore <file>..." to discard changes in working directory)\n'
        "\tmodified:   README.md\n"
        "\tdeleted:    obsolete.txt\n"
        "\n"
        "Untracked files:\n"
        '  (use "git add <file>..." to include in what will be committed)\n'
        "\tdocs/notes with space.md\n"
        "\n"
    )
    res = filter_git_status_output(sample, ("git", "status"))
    assert res.applied is True
    assert res.text is not None
    assert 'use "git restore' not in res.text
    assert 'use "git pull"' not in res.text
    assert 'use "git add' not in res.text
    assert "\n\n" not in res.text
    # All branch, divergence, headers, status distinctions, and paths preserved
    assert "On branch feature/tokenwise" in res.text
    assert "have diverged," in res.text
    assert "Changes to be committed:" in res.text
    assert "\tnew file:   src/new module.py" in res.text
    assert "\trenamed:    old_name.py -> new_name.py" in res.text
    assert "Changes not staged for commit:" in res.text
    assert "\tmodified:   README.md" in res.text
    assert "\tdeleted:    obsolete.txt" in res.text
    assert "Untracked files:" in res.text
    assert "\tdocs/notes with space.md" in res.text
    assert len(res.text) < len(sample)


def test_git_status_short_and_unrecognized_pass_through() -> None:
    short_out = " M README.md\n?? docs/plan.md\n"
    res = filter_git_status_output(short_out, ("git", "status", "--short"))
    assert res.applied is False
    assert res.reason == "already_compact"

    assert filter_git_status_output("fatal: not a git repository").applied is False
    assert filter_git_status_output("").applied is False


def test_git_filter_keeps_conflict_state_and_advice_like_filenames() -> None:
    sample = (
        "On branch main\n"
        "  (all conflicts fixed but you are still merging)\n\n"
        "Untracked files:\n"
        '  (use "git add <file>..." to include in what will be committed)\n'
        "\t(use 'git add' for this file)\n"
    )
    result = filter_git_status_output(sample)
    assert result.applied and result.text is not None
    assert "all conflicts fixed but you are still merging" in result.text
    assert "\t(use 'git add' for this file)" in result.text


def test_logs_filter_collapses_consecutive_info_debug_and_preserves_diagnostics() -> None:
    sample = (
        "INFO worker started\n"
        "DEBUG polling queue\n"
        "DEBUG polling queue\n"
        "DEBUG polling queue\n"
        "2026-12-28 12:00:00 INFO heartbeat ok\n"
        "2026-12-28 12:00:00 INFO heartbeat ok\n"
        "WARNING slow query detected\n"
        "WARNING slow query detected\n"
        "ERROR connection reset\n"
        "ERROR connection reset\n"
        "Traceback (most recent call last):\n"
        '  File "app.py", line 10, in run\n'
        "    raise RuntimeError('boom')\n"
        "RuntimeError: boom\n"
        "INFO worker shutdown\n"
    )
    res = filter_logs_output(sample)
    assert res.applied is True
    assert res.text is not None
    lines = res.text.splitlines()
    assert lines[0] == "INFO worker started"
    assert lines[1] == "DEBUG polling queue (repeated 3 times)"
    assert lines[2] == "2026-12-28 12:00:00 INFO heartbeat ok (repeated 2 times)"
    # Warnings, errors, and tracebacks are NEVER collapsed
    assert lines.count("WARNING slow query detected") == 2
    assert lines.count("ERROR connection reset") == 2
    assert "Traceback (most recent call last):" in lines
    assert "RuntimeError: boom" in lines
    assert lines[-1] == "INFO worker shutdown"


def test_logs_filter_passthrough_when_no_repeats() -> None:
    sample = "INFO one\nINFO two\nWARNING three\n"
    res = filter_logs_output(sample)
    assert res.applied is False
    assert res.reason == "no_collapsible_repeats"

    assert apply_filter("unknown_cat", "hello").applied is False
