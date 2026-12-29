"""Controlled command wrapper executed by Codex after PreToolUse rewriting.

Decodes and revalidates the allowlisted command payload, executes the target
executable once with ``shell=False``, captures stdout and stderr separately,
persists raw artifacts and SQLite telemetry, applies deterministic command-aware
filters with safe raw fallback, and preserves exact child exit codes.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tokenwise.commands import validate_decoded_command
from tokenwise.filters import apply_filter
from tokenwise.metrics import FALLBACK_ESTIMATOR_NAME, RunMetrics, compute_run_metrics, tokenizer_cache_dir
from tokenwise.storage import (
    OUTPUTS_DIR_NAME,
    STDERR_RAW_NAME,
    STDOUT_OPT_NAME,
    STDOUT_RAW_NAME,
    RunRecord,
    generate_run_id,
    get_data_dir,
    get_run_output_dir,
    publish_optimized_stdout,
    publish_raw_outputs,
    read_config,
    record_run,
    utc_now_iso,
)

PAYLOAD_VERSION = 1
MAX_FILTER_BYTES = 10 * 1024 * 1024  # 10 MiB ceiling for in-memory filtering/tokenization


@dataclass(frozen=True)
class DecodedPayload:
    category: str
    argv: tuple[str, ...]
    original_command: str
    session_id: str | None = None
    tool_use_id: str | None = None


def decode_payload(encoded: str) -> DecodedPayload:
    """Decode and structurally validate a base64url JSON runner payload."""
    if not isinstance(encoded, str) or not encoded.strip():
        raise ValueError("Empty runner payload")

    try:
        raw = base64.urlsafe_b64decode(encoded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ValueError("Malformed runner payload") from exc

    if not isinstance(data, dict):
        raise ValueError("Runner payload must be a JSON object")
    if data.get("v") != PAYLOAD_VERSION:
        raise ValueError(f"Unsupported payload version: {data.get('v')!r}")

    category = data.get("category")
    argv = data.get("argv")
    original_command = data.get("original_command")

    if not isinstance(category, str) or not category:
        raise ValueError("Invalid command category")
    if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x for x in argv):
        raise ValueError("Invalid argv list")
    if not isinstance(original_command, str) or not original_command:
        raise ValueError("Invalid original_command")

    session_id = data.get("session_id")
    tool_use_id = data.get("tool_use_id")

    return DecodedPayload(
        category=category,
        argv=tuple(argv),
        original_command=original_command,
        session_id=session_id if isinstance(session_id, str) else None,
        tool_use_id=tool_use_id if isinstance(tool_use_id, str) else None,
    )


def _terminate_child(proc: subprocess.Popen[bytes]) -> None:
    """Ensure a child process does not outlive an interrupted wrapper."""
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3.0)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=3.0)
        except Exception:
            pass


def _write_bytes(stream: Any, data: bytes) -> None:
    if not data:
        return
    buf = getattr(stream, "buffer", None)
    if buf is not None:
        buf.write(data)
        buf.flush()
    else:
        stream.write(data.decode("utf-8", errors="replace"))
        stream.flush()


def _copy_file_to_stream(src_file: Any, dest_stream: Any, chunk_size: int = 65536) -> None:
    src_file.seek(0)
    while True:
        chunk = src_file.read(chunk_size)
        if not chunk:
            break
        _write_bytes(dest_stream, chunk)


def _file_size(fh: Any) -> int:
    fh.seek(0, 2)
    size = int(fh.tell())
    fh.seek(0)
    return size


def _run_inherited_once(argv: tuple[str, ...], cwd: Path) -> int:
    """Execute the validated command once with inherited stdio (fallback when
    storage/spool setup fails before spawning the child)."""
    proc = subprocess.Popen(
        list(argv),
        shell=False,
        stdin=subprocess.DEVNULL,
        cwd=str(cwd),
    )
    try:
        return proc.wait()
    except KeyboardInterrupt:
        _terminate_child(proc)
        return 130


def _build_recovery_hint(data_dir: Path, run_id: str, cwd: Path) -> str:
    # The target project may use a Python interpreter that has no TokenWise
    # installation. Give the model a direct, recoverable file location.
    folder = get_run_output_dir(data_dir, run_id)
    location = folder.relative_to(cwd).as_posix() if folder.is_relative_to(cwd) else str(folder)
    return f"TokenWise: raw output in {location}/ (stdout.raw, stderr.raw)"


def _build_run_record(
    *,
    run_id: str,
    timestamp: str,
    payload: DecodedPayload,
    status: str,
    exit_code: int,
    metrics: RunMetrics,
    fallback_reason: str | None,
) -> RunRecord:
    rel_dir = f"{OUTPUTS_DIR_NAME}/{run_id}"
    return RunRecord(
        run_id=run_id,
        timestamp=timestamp,
        session_id=payload.session_id,
        tool_use_id=payload.tool_use_id,
        command=payload.original_command,
        category=payload.category,
        status=status,
        exit_code=exit_code,
        stdout_raw_path=f"{rel_dir}/{STDOUT_RAW_NAME}",
        stderr_raw_path=f"{rel_dir}/{STDERR_RAW_NAME}",
        stdout_optimized_path=f"{rel_dir}/{STDOUT_OPT_NAME}",
        input_bytes=metrics.input_bytes,
        output_bytes=metrics.output_bytes,
        input_tokens=metrics.input_tokens,
        output_tokens=metrics.output_tokens,
        saved_tokens=metrics.saved_tokens,
        estimator=metrics.estimator,
        command_duration_ms=metrics.command_duration_ms,
        optimization_duration_ms=metrics.optimization_duration_ms,
        fallback_reason=fallback_reason,
    )


def _rough_raw_metrics(
    *,
    stdout_size: int,
    stderr_size: int,
    command_duration_ms: float,
    optimization_duration_ms: float,
) -> RunMetrics:
    total_bytes = stdout_size + stderr_size
    est_tokens = math.ceil(stdout_size / 4) + math.ceil(stderr_size / 4)
    return RunMetrics(
        input_bytes=total_bytes,
        output_bytes=total_bytes,
        input_tokens=est_tokens,
        output_tokens=est_tokens,
        saved_tokens=0,
        savings_pct=0.0,
        estimator=FALLBACK_ESTIMATOR_NAME,
        command_duration_ms=command_duration_ms,
        optimization_duration_ms=optimization_duration_ms,
    )


def run_wrapped_command(
    *,
    project_root: Path,
    encoded_payload: str,
    cwd: Path | None = None,
    stdout_stream: Any | None = None,
    stderr_stream: Any | None = None,
) -> int:
    """Validate, execute once, filter/persist safely, and preserve exit status."""
    out_stream = stdout_stream if stdout_stream is not None else sys.stdout
    err_stream = stderr_stream if stderr_stream is not None else sys.stderr

    try:
        payload = decode_payload(encoded_payload)
    except ValueError as exc:
        err_stream.write(f"TokenWise wrapper rejected payload: {exc}\n")
        return 2

    resolved_project = project_root.resolve()
    data_dir = get_data_dir(resolved_project)
    effective_cwd = (cwd or Path.cwd()).resolve()
    config = read_config(data_dir)

    if not validate_decoded_command(
        payload.category,
        payload.argv,
        project_root=resolved_project,
        cwd=effective_cwd,
        log_scripts=config.get("log_scripts", ()),
    ):
        err_stream.write("TokenWise wrapper rejected command outside allowlist.\n")
        return 2

    # Prepare spool files before spawning so large streams do not exhaust RAM or
    # deadlock pipe buffers. If storage initialization fails before spawning
    # (e.g., read-only sandbox), execute once with inherited raw stdio.
    stdout_tmp = None
    stderr_tmp = None
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        stdout_tmp = tempfile.TemporaryFile(mode="w+b", dir=data_dir)
        stderr_tmp = tempfile.TemporaryFile(mode="w+b", dir=data_dir)
    except OSError:
        if stdout_tmp is not None:
            stdout_tmp.close()
        if stderr_tmp is not None:
            stderr_tmp.close()
        return _run_inherited_once(payload.argv, effective_cwd)

    start_ns = time.perf_counter_ns()
    exit_code = 1
    try:
        proc = subprocess.Popen(
            list(payload.argv),
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=stdout_tmp,
            stderr=stderr_tmp,
            cwd=str(effective_cwd),
        )
        try:
            exit_code = proc.wait()
        except KeyboardInterrupt:
            _terminate_child(proc)
            return 130

        command_duration_ms = (time.perf_counter_ns() - start_ns) / 1_000_000.0
        opt_start_ns = time.perf_counter_ns()
        run_id = generate_run_id()
        timestamp = utc_now_iso()

        stdout_size = _file_size(stdout_tmp)
        stderr_size = _file_size(stderr_tmp)

        # Prerequisite: publish complete raw stdout & stderr files before any
        # optimization or telemetry can be emitted.
        try:
            publish_raw_outputs(
                data_dir,
                run_id,
                stdout_file=stdout_tmp,
                stderr_file=stderr_tmp,
            )
        except Exception:
            _copy_file_to_stream(stdout_tmp, out_stream)
            _copy_file_to_stream(stderr_tmp, err_stream)
            return exit_code

        status = "passthrough"
        fallback_reason: str | None = None
        emitted_stdout_bytes: bytes | None = None
        final_metrics: RunMetrics | None = None
        raw_stdout_bytes: bytes | None = None
        raw_stderr_bytes: bytes | None = None

        bounded_for_memory = stdout_size <= MAX_FILTER_BYTES and stderr_size <= MAX_FILTER_BYTES

        if exit_code != 0:
            status = "fallback_nonzero"
            fallback_reason = f"nonzero_exit:{exit_code}"
        elif stdout_size == 0:
            status = "passthrough"
            fallback_reason = "empty_stdout"
        elif not bounded_for_memory:
            status = "fallback_too_large"
            fallback_reason = "exceeds_max_filter_bytes"
        else:
            stdout_tmp.seek(0)
            raw_stdout_bytes = stdout_tmp.read()
            stderr_tmp.seek(0)
            raw_stderr_bytes = stderr_tmp.read()

            try:
                stdout_text = raw_stdout_bytes.decode("utf-8")
            except UnicodeDecodeError:
                status = "fallback_decode"
                fallback_reason = "non_utf8_stdout"
                stdout_text = None

            if stdout_text is not None:
                try:
                    filter_res = apply_filter(payload.category, stdout_text, payload.argv)
                except Exception as exc:
                    status = "fallback_error"
                    fallback_reason = f"filter_error:{type(exc).__name__}"
                    filter_res = None

                if filter_res is not None:
                    if not filter_res.applied or filter_res.text is None:
                        reason = filter_res.reason or "not_applied"
                        if reason.startswith(("unrecognized", "pytest_", "cargo_test_", "go_test_")):
                            status = "fallback_uncertain"
                        else:
                            status = "passthrough"
                        fallback_reason = reason
                    else:
                        hint = _build_recovery_hint(data_dir, run_id, effective_cwd)
                        separator = "" if filter_res.text.endswith("\n") else "\n"
                        candidate_text = f"{filter_res.text}{separator}{hint}\n"
                        candidate_bytes = candidate_text.encode("utf-8")
                        opt_ms = (time.perf_counter_ns() - opt_start_ns) / 1_000_000.0
                        try:
                            candidate_metrics = compute_run_metrics(
                                cache_dir=tokenizer_cache_dir(data_dir),
                                raw_stdout=raw_stdout_bytes,
                                raw_stderr=raw_stderr_bytes,
                                emitted_stdout=candidate_bytes,
                                command_duration_ms=command_duration_ms,
                                optimization_duration_ms=opt_ms,
                            )
                        except Exception as exc:
                            status = "fallback_error"
                            fallback_reason = f"metrics_error:{type(exc).__name__}"
                            candidate_metrics = None

                        if candidate_metrics is not None:
                            if (
                                candidate_metrics.output_tokens < candidate_metrics.input_tokens
                                and candidate_metrics.output_bytes < candidate_metrics.input_bytes
                            ):
                                status = "optimized"
                                fallback_reason = None
                                emitted_stdout_bytes = candidate_bytes
                                final_metrics = candidate_metrics
                            else:
                                status = "fallback_not_smaller"
                                fallback_reason = "not_smaller_with_hint"

        # If optimized, publish stdout.optimized and record SQLite telemetry
        # BEFORE emitting the compact stdout. Any failure reverts cleanly to raw.
        if status == "optimized" and emitted_stdout_bytes is not None and final_metrics is not None:
            try:
                publish_optimized_stdout(data_dir, run_id, data=emitted_stdout_bytes)
                final_metrics = replace(
                    final_metrics,
                    optimization_duration_ms=(time.perf_counter_ns() - opt_start_ns) / 1_000_000.0,
                )
                rec = _build_run_record(
                    run_id=run_id,
                    timestamp=timestamp,
                    payload=payload,
                    status="optimized",
                    exit_code=exit_code,
                    metrics=final_metrics,
                    fallback_reason=None,
                )
                record_run(data_dir, rec)
            except Exception:
                # Retain already-published raw files, replay exact raw streams.
                # Keep stdout.optimized consistent with the actual emitted result.
                try:
                    publish_optimized_stdout(data_dir, run_id, src_file=stdout_tmp)
                except Exception:
                    pass
                _copy_file_to_stream(stdout_tmp, out_stream)
                _copy_file_to_stream(stderr_tmp, err_stream)
                return exit_code

            _write_bytes(out_stream, emitted_stdout_bytes)
            _copy_file_to_stream(stderr_tmp, err_stream)
            return exit_code

        # Non-optimized path: best-effort publish stdout.optimized (= raw) and
        # record telemetry without ever failing or altering raw streams/exit code.
        opt_ms = (time.perf_counter_ns() - opt_start_ns) / 1_000_000.0
        try:
            publish_optimized_stdout(data_dir, run_id, src_file=stdout_tmp)
        except Exception:
            pass

        try:
            if bounded_for_memory:
                if raw_stdout_bytes is None:
                    stdout_tmp.seek(0)
                    raw_stdout_bytes = stdout_tmp.read()
                if raw_stderr_bytes is None:
                    stderr_tmp.seek(0)
                    raw_stderr_bytes = stderr_tmp.read()
                try:
                    raw_metrics = compute_run_metrics(
                        cache_dir=tokenizer_cache_dir(data_dir),
                        raw_stdout=raw_stdout_bytes,
                        raw_stderr=raw_stderr_bytes,
                        emitted_stdout=raw_stdout_bytes,
                        command_duration_ms=command_duration_ms,
                        optimization_duration_ms=opt_ms,
                    )
                except Exception:
                    raw_metrics = _rough_raw_metrics(
                        stdout_size=stdout_size,
                        stderr_size=stderr_size,
                        command_duration_ms=command_duration_ms,
                        optimization_duration_ms=opt_ms,
                    )
            else:
                raw_metrics = _rough_raw_metrics(
                    stdout_size=stdout_size,
                    stderr_size=stderr_size,
                    command_duration_ms=command_duration_ms,
                    optimization_duration_ms=opt_ms,
                )

            rec = _build_run_record(
                run_id=run_id,
                timestamp=timestamp,
                payload=payload,
                status=status,
                exit_code=exit_code,
                metrics=replace(raw_metrics, optimization_duration_ms=(time.perf_counter_ns() - opt_start_ns) / 1_000_000.0),
                fallback_reason=fallback_reason,
            )
            record_run(data_dir, rec)
        except Exception:
            pass

        _copy_file_to_stream(stdout_tmp, out_stream)
        _copy_file_to_stream(stderr_tmp, err_stream)
        return exit_code
    finally:
        try:
            stdout_tmp.close()
        except Exception:
            pass
        try:
            stderr_tmp.close()
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tokenwise-runner")
    parser.add_argument("--project", required=True)
    parser.add_argument("--payload", required=True)
    args = parser.parse_args(argv)
    return run_wrapped_command(
        project_root=Path(args.project),
        encoded_payload=args.payload,
    )


if __name__ == "__main__":
    raise SystemExit(main())
