"""Pure deterministic output filter for configured finite Python log scripts."""

from __future__ import annotations

import re
from typing import Sequence

from tokenwise.filters import FilterResult

# Matches recognized INFO or DEBUG log lines (non-indented), optionally preceded
# by an ISO-like timestamp or bracketed level token.
_INFO_DEBUG_LINE_RE = re.compile(
    r"^(?:"
    r"(?:\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?\s+)?"
    r"(?:\[)?(?:INFO|DEBUG)(?:\])?(?:[:|\-\s]|$)"
    r")"
)

# Never collapse lines mentioning elevated severity or traceback diagnostics.
_PROTECTED_LOG_RE = re.compile(
    r"\b(?:WARNING|WARN|ERROR|CRITICAL|FATAL|EXCEPTION|TRACEBACK)\b",
    re.IGNORECASE,
)


def _is_collapsible_info_debug(line: str) -> bool:
    if not line or line[0].isspace():
        return False
    if _PROTECTED_LOG_RE.search(line):
        return False
    return bool(_INFO_DEBUG_LINE_RE.match(line))


def filter_logs_output(text: str, argv: Sequence[str] = ()) -> FilterResult:
    """Collapse consecutive identical INFO/DEBUG lines in place with repeat count.

    Preserves all distinct lines, warnings, errors, and tracebacks verbatim.
    """
    if not text or not text.strip():
        return FilterResult(text=None, applied=False, reason="empty_output")

    lines = text.splitlines()
    out: list[str] = []
    collapsed_lines = 0

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if _is_collapsible_info_debug(line):
            j = i + 1
            while j < n and lines[j] == line:
                j += 1
            count = j - i
            if count > 1:
                out.append(f"{line} (repeated {count} times)")
                collapsed_lines += count - 1
            else:
                out.append(line)
            i = j
        else:
            out.append(line)
            i += 1

    if collapsed_lines == 0:
        return FilterResult(text=None, applied=False, reason="no_collapsible_repeats")

    return FilterResult(text="\n".join(out) + "\n", applied=True)
