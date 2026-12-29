"""Pure deterministic output filter for passing `go test` runs."""

from __future__ import annotations

import re
from typing import Sequence

from tokenwise.filters import FilterResult

_GO_PASS_SUMMARY_RE = re.compile(r"^(?:ok\s+\S+\s+.+|PASS|\?\s+\S+\s+\[no test files\])\r?$")
_GO_FAIL_RE = re.compile(r"^\s*(?:---\s+FAIL:|FAIL\b)")
_GO_RUN_RE = re.compile(r"^===\s+RUN\s+(\S+)\r?$")
_GO_PASS_LINE_RE = re.compile(r"^---\s+PASS:\s+(\S+)\s+\(\d+(?:\.\d+)?s\)\r?$")


def filter_go_test_output(text: str, argv: Sequence[str] = ()) -> FilterResult:
    """Remove silent per-test passing chatter from passing `go test` output.

    Preserves package summaries (`ok`, `?`), `PASS`, `--- SKIP:`, and any
    diagnostic/log output along with its associated test name (`=== RUN` /
    `--- PASS:`). Falls back to raw output on any failure marker or
    unrecognized format.
    """
    del argv
    if not text or not text.strip():
        return FilterResult(text=None, applied=False, reason="empty_output")

    lines = text.split("\n")
    if any(_GO_FAIL_RE.match(line) for line in lines):
        return FilterResult(text=None, applied=False, reason="go_test_contains_failures")

    if not any(_GO_PASS_SUMMARY_RE.match(line) for line in lines):
        return FilterResult(text=None, applied=False, reason="unrecognized_go_test_output")

    kept: list[str] = []
    i = 0
    while i < len(lines):
        # Only adjacent, matching RUN/PASS pairs prove a silent test.
        # Preserve all nested, interleaved and diagnostic-bearing records.
        run = _GO_RUN_RE.fullmatch(lines[i])
        if run and i + 1 < len(lines):
            passed = _GO_PASS_LINE_RE.fullmatch(lines[i + 1])
            if passed and run.group(1) == passed.group(1):
                i += 2
                continue
        kept.append(lines[i])
        i += 1

    if len(kept) == len(lines):
        return FilterResult(text=None, applied=False, reason="already_compact")

    return FilterResult(text="\n".join(kept), applied=True)
