"""Unit tests for TokenWise command classification, tokenization, and validation."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from tokenwise.commands import (
    classify_command,
    resolve_native_executable,
    tokenize_simple_command,
    validate_decoded_command,
)


def _make_fake_bin(tmp_path: Path, names: list[str]) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        (bin_dir / name).write_bytes(b"MZ")
    return bin_dir


def test_tokenize_simple_and_quoted_paths() -> None:
    assert tokenize_simple_command("pytest -v tests/test_a.py") == [
        "pytest",
        "-v",
        "tests/test_a.py",
    ]
    assert tokenize_simple_command('pytest "tests/my dir/test_a.py"') == [
        "pytest",
        "tests/my dir/test_a.py",
    ]
    assert tokenize_simple_command("python -m pytest 'tests/dir 1/test_b.py'") == [
        "python",
        "-m",
        "pytest",
        "tests/dir 1/test_b.py",
    ]
    assert tokenize_simple_command("pytest tests/test_a.py::TestCls::test_ok") == [
        "pytest",
        "tests/test_a.py::TestCls::test_ok",
    ]
    assert tokenize_simple_command("& 'C:/Program Files/Python/python.exe' -m pytest") == [
        "C:/Program Files/Python/python.exe", "-m", "pytest"
    ]
    assert tokenize_simple_command('pytest "tests/sandbox.{guid}/test_a.py"') == [
        "pytest", "tests/sandbox.{guid}/test_a.py"
    ]
    assert tokenize_simple_command("& 'C:/sandbox.{guid}/python.exe' -m pytest") == [
        "C:/sandbox.{guid}/python.exe", "-m", "pytest"
    ]


@pytest.mark.parametrize(
    "bad_cmd",
    [
        "",
        "   ",
        "pytest | Select-String err",
        "pytest && echo hi",
        "pytest; whoami",
        "pytest > out.txt",
        "pytest 2>&1",
        "pytest $(whoami)",
        "pytest $env:PATH",
        "pytest `n",
        "pytest tests/*.py",
        "pytest tests/test_?.py",
        "pytest tests/test_a.py::test_x[1]",
        "pytest # comment",
        "pytest\necho hi",
        'pytest "unclosed',
        "pytest 'unclosed",
        'pytest "a"b',
        'pytest "a\\"b"',
        "FOO=1 pytest",
        "pytest @args",
        "pytest %PATH%",
        '"C:/Python/python.exe" -m pytest',
        "pytest “tests/a.py”",
        "pytest { Get-Location }",
        "& { pytest -v }",
        "pytest tests/sandbox.{guid}/test_a.py",
        "git -C sandbox.{guid} status",
        'pytest "tests/{guid}/test_a.py"}',
        'pytest "tests/{guid}/test_a.py"{',
        'pytest "tests/{guid}/$env:USERNAME/test_a.py"',
        'pytest "tests/{guid}/$(Get-Location)/test_a.py"',
        "pytest @{ path = 'tests/a.py' }",
    ],
)
def test_tokenize_rejects_shell_syntax_and_uncertain_quoting(bad_cmd: str) -> None:
    assert tokenize_simple_command(bad_cmd) is None


def test_resolve_native_executable_prefers_first_path_match_and_rejects_shims(
    tmp_path: Path,
) -> None:
    shim_dir = _make_fake_bin(tmp_path / "shim", ["pytest.cmd"])
    exe_dir = _make_fake_bin(tmp_path / "exe", ["pytest.exe", "git.exe"])

    # Shim appears before exe on PATH -> must NOT bypass shim to run later .exe
    env_shim_first = {
        "PATH": f"{shim_dir}{os.pathsep}{exe_dir}",
        "PATHEXT": ".COM;.EXE;.BAT;.CMD",
    }
    assert (
        resolve_native_executable(
            "pytest", allowed_names=frozenset({"pytest", "pytest.exe"}), env=env_shim_first
        )
        is None
    )

    # .ps1 shim in same dir also causes passthrough
    (exe_dir / "git.ps1").write_text("Write-Output shim", encoding="utf-8")
    env_exe_only = {"PATH": str(exe_dir), "PATHEXT": ".COM;.EXE;.BAT;.CMD"}
    assert (
        resolve_native_executable(
            "git", allowed_names=frozenset({"git", "git.exe"}), env=env_exe_only
        )
        is None
    )

    # Pure .exe on PATH resolves cleanly
    resolved = resolve_native_executable(
        "pytest", allowed_names=frozenset({"pytest", "pytest.exe"}), env=env_exe_only
    )
    assert resolved == str((exe_dir / "pytest.exe").resolve())


def test_resolve_native_executable_never_searches_cwd_for_bare_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()
    (cwd_dir / "git.exe").write_bytes(b"MZ")
    monkeypatch.chdir(cwd_dir)

    empty_env = {"PATH": str(tmp_path / "empty_path"), "PATHEXT": ".EXE"}
    assert (
        resolve_native_executable(
            "git", allowed_names=frozenset({"git", "git.exe"}), cwd=cwd_dir, env=empty_env
        )
        is None
    )


def test_classify_pytest_git_and_configured_logs(tmp_path: Path) -> None:
    project = tmp_path / "proj with space"
    project.mkdir()
    scripts_dir = project / "scripts"
    scripts_dir.mkdir()
    log_script = scripts_dir / "demo_logs.py"
    log_script.write_text("print('INFO ok')\n", encoding="utf-8")

    bin_dir = _make_fake_bin(tmp_path, ["python.exe", "pytest.exe", "git.exe"])
    env = {"PATH": str(bin_dir), "PATHEXT": ".EXE"}

    m_pytest = classify_command("pytest -v tests/test_a.py", project_root=project, env=env)
    assert m_pytest is not None
    assert m_pytest.category == "pytest"
    assert m_pytest.argv[1:] == ("-v", "tests/test_a.py")

    m_m_pytest = classify_command(
        'python -m pytest -q "tests/dir space/test_x.py"', project_root=project, env=env
    )
    assert m_m_pytest is not None
    assert m_m_pytest.category == "pytest"
    assert m_m_pytest.argv[1:] == ("-m", "pytest", "-q", "tests/dir space/test_x.py")

    m_git = classify_command("git status", project_root=project, env=env)
    assert m_git is not None
    assert m_git.category == "git"
    assert m_git.argv[1:] == ("status",)

    m_git_short = classify_command("git status --short", project_root=project, env=env)
    assert m_git_short is not None
    assert m_git_short.category == "git"
    assert m_git_short.argv[1:] == ("status", "--short")

    # Unconfigured log script is rejected
    assert (
        classify_command("python scripts/demo_logs.py", project_root=project, env=env)
        is None
    )

    # Configured log script is accepted (both from project root and nested cwd)
    m_logs = classify_command(
        "python scripts/demo_logs.py",
        project_root=project,
        log_scripts=["scripts/demo_logs.py"],
        env=env,
    )
    assert m_logs is not None
    assert m_logs.category == "logs"
    assert m_logs.argv[1:] == ("scripts/demo_logs.py",)

    m_logs_nested = classify_command(
        "python demo_logs.py",
        project_root=project,
        cwd=scripts_dir,
        log_scripts=["scripts/demo_logs.py"],
        env=env,
    )
    assert m_logs_nested is not None
    assert m_logs_nested.category == "logs"

    # Reject unsupported commands & flags
    for unsupported in [
        "pytest -k foo",
        "pytest --maxfail=1",
        "git diff --output=out.txt",
        "git status --porcelain",
        "git add .",
        "python -c \"print(1)\"",
        "python scripts/demo_logs.py --extra",
        "echo hello",
    ]:
        assert (
            classify_command(
                unsupported,
                project_root=project,
                log_scripts=["scripts/demo_logs.py"],
                env=env,
            )
            is None
        )


def test_validate_decoded_command_rechecks_allowlist(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    script = project / "demo.py"
    script.write_text("print('hi')\n", encoding="utf-8")

    py_exe = str(Path(sys.executable).resolve())
    assert validate_decoded_command(
        "pytest", [py_exe, "-m", "pytest", "-v"], project_root=project
    )
    assert validate_decoded_command(
        "logs", [py_exe, "demo.py"], project_root=project, log_scripts=["demo.py"]
    )

    # Tampered argv must fail validation
    assert not validate_decoded_command(
        "pytest", [py_exe, "-c", "import os"], project_root=project
    )
    assert not validate_decoded_command(
        "pytest", [py_exe, "-m", "pytest", "-k", "secret"], project_root=project
    )
    assert not validate_decoded_command(
        "logs", [py_exe, "other.py"], project_root=project, log_scripts=["demo.py"]
    )
    assert not validate_decoded_command(
        "git", ["git", "status"], project_root=project  # non-absolute exe
    )


def test_classify_brace_paths_and_validate_literal_argv(tmp_path: Path) -> None:
    project = tmp_path / "project {literal}"
    project.mkdir()
    bin_dir = _make_fake_bin(tmp_path / "sandbox.{guid}", ["git.exe", "python.exe", "pytest.exe"])
    env = {"PATH": str(bin_dir), "PATHEXT": ".EXE"}
    script = project / "logs {literal}.py"
    script.touch()
    config = {"project_root": project, "cwd": project, "log_scripts": [script.name]}
    cases = [
        ("git status", "git.exe", ("status",)),
        (f'git -C "{project.as_posix()}" status', "git.exe", ("-C", project.as_posix(), "status")),
        (f'git -c "safe.directory={project.as_posix()}" status', "git.exe",
         ("-c", f"safe.directory={project.as_posix()}", "status")),
        ("pytest 'tests/{literal}/test_a.py'", "pytest.exe", ("tests/{literal}/test_a.py",)),
        (f'& "{(bin_dir / "python.exe").as_posix()}" -m pytest "tests/{{literal}}/test_a.py"',
         "python.exe", ("-m", "pytest", "tests/{literal}/test_a.py")),
        (f'python "{script.name}"', "python.exe", (script.name,)),
    ]
    for command, name, args in cases:
        match = classify_command(command, **config, env=env)
        assert match is not None, command
        assert match.argv == (str((bin_dir / name).resolve()), *args)
        assert validate_decoded_command(match.category, match.argv, **config)

    # Quoting does not authorize flags or paths outside the project.
    outside = tmp_path / "outside {literal}"
    outside.mkdir()
    for command in [
        f'git -C "{outside.as_posix()}" status',
        f'git -c "safe.directory={outside.as_posix()}" status',
        'git diff "--output={literal}.txt"',
        'python "unconfigured {literal}.py"',
        'python -c "{literal}"',
    ]:
        assert classify_command(command, **config, env=env) is None, command


def test_classify_and_validate_git_scoped_safe_directory_and_dir_flags(
    tmp_path: Path,
) -> None:
    project = tmp_path / "proj with space"
    subdir = project / "nested"
    other = tmp_path / "other_repo"
    subdir.mkdir(parents=True)
    other.mkdir()

    bin_dir = _make_fake_bin(tmp_path, ["git.exe"])
    git_exe = str((bin_dir / "git.exe").resolve())
    env = {"PATH": str(bin_dir), "PATHEXT": ".EXE"}

    proj_posix = project.as_posix()
    subdir_posix = subdir.as_posix()
    other_posix = other.as_posix()

    accepted = [
        (f'git -c "safe.directory={proj_posix}" status', ("-c", f"safe.directory={proj_posix}", "status")),
        (f'git -C "{proj_posix}" status', ("-C", proj_posix, "status")),
        (
            f'git -C "{subdir_posix}" -c "safe.directory={proj_posix}" status --short',
            ("-C", subdir_posix, "-c", f"safe.directory={proj_posix}", "status", "--short"),
        ),
        (
            f'git -c "safe.directory={proj_posix}" -C "{subdir_posix}" status',
            ("-c", f"safe.directory={proj_posix}", "-C", subdir_posix, "status"),
        ),
        ("git -c safe.directory=. status", ("-c", "safe.directory=.", "status")),
        ("git -C nested status", ("-C", "nested", "status")),
    ]

    for cmd, expected_args in accepted:
        match = classify_command(cmd, project_root=project, cwd=project, env=env)
        assert match is not None, cmd
        assert match.category == "git"
        assert match.argv == (git_exe, *expected_args)
        assert validate_decoded_command(
            "git", match.argv, project_root=project, cwd=project
        )

    rejected = [
        f'git -c "safe.directory={other_posix}" status',
        f'git -C "{other_posix}" status',
        "git -C .. status",
        "git -c safe.directory=.. status",
        "git -c safe.directory=* status",
        "git -c safe.directory= status",
        "git -c safe.directory status",
        "git -c core.pager=cat status",
        "git -c color.status=always status",
        "git -c status.short=true status",
        "git -c safe.directory=. -c safe.directory=. status",
        "git -C . -C . status",
        "git --git-dir .git status",
        "git -c safe.directory=. add .",
        "git status -c safe.directory=.",
        "git -c",
        "git -C",
    ]

    for cmd in rejected:
        assert classify_command(cmd, project_root=project, cwd=project, env=env) is None, cmd

    # Git evaluates relative config paths after changing directory with -C.
    assert classify_command(
        "git -C .. -c safe.directory=.. status",
        project_root=project, cwd=subdir, env=env,
    ) is None

    # Decoded payload validator also rejects tampered git flags
    assert not validate_decoded_command(
        "git", [git_exe, "-c", "core.fsmonitor=evil", "status"], project_root=project
    )
    assert not validate_decoded_command(
        "git", [git_exe, "-c", f"safe.directory={other_posix}", "status"], project_root=project
    )
    assert not validate_decoded_command(
        "git", [git_exe, "-C", other_posix, "status"], project_root=project
    )
    assert not validate_decoded_command(
        "git", [git_exe, "-c", "safe.directory=*", "status"], project_root=project
    )


def test_classify_and_validate_git_log_diff_cargo_and_go_test(tmp_path: Path) -> None:
    project = tmp_path / "polyglot"
    project.mkdir()
    bin_dir = _make_fake_bin(tmp_path, ["git.exe", "cargo.exe", "go.exe"])
    env = {"PATH": str(bin_dir), "PATHEXT": ".EXE"}

    accepted = [
        ("git log -n 10 --stat", "git"),
        ("git log -5 --no-merges HEAD", "git"),
        ("git log --max-count=20 -- tokenwise/cli.py", "git"),
        ("git -c safe.directory=. log -n 3", "git"),
        ("git diff", "git"),
        ("git diff --staged --stat", "git"),
        ("git diff main..HEAD -- tokenwise/commands.py", "git"),
        ("git -C . -c safe.directory=. diff --cached", "git"),
        ("cargo test", "cargo_test"),
        ("cargo test --workspace --lib -p my_crate", "cargo_test"),
        ("cargo test --test integration_tests my_case", "cargo_test"),
        ("go test ./...", "go_test"),
        ("go test -v -count=1 -race -run TestAuth ./pkg/...", "go_test"),
        ("go test -short -timeout=30s ./cmd/app", "go_test"),
    ]

    for cmd, expected_cat in accepted:
        match = classify_command(cmd, project_root=project, cwd=project, env=env)
        assert match is not None, cmd
        assert match.category == expected_cat
        assert validate_decoded_command(
            expected_cat, match.argv, project_root=project, cwd=project
        )

    rejected = [
        "git log --format=%H",
        "git log -p",
        "git log -n 0",
        "git log -n abc",
        "git log -n ²",
        "git log --max-count=１２",
        "git diff --output=dump.patch",
        "git diff --ext-diff",
        "git commit -m hi",
        "cargo build",
        "cargo test -- --nocapture",
        "cargo test --release --unknown",
        "go build ./...",
        "go test -exec evil ./...",
        "go test -count=0 ./...",
        "go test -count=² ./...",
    ]

    for cmd in rejected:
        assert classify_command(cmd, project_root=project, cwd=project, env=env) is None, cmd

    for category, name, args in [
        ("git", "git.exe", ["diff", "--output=out.txt"]),
        ("git", "git.exe", ["log", "-n", "²"]),
        ("cargo_test", "cargo.exe", ["test", "--", "--nocapture"]),
        ("go_test", "go.exe", ["test", "-exec", "evil"]),
        ("go_test", "go.exe", ["test", "-count=²"]),
    ]:
        assert not validate_decoded_command(
            category, [str((bin_dir / name).resolve()), *args], project_root=project
        )
