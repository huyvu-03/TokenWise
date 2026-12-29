"""Reproducible Cargo/Go output comparisons with deterministic child fixtures.

These exercise the real wrapper and filters, without requiring toolchains.
They measure fixture output reduction only, not native-tool or model timings.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from tokenwise.cli import install_project
from benchmarks.fixtures import copy_benchmark_tokenizer
from tokenwise.hook import encode_payload
from tokenwise.runner import run_wrapped_command
from tokenwise.storage import get_data_dir, list_runs, read_run_streams


def compare_test_tool_outputs(base: Path) -> dict:
    cargo_summary = "test result: ok. 60 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out\n"
    cargo_skip = "test module::slow ... ignored\n"
    go_summary = "PASS\nok  example.com/fixture 0.025s\n"
    go_diagnostic = "=== RUN   TestDiagnostic\n    fixture_test.go:12: warning: stale cache\n--- PASS: TestDiagnostic (0.00s)\n"
    go_skip = "=== RUN   TestSkipped\n--- SKIP: TestSkipped (0.00s)\n"
    cases = [
        ("cargo_success", "cargo_test", "running 61 tests\n" + "".join(f"test module::test_{i:02d} ... ok\n" for i in range(60)) + cargo_skip + cargo_summary, 0, [cargo_skip, cargo_summary]),
        ("cargo_compact", "cargo_test", cargo_summary, 0, [cargo_summary]),
        ("cargo_failure", "cargo_test", "test module::broken ... FAILED\ntest result: FAILED. 0 passed; 1 failed; 0 ignored\n", 1, ["test module::broken ... FAILED"]),
        ("go_success", "go_test", "".join(f"=== RUN   TestCase{i:02d}\n--- PASS: TestCase{i:02d} (0.00s)\n" for i in range(60)) + go_diagnostic + go_skip + go_summary, 0, [go_diagnostic, go_skip, go_summary]),
        ("go_compact", "go_test", "ok  example.com/fixture 0.025s\n", 0, ["ok  example.com/fixture"]),
        ("go_failure", "go_test", "=== RUN   TestBroken\n--- FAIL: TestBroken (0.00s)\nFAIL\n", 1, ["--- FAIL: TestBroken"]),
    ]
    results = []
    stderr = b"warning: fixture diagnostic\n"
    for name, category, text, exit_code, required in cases:
        root = base / name
        root.mkdir()
        install_project(root)
        copy_benchmark_tokenizer(root)
        tool = category.split("_")[0]
        exe = root / (tool + ".exe")
        exe.touch()
        script = root / "fixture_child.py"
        script.write_text(
            f"import sys\nsys.stdout.buffer.write({text.encode()!r})\n"
            f"sys.stderr.buffer.write({stderr!r})\nsys.exit({exit_code})\n", encoding="utf-8",
        )
        argv = [str(exe.resolve()), "test"] + (["-v", "./..."] if tool == "go" else [])
        payload = encode_payload({"v": 1, "category": category, "argv": argv, "original_command": " ".join([tool, *argv[1:]])})
        native = subprocess.run([sys.executable, str(script)], cwd=root, capture_output=True)
        real_popen = subprocess.Popen

        def fixture_popen(args, **kwargs):
            if args != argv or kwargs["shell"] is not False:
                raise RuntimeError("Unexpected fixture command")
            return real_popen([sys.executable, str(script)], **kwargs)

        out, err = io.StringIO(), io.StringIO()
        with patch("tokenwise.runner.subprocess.Popen", fixture_popen):
            rc = run_wrapped_command(project_root=root, cwd=root, encoded_payload=payload, stdout_stream=out, stderr_stream=err)
        record = list_runs(get_data_dir(root))[0]
        raw, raw_err = read_run_streams(get_data_dir(root), record.run_id)
        emitted, emitted_err = read_run_streams(get_data_dir(root), record.run_id, optimized=True)
        row = {"task": name, "mode": "deterministic-child-fixture", "status": record.status,
               "raw_tokens": record.input_tokens, "emitted_tokens": record.output_tokens,
               "raw_bytes": record.input_bytes, "emitted_bytes": record.output_bytes, "estimator": record.estimator,
               "exit_codes": {"native_fixture": native.returncode, "wrapper": rc},
               "critical_retention": {line.strip(): line.encode() in raw and line.encode() in emitted for line in required},
               "stderr_identical": raw_err == emitted_err == native.stderr,
               "raw_recovery_identical": raw == native.stdout,
               "raw_passthrough": raw == emitted}
        results.append(row)
        print(f"Fixture {name}: {record.input_tokens} -> {record.output_tokens}, {record.status}", flush=True)
    return {"native_tool_available": {tool: shutil.which(tool + ".exe") is not None for tool in ("cargo", "go")}, "results": results}
