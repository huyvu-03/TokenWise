"""Consistent token estimation and run metrics calculation for TokenWise."""

from __future__ import annotations

import hashlib
import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

TIKTOKEN_ENCODING = "o200k_base"
_ENCODING_URL = "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken"
_ENCODING_SHA256 = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
FALLBACK_ESTIMATOR_NAME = "rough_bytes_div4"

_cached_encoder: Any | None = None
_encoder_checked: bool = False


@dataclass(frozen=True)
class RunMetrics:
    input_bytes: int
    output_bytes: int
    input_tokens: int
    output_tokens: int
    saved_tokens: int
    savings_pct: float
    estimator: str
    command_duration_ms: float
    optimization_duration_ms: float


def _get_tiktoken_encoder() -> Any | None:
    global _cached_encoder, _encoder_checked
    if _encoder_checked:
        return _cached_encoder
    _encoder_checked = True
    try:
        # tiktoken fetches its vocabulary on a cache miss. The middleware
        # stays offline; the optional setup step can prewarm this cache.
        cache = os.environ.get("TIKTOKEN_CACHE_DIR", os.environ.get("DATA_GYM_CACHE_DIR", str(Path(tempfile.gettempdir()) / "data-gym-cache")))
        if not cache:
            return None
        key = hashlib.sha1(_ENCODING_URL.encode()).hexdigest()
        cached_file = Path(cache) / key
        if not cached_file.is_file() or hashlib.sha256(cached_file.read_bytes()).hexdigest() != _ENCODING_SHA256:
            return None
        import tiktoken  # type: ignore[import-not-found]

        _cached_encoder = tiktoken.get_encoding(TIKTOKEN_ENCODING)
    except Exception:
        _cached_encoder = None
    return _cached_encoder


def reset_estimator_cache() -> None:
    """Reset cached tokenizer state (primarily for unit tests)."""
    global _cached_encoder, _encoder_checked
    _cached_encoder = None
    _encoder_checked = False


def estimate_tokens_from_bytes(data: bytes) -> tuple[int, str]:
    """Estimate token count for raw UTF-8/binary bytes.

    Uses ``tiktoken`` (``o200k_base``) when installed and available, falling
    back cleanly to a clearly labeled rough byte-based estimate.
    """
    if not data:
        encoder = _get_tiktoken_encoder()
        if encoder is not None:
            return 0, f"tiktoken:{TIKTOKEN_ENCODING}"
        return 0, FALLBACK_ESTIMATOR_NAME

    encoder = _get_tiktoken_encoder()
    if encoder is not None:
        text = data.decode("utf-8", errors="replace")
        # Allow literal special-token strings inside command outputs/logs.
        count = len(encoder.encode(text, disallowed_special=()))
        return count, f"tiktoken:{TIKTOKEN_ENCODING}"

    return math.ceil(len(data) / 4), FALLBACK_ESTIMATOR_NAME


def compute_run_metrics(
    *,
    raw_stdout: bytes,
    raw_stderr: bytes,
    emitted_stdout: bytes,
    command_duration_ms: float,
    optimization_duration_ms: float,
    estimator_fn: Callable[[bytes], tuple[int, str]] | None = None,
) -> RunMetrics:
    """Compute byte and token counts including recovery hints and stderr."""
    est = estimator_fn or estimate_tokens_from_bytes

    in_stdout_tokens, estimator_name = est(raw_stdout)
    in_stderr_tokens, _ = est(raw_stderr)
    out_stdout_tokens, _ = est(emitted_stdout)

    input_bytes = len(raw_stdout) + len(raw_stderr)
    output_bytes = len(emitted_stdout) + len(raw_stderr)
    input_tokens = in_stdout_tokens + in_stderr_tokens
    output_tokens = out_stdout_tokens + in_stderr_tokens
    saved_tokens = input_tokens - output_tokens
    savings_pct = (saved_tokens / input_tokens * 100.0) if input_tokens > 0 else 0.0

    return RunMetrics(
        input_bytes=input_bytes,
        output_bytes=output_bytes,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        saved_tokens=saved_tokens,
        savings_pct=savings_pct,
        estimator=estimator_name,
        command_duration_ms=float(command_duration_ms),
        optimization_duration_ms=float(optimization_duration_ms),
    )
