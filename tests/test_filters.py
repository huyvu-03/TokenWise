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


def test_git_log_filter_compacts_headers_indents_and_stat_bars() -> None:
    sample = (
        "commit 1234567890abcdef1234567890abcdef12345678 (HEAD -> main)\n"
        "Author: Alice <alice@example.com>\n"
        "Date:   Mon Dec 28 12:00:00 2026 +0000\n"
        "\n"
        "    Add scoped git support\n"
        "\n"
        "    Preserves full hashes and messages.\n"
        "\n"
        " tokenwise/commands.py | 42 ++++++++++++++++++++++++++++++++++++++++++\n"
        " 1 file changed, 42 insertions(+)\n"
    )
    res = apply_filter("git", sample, ("git.exe", "log", "-n", "1", "--stat"))
    assert res.applied and res.text is not None
    assert "commit 1234567890abcdef1234567890abcdef12345678 (HEAD -> main) | Alice <alice@example.com> | Mon Dec 28 12:00:00 2026 +0000" in res.text
    assert "Add scoped git support" in res.text
    assert "tokenwise/commands.py | 42 (+)" in res.text
    assert "+++++" not in res.text
    assert "1 file changed, 42 insertions(+)" in res.text
    assert len(res.text) < len(sample)

    oneline = "1234567 Add scoped git support\n"
    res_oneline = apply_filter("git", oneline, ("git.exe", "log", "--oneline"))
    assert res_oneline.applied is False
    assert res_oneline.reason == "already_compact"

    custom = "commit 1234567890abcdef1234567890abcdef12345678\ncustom format\n"
    assert apply_filter("git", custom, ("git.exe", "log")).applied is False


def test_git_diff_filter_strips_redundant_labels_and_preserves_lockfiles() -> None:
    sample = (
        "diff --git a/app.py b/app.py\n"
        "index 1111111..2222222 100644\n"
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -1,3 +1,3 @@\n"
        " def greet():\n"
        "-    return 'old'\n"
        "+    return 'new'\n"
        "diff --git a/package-lock.json b/package-lock.json\n"
        "index 3333333..4444444 100644\n"
        "--- a/package-lock.json\n"
        "+++ b/package-lock.json\n"
        "@@ -1,6 +1,6 @@\n"
        "-  \"a\": 1,\n"
        "-  \"b\": 2,\n"
        "-  \"c\": 3,\n"
        "+  \"a\": 10,\n"
        "+  \"b\": 20,\n"
        "+  \"c\": 30,\n"
    )
    res = apply_filter("git", sample, ("git.exe", "diff"))
    assert res.applied and res.text is not None
    assert "diff --git a/app.py b/app.py" in res.text
    assert "@@ -1,3 +1,3 @@" in res.text
    assert "+    return 'new'" in res.text
    assert "index 1111111..2222222" in res.text
    assert "--- a/app.py" not in res.text
    assert '-  "a": 1,\n-  "b": 2,\n-  "c": 3,\n+  "a": 10,\n+  "b": 20,\n+  "c": 30,' in res.text

    stat_sample = (
        " added.py | 30 ++++++++++++++++++++++++++++++\n"
        " deleted.py | 30 ------------------------------\n"
        " mixed.py | 30 +++++++++++++++++++-----------\n"
        " 3 files changed, 49 insertions(+), 41 deletions(-)\n"
    )
    res_stat = apply_filter("git", stat_sample, ("git.exe", "diff", "--stat"))
    assert res_stat.applied and res_stat.text is not None
    assert "added.py | 30 (+)" in res_stat.text
    assert "deleted.py | 30 (-)" in res_stat.text
    assert "mixed.py | 30 +++++++++++++++++++-----------" in res_stat.text

    res_names = apply_filter("git", "M\tapp.py\n", ("git.exe", "diff", "--name-status"))
    assert res_names.applied is False
    assert res_names.reason == "already_compact"


def test_cargo_test_filter_removes_passing_chatter_and_guards_failures() -> None:
    sample = (
        "running 3 tests\n"
        "test alpha::test_one ... ok\n"
        "test alpha::test_two ... ok\n"
        "test alpha::test_slow ... ignored\n"
        "\n"
        "test result: ok. 2 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.01s\n"
    )
    res = apply_filter("cargo_test", sample, ("cargo.exe", "test"))
    assert res.applied and res.text is not None
    assert "test_one ... ok" not in res.text
    assert "test alpha::test_slow ... ignored" in res.text
    assert "test result: ok. 2 passed" in res.text

    failed = (
        "running 1 test\n"
        "test alpha::test_bad ... FAILED\n"
        "test result: FAILED. 0 passed; 1 failed; 0 ignored\n"
    )
    res_fail = apply_filter("cargo_test", failed, ("cargo.exe", "test"))
    assert res_fail.applied is False
    assert res_fail.reason == "cargo_test_contains_failures"


def test_go_test_filter_removes_verbose_passing_and_guards_failures() -> None:
    sample = (
        "=== RUN   TestAlpha\n"
        "--- PASS: TestAlpha (0.00s)\n"
        "=== RUN   TestBeta\n"
        "--- PASS: TestBeta (0.01s)\n"
        "=== RUN   TestSkipped\n"
        "--- SKIP: TestSkipped (0.00s)\n"
        "PASS\n"
        "ok  \texample.com/pkg\t0.025s\n"
    )
    res = apply_filter("go_test", sample, ("go.exe", "test", "-v", "./..."))
    assert res.applied and res.text is not None
    assert "=== RUN   TestAlpha" not in res.text
    assert "=== RUN   TestBeta" not in res.text
    assert "=== RUN   TestSkipped" in res.text
    assert "--- PASS:" not in res.text
    assert "--- SKIP: TestSkipped" in res.text
    assert "ok  \texample.com/pkg\t0.025s" in res.text

    failed = (
        "=== RUN   TestBroken\n"
        "--- FAIL: TestBroken (0.00s)\n"
        "FAIL\texample.com/pkg\t0.012s\n"
    )
    res_fail = apply_filter("go_test", failed, ("go.exe", "test", "-v", "./..."))
    assert res_fail.applied is False
    assert res_fail.reason == "go_test_contains_failures"


def test_git_diff_preserves_unicode_crlf_and_trailing_hunk_whitespace() -> None:
    hunk = '@@ -1 +1 @@\n-old\r\n+value = "a\u2028b\u0085c"  \r\n'
    header = "diff --git a/app.py b/app.py\nindex 1111111..2222222 100644\n"
    sample = header + "--- a/app.py\n+++ b/app.py\n" + hunk
    res = apply_filter("git", sample, ("git.exe", "diff"))
    assert res.text == header + hunk


def test_go_filter_preserves_interleaved_diagnostics_and_nested_failure() -> None:
    diagnostic = (
        "=== RUN   TestParent\n=== RUN   TestParent/child\n"
        "=== PAUSE TestParent/child\n=== CONT  TestParent/child\n"
        "    test.go:9: warning\u2028detail\n"
        "--- PASS: TestParent (0.00s)\n    --- PASS: TestParent/child (0.00s)\n"
    )
    silent = "=== RUN   TestQuiet\n--- PASS: TestQuiet (0.00s)\n"
    summary = "PASS\nok  example.com/pkg 0.01s\n"
    res = apply_filter("go_test", diagnostic + silent + summary)
    assert res.text == diagnostic + summary
    failed = silent + "    --- FAIL: TestParent/child (0.00s)\n" + summary
    assert apply_filter("go_test", failed).applied is False
