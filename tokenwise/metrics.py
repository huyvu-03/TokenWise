"""Consistent token estimation and run metrics calculation for TokenWise."""

from __future__ import annotations

import hashlib
import base64
import json
import math
import os
import tempfile
from functools import lru_cache
from importlib.metadata import version
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

TIKTOKEN_ENCODING = "o200k_base"
_ENCODING_URL = "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken"
_ENCODING_SHA256 = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
FALLBACK_ESTIMATOR_NAME = "rough_bytes_div4"
TOKENIZER_CACHE_NAME = "tokenizer-cache"
_METADATA_NAME = "encoding.json"


def tokenizer_cache_dir(data_dir: Path) -> Path:
    return data_dir / TOKENIZER_CACHE_NAME


def _vocabulary_path(cache_dir: Path) -> Path:
    return cache_dir / hashlib.sha1(_ENCODING_URL.encode()).hexdigest()


def _atomic_write(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temporary = Path(tmp.name)
        tmp.write(data)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def prepare_tokenizer(cache_dir: Path) -> None:
    """Prepare the vocabulary and metadata at explicit installation time only."""
    import tiktoken
    from urllib.request import urlopen

    cache_dir = cache_dir.resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("TIKTOKEN_CACHE_DIR")
    os.environ["TIKTOKEN_CACHE_DIR"] = str(cache_dir)
    try:
        vocab = _vocabulary_path(cache_dir)
        if not vocab.is_file() or hashlib.sha256(vocab.read_bytes()).hexdigest() != _ENCODING_SHA256:
            with urlopen(_ENCODING_URL, timeout=30) as response:
                contents = response.read()
            if hashlib.sha256(contents).hexdigest() != _ENCODING_SHA256:
                raise ValueError("Tokenizer vocabulary checksum mismatch")
            _atomic_write(vocab, contents)
        encoder = tiktoken.get_encoding(TIKTOKEN_ENCODING)
        metadata = {
            "version": version("tiktoken"),
            "pat_str": encoder._pat_str,
            "special_tokens": encoder._special_tokens,
        }
        serialized = json.dumps(metadata, sort_keys=True).encode()
        _atomic_write(cache_dir / _METADATA_NAME, json.dumps({
            "metadata": metadata, "sha256": hashlib.sha256(serialized).hexdigest(),
        }).encode())
    finally:
        if previous is None:
            os.environ.pop("TIKTOKEN_CACHE_DIR", None)
        else:
            os.environ["TIKTOKEN_CACHE_DIR"] = previous
        reset_estimator_cache()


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


@lru_cache(maxsize=4)
def _get_tiktoken_encoder(cache_dir: Path | None = None) -> Any | None:
    try:
        if cache_dir is None:
            cache = os.environ.get("TIKTOKEN_CACHE_DIR", "")
            if not cache:
                return None
            cache_dir = Path(cache)
        contents = _vocabulary_path(cache_dir).read_bytes()
        if hashlib.sha256(contents).hexdigest() != _ENCODING_SHA256:
            return None
        manifest = json.loads((cache_dir / _METADATA_NAME).read_text(encoding="utf-8"))
        metadata = manifest["metadata"]
        if hashlib.sha256(json.dumps(metadata, sort_keys=True).encode()).hexdigest() != manifest["sha256"]:
            return None
        if metadata["version"] != version("tiktoken"):
            return None
        import tiktoken  # type: ignore[import-not-found]

        # Construct directly from verified bytes. get_encoding() may fetch on
        # a cache miss, so it is deliberately limited to installation.
        ranks = {}
        for line in contents.splitlines():
            if line:
                token, rank = line.split()
                ranks[base64.b64decode(token, validate=True)] = int(rank)
        return tiktoken.Encoding(TIKTOKEN_ENCODING, pat_str=metadata["pat_str"],
                                 mergeable_ranks=ranks, special_tokens=metadata["special_tokens"])
    except Exception:
        return None


def reset_estimator_cache() -> None:
    """Reset cached tokenizer state (primarily for unit tests)."""
    _get_tiktoken_encoder.cache_clear()


def estimate_tokens_from_bytes(data: bytes, *, cache_dir: Path | None = None) -> tuple[int, str]:
    """Estimate token count for raw UTF-8/binary bytes.

    Uses ``tiktoken`` (``o200k_base``) when installed and available, falling
    back cleanly to a clearly labeled rough byte-based estimate.
    """
    if not data:
        encoder = _get_tiktoken_encoder(cache_dir)
        if encoder is not None:
            return 0, f"tiktoken:{TIKTOKEN_ENCODING}"
        return 0, FALLBACK_ESTIMATOR_NAME

    encoder = _get_tiktoken_encoder(cache_dir)
    if encoder is not None:
        try:
            text = data.decode("utf-8", errors="replace")
            # Allow literal special-token strings inside command outputs/logs.
            count = len(encoder.encode(text, disallowed_special=()))
            return count, f"tiktoken:{TIKTOKEN_ENCODING}"
        except Exception:
            pass

    return math.ceil(len(data) / 4), FALLBACK_ESTIMATOR_NAME


def compute_run_metrics(
    *,
    raw_stdout: bytes,
    raw_stderr: bytes,
    emitted_stdout: bytes,
    command_duration_ms: float,
    optimization_duration_ms: float,
    estimator_fn: Callable[[bytes], tuple[int, str]] | None = None,
    cache_dir: Path | None = None,
) -> RunMetrics:
    """Compute byte and token counts including recovery hints and stderr."""
    est = estimator_fn or (lambda data: estimate_tokens_from_bytes(data, cache_dir=cache_dir))

    in_stdout_tokens, estimator_name = est(raw_stdout)
    in_stderr_tokens, stderr_estimator = est(raw_stderr)
    out_stdout_tokens, output_estimator = est(emitted_stdout)
    if len({estimator_name, stderr_estimator, output_estimator}) != 1:
        # Never subtract token counts produced by different methods.
        in_stdout_tokens = math.ceil(len(raw_stdout) / 4)
        in_stderr_tokens = math.ceil(len(raw_stderr) / 4)
        out_stdout_tokens = math.ceil(len(emitted_stdout) / 4)
        estimator_name = FALLBACK_ESTIMATOR_NAME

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
