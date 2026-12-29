"""End-to-end M2 runner, CLI recovery, and injected-failure fallback tests."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tokenwise import runner
from tokenwise.cli import install_project, main as cli_main
from tokenwise.hook import encode_payload, evaluate_hook_request
from tokenwise.storage import get_data_dir, list_runs, read_run_streams, write_enabled_state


class _BytesStream:
    """In-memory stream exposing `.buffer` like `sys.stdout`/`sys.stderr`."""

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


def _make_payload(category: str, argv: list[str], original_command: str) -> str:
    return encode_payload(
        {
            "v": 1,
            "category": category,
            "argv": argv,
            "original_command": original_command,
        }
    )


def _run_hooked(project: Path, command: str, *, env=None):
    event = json.dumps({
        "hook_event_name": "PreToolUse", "tool_name": "Bash",
        "cwd": str(project), "tool_input": {"command": command},
    })
    response = evaluate_hook_request(event, project_root=project, env=env)
    assert response is not None, command
    rewritten = response["hookSpecificOutput"]["updatedInput"]["command"]
    payload = re.search(r"--payload '([^']+)'", rewritten)
    assert payload is not None
    out, err = _BytesStream(), _BytesStream()
    rc = runner.run_wrapped_command(
        project_root=project, encoded_payload=payload.group(1), cwd=project,
        stdout_stream=out, stderr_stream=err,
    )
    record = list_runs(get_data_dir(project))[0]
    assert read_run_streams(get_data_dir(project), record.run_id, optimized=True) == (
        out.getvalue(), err.getvalue(),
    )
    assert record.exit_code == rc
    return rc, out.getvalue(), err.getvalue(), record


def test_expanded_git_hook_runner_and_raw_recovery(tmp_path: Path) -> None:
    git = shutil.which("git.exe")
    if git is None:
        pytest.skip("Git unavailable")
    project = tmp_path / "expanded git"
    project.mkdir()

    def native(*args):
        return subprocess.run([git, *args], cwd=project, capture_output=True, check=False)

    assert native("init").returncode == 0
    assert native("config", "user.name", "Test User").returncode == 0
    assert native("config", "user.email", "test@example.com").returncode == 0
    paths = [project / f"long_module_name_for_patch_recovery_{i:02d}.py" for i in range(12)]
    paths.append(project / "package-lock.json")
    for path in paths:
        path.write_bytes(b"old value\n" * 30)
    assert native("add", "--", *[p.name for p in paths]).returncode == 0
    assert native("commit", "-m", "Initial files").returncode == 0
    for path in paths:
        path.write_bytes(("new value\u2028with trailing whitespace  \n" * 30).encode("utf-8"))
    install_project(project)
    write_enabled_state(get_data_dir(project), True)
    env = {**os.environ, "PATH": str(Path(git).parent), "PATHEXT": ".EXE"}

    for args, expected_status in [
        (["log", "-1", "--stat"], "optimized"),
        (["diff"], "optimized"),
        (["diff", "--name-only"], "passthrough"),
        (["log", "missing-ref-tokenwise"], "fallback_nonzero"),
    ]:
        raw = native(*args)
        rc, out, err, record = _run_hooked(project, "git " + " ".join(args), env=env)
        assert rc == raw.returncode
        assert err == raw.stderr
        assert read_run_streams(get_data_dir(project), record.run_id) == (raw.stdout, raw.stderr)
        assert record.status == expected_status
        if expected_status == "optimized":
            assert record.saved_tokens > 0
            assert b"TokenWise: raw output" in out
        else:
            assert out == raw.stdout
        if args == ["diff"]:
            assert out.count("+new value\u2028with trailing whitespace  \n".encode()) == 30 * len(paths)
            assert b"package-lock.json" in out


@pytest.mark.parametrize("category,command", [("cargo_test", "cargo test"), ("go_test", "go test -v ./...")])
@pytest.mark.parametrize("exit_code", [0, 7])
def test_expanded_test_tool_hook_runner_with_fixture_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, category: str, command: str, exit_code: int,
) -> None:
    # Exercise the real hook, validation, capture, filters and persistence with
    # a deterministic child at the process boundary, even without Rust or Go.
    project = tmp_path / "test tool fixture {literal}"
    project.mkdir()
    exe = project / (command.split()[0] + ".exe")
    exe.touch()
    install_project(project)
    write_enabled_state(get_data_dir(project), True)
    if category == "cargo_test":
        raw = ("running 40 tests\n" + "".join(f"test module::test_{i} ... ok\n" for i in range(40))
               + "test result: ok. 40 passed; 0 failed; 0 ignored\n").encode()
    else:
        raw = ("".join(f"=== RUN   Test{i}\n--- PASS: Test{i} (0.00s)\n" for i in range(40))
               + "PASS\nok  example.com/tests 0.01s\n").encode()
    diagnostic = b"warning: fixture diagnostic\n"
    script = project / "fixture_child.py"
    script.write_text(
        "import sys\nfrom pathlib import Path\n"
        "with Path('executions.txt').open('a') as f: f.write('1\\n')\n"
        f"sys.stdout.buffer.write({raw!r})\nsys.stderr.buffer.write({diagnostic!r})\n"
        f"sys.exit({exit_code})\n", encoding="utf-8",
    )
    real_popen = subprocess.Popen

    def fixture_popen(argv, **kwargs):
        assert argv == [str(exe.resolve()), *command.split()[1:]]
        assert kwargs["shell"] is False
        return real_popen([sys.executable, str(script)], **kwargs)

    monkeypatch.setattr(runner.subprocess, "Popen", fixture_popen)
    rc, out, err, record = _run_hooked(
        project, command, env={"PATH": str(project), "PATHEXT": ".EXE"},
    )
    assert rc == exit_code
    assert err == diagnostic
    assert (project / "executions.txt").read_text() == "1\n"
    assert read_run_streams(get_data_dir(project), record.run_id) == (raw, diagnostic)
    if exit_code == 0:
        assert record.status == "optimized"
        assert record.saved_tokens > 0
        assert b"TokenWise: raw output" in out
    else:
        assert record.status == "fallback_nonzero"
        assert out == raw


@pytest.mark.parametrize("tool", ["cargo", "go"])
def test_expanded_real_test_tool_when_installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    exe = shutil.which(tool + ".exe")
    if not exe:
        pytest.skip(f"{tool} unavailable")
    project = tmp_path / tool
    project.mkdir()
    if tool == "cargo":
        monkeypatch.setenv("CARGO_NET_OFFLINE", "true")
        monkeypatch.setenv("CARGO_HOME", str(project / "cargo-home"))
        monkeypatch.setenv("CARGO_TARGET_DIR", str(project / "target"))
        (project / "Cargo.toml").write_text('[package]\nname = "tw_fixture"\nversion = "0.1.0"\nedition = "2021"\n')
        (project / "src").mkdir()
        source = project / "src" / "lib.rs"
        source.write_text("\n".join(f"#[test] fn test_{i}() {{ assert_eq!(1, 1); }}" for i in range(40)))
        failing_test = "\n#[test] fn failing() { assert_eq!(1, 2, \"fixture failure\"); }\n"
        command = "cargo test"
    else:
        monkeypatch.setenv("GOTOOLCHAIN", "local")
        monkeypatch.setenv("GOWORK", "off")
        monkeypatch.setenv("GOPROXY", "off")
        monkeypatch.setenv("GOSUMDB", "off")
        monkeypatch.setenv("GOCACHE", str(project / "cache"))
        monkeypatch.setenv("GOPATH", str(project / "gopath"))
        (project / "go.mod").write_text("module example.com/twfixture\n\ngo 1.18\n")
        source = project / "fixture_test.go"
        source.write_text('package fixture\nimport "testing"\n' + "\n".join(
            f"func TestCase{i}(t *testing.T) {{}}" for i in range(40)
        ))
        failing_test = '\nfunc TestFailing(t *testing.T) { t.Fatal("fixture failure") }\n'
        command = "go test -v -count=1 ./..."
    install_project(project)
    write_enabled_state(get_data_dir(project), True)
    env = {**os.environ, "PATH": str(Path(exe).parent), "PATHEXT": ".EXE"}
    rc, out, err, record = _run_hooked(project, command, env=env)
    assert rc == 0, (out, err)
    assert record.status == "optimized"
    assert record.saved_tokens > 0
    with source.open("a") as f:
        f.write(failing_test)
    rc, out, err, record = _run_hooked(project, command, env=env)
    assert rc != 0
    assert record.status == "fallback_nonzero"
    assert b"fixture failure" in out + err
    assert read_run_streams(get_data_dir(project), record.run_id) == (out, err)


def test_runner_optimizes_logs_and_cli_show_recovers_raw_and_optimized(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "logs proj"
    scripts = project / "scripts"
    scripts.mkdir(parents=True)
    script = scripts / "demo_logs.py"
    script.write_text(
        "import sys\n"
        "for _ in range(40):\n"
        "    print('INFO worker heartbeat ok')\n"
        "print('WARNING cache near capacity')\n"
        "sys.stderr.write('STDERR diagnostic line\\n')\n",
        encoding="utf-8",
    )
    install_project(project, log_scripts=["scripts/demo_logs.py"])

    py_exe = str(Path(sys.executable).resolve())
    payload = _make_payload("logs", [py_exe, "scripts/demo_logs.py"], "python scripts/demo_logs.py")

    out = _BytesStream()
    err = _BytesStream()
    rc = runner.run_wrapped_command(
        project_root=project,
        encoded_payload=payload,
        cwd=project,
        stdout_stream=out,
        stderr_stream=err,
    )
    assert rc == 0
    emitted_text = out.getvalue().decode("utf-8")
    assert "(repeated 40 times)" in emitted_text
    assert "WARNING cache near capacity" in emitted_text
    assert "TokenWise: raw output in .tokenwise/outputs/" in emitted_text
    assert err.getvalue().replace(b"\r\n", b"\n") == b"STDERR diagnostic line\n"

    match = re.search(r"\.tokenwise/outputs/([^/]+)/", emitted_text)
    assert match is not None
    run_id = match.group(1)

    runs = list_runs(get_data_dir(project))
    assert len(runs) == 1
    assert runs[0].run_id == run_id
    assert runs[0].status == "optimized"
    assert runs[0].saved_tokens > 0
    assert runs[0].output_bytes < runs[0].input_bytes

    # Verify CLI `show <id>` returns exact raw stdout + stderr
    capsys.readouterr()
    assert cli_main(["show", run_id, "--project", str(project)]) == 0
    captured_raw = capsys.readouterr()
    assert captured_raw.out.count("INFO worker heartbeat ok") == 40
    assert "WARNING cache near capacity" in captured_raw.out
    assert captured_raw.err.replace("\r\n", "\n") == "STDERR diagnostic line\n"

    # Verify CLI `show <id> --optimized` returns exact emitted output + stderr
    assert cli_main(["show", run_id, "--optimized", "--project", str(project)]) == 0
    captured_opt = capsys.readouterr()
    assert captured_opt.out == emitted_text
    assert captured_opt.err.replace("\r\n", "\n") == "STDERR diagnostic line\n"

    # Verify CLI `status` reports telemetry
    assert cli_main(["status", "--project", str(project)]) == 0
    status_out = capsys.readouterr().out
    assert "Recorded runs: 1" in status_out
    assert "weighted" in status_out


def test_runner_optimizes_real_pytest_and_preserves_nonzero_failure_raw(tmp_path: Path) -> None:
    project = tmp_path / "pytest_proj"
    tests_dir = project / "tests"
    tests_dir.mkdir(parents=True)
    # Create 25 passing tests so verbose pytest output is meaningfully reduced
    test_lines = ["import pytest\n"]
    for i in range(25):
        test_lines.append(f"def test_ok_{i}():\n    assert {i} + 1 == {i + 1}\n")
    (tests_dir / "test_pass.py").write_text("\n".join(test_lines), encoding="utf-8")
    (tests_dir / "test_fail.py").write_text(
        "def test_boom():\n    assert 1 == 2, 'exact failure detail'\n",
        encoding="utf-8",
    )
    install_project(project)

    py_exe = str(Path(sys.executable).resolve())

    # 1. Passing verbose pytest -> optimized
    payload_ok = _make_payload(
        "pytest",
        [py_exe, "-m", "pytest", "-v", "tests/test_pass.py"],
        "python -m pytest -v tests/test_pass.py",
    )
    out_ok = _BytesStream()
    err_ok = _BytesStream()
    rc_ok = runner.run_wrapped_command(
        project_root=project,
        encoded_payload=payload_ok,
        cwd=project,
        stdout_stream=out_ok,
        stderr_stream=err_ok,
    )
    assert rc_ok == 0
    emitted_ok = out_ok.getvalue().decode("utf-8")
    assert "25 passed" in emitted_ok
    assert "test_ok_0 PASSED" not in emitted_ok
    assert "TokenWise: raw output" in emitted_ok

    # 2. Failing pytest -> nonzero exit 1 -> full raw output preserved
    payload_fail = _make_payload(
        "pytest",
        [py_exe, "-m", "pytest", "-v", "tests/test_fail.py"],
        "python -m pytest -v tests/test_fail.py",
    )
    out_fail = _BytesStream()
    err_fail = _BytesStream()
    rc_fail = runner.run_wrapped_command(
        project_root=project,
        encoded_payload=payload_fail,
        cwd=project,
        stdout_stream=out_fail,
        stderr_stream=err_fail,
    )
    assert rc_fail == 1
    emitted_fail = out_fail.getvalue().decode("utf-8")
    assert "exact failure detail" in emitted_fail
    assert "TokenWise: raw output" not in emitted_fail

    runs = list_runs(get_data_dir(project))
    assert len(runs) == 2
    assert runs[0].status == "fallback_nonzero"
    assert runs[0].exit_code == 1
    assert runs[1].status == "optimized"
    assert runs[1].exit_code == 0


def test_runner_optimizes_real_git_status_and_leaves_short_raw(tmp_path: Path) -> None:
    git_exe = shutil.which("git")
    if not git_exe:
        pytest.skip("git not installed")
    git_exe = str(Path(git_exe).resolve())

    project = tmp_path / "git_proj"
    project.mkdir()
    subprocess.run([git_exe, "init"], cwd=str(project), check=True, capture_output=True)
    subprocess.run(
        [git_exe, "config", "user.email", "test@example.com"],
        cwd=str(project),
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [git_exe, "config", "user.name", "Test User"],
        cwd=str(project),
        check=True,
        capture_output=True,
    )
    (project / "a.txt").write_text("one\n", encoding="utf-8")
    (project / "b.txt").write_text("two\n", encoding="utf-8")
    subprocess.run([git_exe, "add", "a.txt", "b.txt"], cwd=str(project), check=True, capture_output=True)
    subprocess.run([git_exe, "commit", "-m", "init"], cwd=str(project), check=True, capture_output=True)

    # Create staged, unstaged, and untracked changes so `git status` emits advice blocks
    (project / "a.txt").write_text("one modified\n", encoding="utf-8")
    subprocess.run([git_exe, "add", "a.txt"], cwd=str(project), check=True, capture_output=True)
    (project / "b.txt").write_text("two unstaged\n", encoding="utf-8")
    (project / "untracked file.txt").write_text("new\n", encoding="utf-8")
    install_project(project)

    # Full `git status` -> optimized (strips advice lines, keeps all filenames & sections)
    out_full = _BytesStream()
    err_full = _BytesStream()
    rc_full = runner.run_wrapped_command(
        project_root=project,
        encoded_payload=_make_payload("git", [git_exe, "status"], "git status"),
        cwd=project,
        stdout_stream=out_full,
        stderr_stream=err_full,
    )
    assert rc_full == 0
    full_text = out_full.getvalue().decode("utf-8")
    assert "a.txt" in full_text
    assert "b.txt" in full_text
    assert "untracked file.txt" in full_text
    assert 'use "git restore' not in full_text
    assert "TokenWise: raw output" in full_text

    # `git status --short` -> already compact, passes through raw
    out_short = _BytesStream()
    err_short = _BytesStream()
    rc_short = runner.run_wrapped_command(
        project_root=project,
        encoded_payload=_make_payload("git", [git_exe, "status", "--short"], "git status --short"),
        cwd=project,
        stdout_stream=out_short,
        stderr_stream=err_short,
    )
    assert rc_short == 0
    short_text = out_short.getvalue().decode("utf-8")
    assert "TokenWise: raw output" not in short_text
    assert "a.txt" in short_text
    assert "b.txt" in short_text

    runs = list_runs(get_data_dir(project))
    assert runs[0].status == "passthrough"
    assert runs[1].status == "optimized"


def test_runner_empty_short_and_non_utf8_fallback_paths(tmp_path: Path) -> None:
    project = tmp_path / "edge_proj"
    project.mkdir()
    empty_script = project / "empty.py"
    empty_script.write_text("", encoding="utf-8")
    short_script = project / "short.py"
    short_script.write_text("print('INFO a')\nprint('INFO a')\n", encoding="utf-8")
    bin_script = project / "binary.py"
    bin_script.write_text("import sys; sys.stdout.buffer.write(b'\\xff\\xfe\\x00raw')\n", encoding="utf-8")

    install_project(project, log_scripts=["empty.py", "short.py", "binary.py"])
    py_exe = str(Path(sys.executable).resolve())

    # Empty output
    out_e, err_e = _BytesStream(), _BytesStream()
    assert runner.run_wrapped_command(
        project_root=project,
        encoded_payload=_make_payload("logs", [py_exe, "empty.py"], "python empty.py"),
        cwd=project,
        stdout_stream=out_e,
        stderr_stream=err_e,
    ) == 0
    assert out_e.getvalue() == b""

    # Short output where recovery hint would make it larger -> falls back to raw
    out_s, err_s = _BytesStream(), _BytesStream()
    assert runner.run_wrapped_command(
        project_root=project,
        encoded_payload=_make_payload("logs", [py_exe, "short.py"], "python short.py"),
        cwd=project,
        stdout_stream=out_s,
        stderr_stream=err_s,
    ) == 0
    assert out_s.getvalue().decode("utf-8").replace("\r\n", "\n") == "INFO a\nINFO a\n"

    # Non-UTF8 output -> byte-exact raw passthrough
    out_b, err_b = _BytesStream(), _BytesStream()
    assert runner.run_wrapped_command(
        project_root=project,
        encoded_payload=_make_payload("logs", [py_exe, "binary.py"], "python binary.py"),
        cwd=project,
        stdout_stream=out_b,
        stderr_stream=err_b,
    ) == 0
    assert out_b.getvalue() == b"\xff\xfe\x00raw"

    runs = list_runs(get_data_dir(project))
    statuses = {r.command: r.status for r in runs}
    assert statuses["python empty.py"] == "passthrough"
    assert statuses["python short.py"] == "fallback_not_smaller"
    assert statuses["python binary.py"] == "fallback_decode"


@pytest.mark.parametrize(
    "failure_target",
    [
        "apply_filter",
        "compute_run_metrics",
        "publish_raw_outputs",
        "publish_optimized_stdout",
        "record_run",
    ],
)
def test_injected_failures_preserve_raw_output_exit_code_and_single_execution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_target: str,
) -> None:
    project = tmp_path / f"fail_{failure_target}"
    project.mkdir()
    script = project / "noisy.py"
    marker = project / "exec_count.txt"
    script.write_text(
        "import pathlib, sys\n"
        "with pathlib.Path('exec_count.txt').open('a', encoding='utf-8') as fh:\n"
        "    fh.write('1\\n')\n"
        "for _ in range(30):\n"
        "    sys.stdout.write('INFO repeated line\\n')\n"
        "sys.stderr.write('STDERR preserved\\n')\n",
        encoding="utf-8",
    )
    install_project(project, log_scripts=["noisy.py"])

    def boom(*args, **kwargs):
        if failure_target == "record_run":
            raise sqlite3.OperationalError("database is locked")
        if failure_target.startswith("publish_"):
            raise OSError("simulated disk full")
        raise RuntimeError(f"injected {failure_target} failure")

    monkeypatch.setattr(runner, failure_target, boom)

    py_exe = str(Path(sys.executable).resolve())
    payload = _make_payload("logs", [py_exe, "noisy.py"], "python noisy.py")
    out = _BytesStream()
    err = _BytesStream()
    rc = runner.run_wrapped_command(
        project_root=project,
        encoded_payload=payload,
        cwd=project,
        stdout_stream=out,
        stderr_stream=err,
    )

    assert rc == 0
    # Child executed EXACTLY ONCE despite injected failure
    assert len(marker.read_text(encoding="utf-8").splitlines()) == 1
    # Exact raw stdout and stderr replayed (no broken compact output!)
    expected_raw = ("INFO repeated line\n" * 30).encode("utf-8")
    assert out.getvalue().replace(b"\r\n", b"\n") == expected_raw
    assert err.getvalue().replace(b"\r\n", b"\n") == b"STDERR preserved\n"

    # When DB or optimized publish failed AFTER raw publish, raw files remain intact
    if failure_target in ("publish_optimized_stdout", "record_run"):
        outputs_dir = get_data_dir(project) / "outputs"
        run_dirs = [p for p in outputs_dir.iterdir() if p.is_dir()]
        assert len(run_dirs) == 1
        saved_stdout, saved_stderr = read_run_streams(
            get_data_dir(project), run_dirs[0].name, optimized=False
        )
        assert saved_stdout.replace(b"\r\n", b"\n") == expected_raw
        assert saved_stderr.replace(b"\r\n", b"\n") == b"STDERR preserved\n"
        if failure_target == "record_run":
            emitted_stdout, _ = read_run_streams(get_data_dir(project), run_dirs[0].name, optimized=True)
            assert emitted_stdout.replace(b"\r\n", b"\n") == expected_raw
