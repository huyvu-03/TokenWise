"""Unit tests for token estimation, run ID validation, and concurrent SQLite storage."""

from __future__ import annotations

import builtins
import base64
import hashlib
import io
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tokenwise import metrics
from tokenwise.storage import (
    RunRecord,
    generate_run_id,
    get_run,
    get_summary_stats,
    list_runs,
    publish_optimized_stdout,
    publish_raw_outputs,
    read_run_streams,
    record_run,
    utc_now_iso,
    validate_run_id,
)


def test_metrics_tiktoken_handles_special_tokens_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    metrics.reset_estimator_cache()
    raw = b"INFO token <|endoftext|> test output\n" * 10
    opt = b"INFO token <|endoftext|> test output (repeated 10 times)\n"
    m = metrics.compute_run_metrics(
        raw_stdout=raw,
        raw_stderr=b"WARN stderr\n",
        emitted_stdout=opt,
        command_duration_ms=12.5,
        optimization_duration_ms=1.2,
    )
    assert m.estimator in (metrics.FALLBACK_ESTIMATOR_NAME, "tiktoken:o200k_base")
    assert m.input_tokens > m.output_tokens > 0
    assert m.saved_tokens == m.input_tokens - m.output_tokens
    assert m.input_bytes == len(raw) + len(b"WARN stderr\n")
    assert m.output_bytes == len(opt) + len(b"WARN stderr\n")

    # Force tiktoken import failure to test deterministic rough fallback
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "tiktoken":
            raise ImportError("no tiktoken")
        return real_import(name, *args, **kwargs)

    metrics.reset_estimator_cache()
    monkeypatch.setattr(builtins, "__import__", fake_import)
    try:
        tokens_est, est_name = metrics.estimate_tokens_from_bytes(b"abcdefgh")
        assert est_name == metrics.FALLBACK_ESTIMATOR_NAME
        assert tokens_est == 2
    finally:
        metrics.reset_estimator_cache()


def test_missing_tokenizer_cache_uses_offline_estimate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIKTOKEN_CACHE_DIR", str(tmp_path))
    metrics.reset_estimator_cache()
    try:
        assert metrics.estimate_tokens_from_bytes(b"12345678") == (2, metrics.FALLBACK_ESTIMATOR_NAME)
    finally:
        metrics.reset_estimator_cache()


def test_prepared_tokenizer_loads_offline_and_corruption_falls_back(tmp_path, monkeypatch) -> None:
    tiktoken = pytest.importorskip("tiktoken")
    vocabulary = b"".join(base64.b64encode(bytes([i])) + b" " + str(i).encode() + b"\n" for i in range(256))
    monkeypatch.setattr(metrics, "_ENCODING_SHA256", hashlib.sha256(vocabulary).hexdigest())
    cache = metrics.tokenizer_cache_dir(tmp_path)
    cache.mkdir()
    metrics._vocabulary_path(cache).write_bytes(vocabulary)

    def setup_encoder(name):
        assert name == metrics.TIKTOKEN_ENCODING
        assert os.environ["TIKTOKEN_CACHE_DIR"] == str(cache.resolve())
        return tiktoken.Encoding(name, pat_str=r"(?s:.)", mergeable_ranks={bytes([i]): i for i in range(256)}, special_tokens={})

    monkeypatch.setattr(tiktoken, "get_encoding", setup_encoder)
    previous = os.environ.get("TIKTOKEN_CACHE_DIR")
    metrics.prepare_tokenizer(cache)
    assert os.environ.get("TIKTOKEN_CACHE_DIR") == previous

    def forbidden(*args, **kwargs):
        pytest.fail("runtime attempted to use a network-capable tokenizer loader")

    monkeypatch.setattr(tiktoken, "get_encoding", forbidden)
    monkeypatch.setattr("urllib.request.urlopen", forbidden)
    try:
        assert metrics.estimate_tokens_from_bytes(b"abc", cache_dir=cache) == (3, "tiktoken:o200k_base")
        metadata = cache / metrics._METADATA_NAME
        metadata_bytes = metadata.read_bytes()
        metadata.write_text("invalid", encoding="utf-8")
        metrics.reset_estimator_cache()
        assert metrics.estimate_tokens_from_bytes(b"abcdefgh", cache_dir=cache) == (2, metrics.FALLBACK_ESTIMATOR_NAME)
        metadata.write_bytes(metadata_bytes)
        metrics._vocabulary_path(cache).write_bytes(b"corrupt")
        metrics.reset_estimator_cache()
        assert metrics.estimate_tokens_from_bytes(b"abcdefgh", cache_dir=cache) == (2, metrics.FALLBACK_ESTIMATOR_NAME)
        metrics._vocabulary_path(cache).unlink()
        metrics.reset_estimator_cache()
        assert metrics.estimate_tokens_from_bytes(b"abcdefgh", cache_dir=cache) == (2, metrics.FALLBACK_ESTIMATOR_NAME)
    finally:
        metrics.reset_estimator_cache()


def test_run_metrics_use_one_estimator_when_counts_disagree() -> None:
    counts = iter([(100, "tiktoken:o200k_base"), (2, metrics.FALLBACK_ESTIMATOR_NAME), (10, "tiktoken:o200k_base")])
    result = metrics.compute_run_metrics(raw_stdout=b"a" * 40, raw_stderr=b"b" * 8,
                                         emitted_stdout=b"c" * 4, command_duration_ms=0,
                                         optimization_duration_ms=0, estimator_fn=lambda _: next(counts))
    assert result.estimator == metrics.FALLBACK_ESTIMATOR_NAME
    assert (result.input_tokens, result.output_tokens, result.saved_tokens) == (12, 3, 9)


def test_recovery_reports_missing_stderr(tmp_path: Path) -> None:
    run_id = generate_run_id()
    raw_out, raw_err = publish_raw_outputs(tmp_path, run_id, stdout_file=io.BytesIO(b"out"), stderr_file=io.BytesIO(b"err"))
    raw_err.unlink()
    with pytest.raises(FileNotFoundError, match="stderr.raw"):
        read_run_streams(tmp_path, run_id)


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "short",
        "../escape",
        "..\\escape",
        "a/b/c12345",
        "a\\b\\c12345",
        "bad id with spaces",
        ".hidden1234",
    ],
)
def test_validate_run_id_rejects_traversal_and_malformed_ids(bad_id: str) -> None:
    with pytest.raises(ValueError):
        validate_run_id(bad_id)


def test_concurrent_writers_preserve_all_records_and_files(tmp_path: Path) -> None:
    data_dir = tmp_path / ".tokenwise"
    worker_count = 16

    def write_one(idx: int) -> str:
        run_id = generate_run_id()
        raw_out = f"raw stdout {idx}\n".encode("utf-8")
        raw_err = f"raw stderr {idx}\n".encode("utf-8")
        opt_out = f"opt {idx}\n".encode("utf-8")
        publish_raw_outputs(
            data_dir,
            run_id,
            stdout_file=io.BytesIO(raw_out),
            stderr_file=io.BytesIO(raw_err),
        )
        publish_optimized_stdout(data_dir, run_id, data=opt_out)
        rec = RunRecord(
            run_id=run_id,
            timestamp=utc_now_iso(),
            session_id="sess-conc",
            tool_use_id=f"call-{idx}",
            command=f"pytest test_{idx}.py",
            category="pytest",
            status="optimized",
            exit_code=0,
            stdout_raw_path=f"outputs/{run_id}/stdout.raw",
            stderr_raw_path=f"outputs/{run_id}/stderr.raw",
            stdout_optimized_path=f"outputs/{run_id}/stdout.optimized",
            input_bytes=100,
            output_bytes=40,
            input_tokens=25,
            output_tokens=10,
            saved_tokens=15,
            estimator="tiktoken:o200k_base",
            command_duration_ms=50.0,
            optimization_duration_ms=2.0,
            fallback_reason=None,
        )
        record_run(data_dir, rec)
        return run_id

    with ThreadPoolExecutor(max_workers=8) as pool:
        run_ids = list(pool.map(write_one, range(worker_count)))

    assert len(set(run_ids)) == worker_count
    runs = list_runs(data_dir, limit=100)
    assert len(runs) == worker_count

    stats = get_summary_stats(data_dir)
    assert stats is not None
    assert stats.total_runs == worker_count
    assert stats.optimized_runs == worker_count
    assert stats.total_input_tokens == worker_count * 25
    assert stats.total_output_tokens == worker_count * 10
    assert stats.total_saved_tokens == worker_count * 15
    assert stats.weighted_savings_pct == pytest.approx(60.0)

    for idx, rid in enumerate(run_ids):
        rec = get_run(data_dir, rid)
        assert rec is not None
        raw_stdout, raw_stderr = read_run_streams(data_dir, rid, optimized=False)
        opt_stdout, _ = read_run_streams(data_dir, rid, optimized=True)
        assert raw_stdout == f"raw stdout {idx}\n".encode("utf-8")
        assert raw_stderr == f"raw stderr {idx}\n".encode("utf-8")
        assert opt_stdout == f"opt {idx}\n".encode("utf-8")
