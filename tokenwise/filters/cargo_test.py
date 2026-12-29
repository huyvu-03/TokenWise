"""Pure deterministic output filter for passing `cargo test` runs."""

from __future__ import annotations

import re
from typing import Sequence

from tokenwise.filters import FilterResult

_CARGO_RESULT_OK_RE = re.compile(r"^test result: ok\.\s+\d+ passed;\s+0 failed;")
_CARGO_RESULT_FAIL_RE = re.compile(r"^test result: FAILED\b")
_CARGO_TEST_PASS_RE = re.compile(r"^test .+ \.\.\. ok\r?$")
_CARGO_TEST_FAIL_RE = re.compile(r"^test .+ \.\.\. FAILED\r?$")


def filter_cargo_test_output(text: str, argv: Sequence[str] = ()) -> FilterResult:
    """Remove per-test passing lines from passing `cargo test` output.

    Preserves summary lines, ignored tests, compiler warnings, and unexpected
    lines. Falls back to raw output if any failure marker is present or if the
    output is not recognized as `cargo test` output.
    """
    del argv
    if not text or not text.strip():
        return FilterResult(text=None, applied=False, reason="empty_output")

    lines = text.split("\n")
    if any(_CARGO_RESULT_FAIL_RE.match(line) or _CARGO_TEST_FAIL_RE.match(line) for line in lines):
        return FilterResult(text=None, applied=False, reason="cargo_test_contains_failures")

    if not any(_CARGO_RESULT_OK_RE.match(line) for line in lines):
        return FilterResult(text=None, applied=False, reason="unrecognized_cargo_test_output")

    kept: list[str] = []
    removed = 0

    for line in lines:
        if _CARGO_TEST_PASS_RE.match(line):
            removed += 1
            continue
        kept.append(line)

    if removed == 0:
        return FilterResult(text=None, applied=False, reason="already_compact")

    return FilterResult(text="\n".join(kept), applied=True)
