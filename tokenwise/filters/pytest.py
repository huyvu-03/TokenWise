"""Pure deterministic output filter for pytest commands."""

from __future__ import annotations

import re
from typing import Sequence

from tokenwise.filters import FilterResult

_SESSION_START_RE = re.compile(r"^=+\s*test session starts\s*=+$")
_SECTION_BANNER_RE = re.compile(r"^=+\s*(.+?)\s*=+$")
_HEADER_META_RE = re.compile(
    r"^(platform |cachedir:|rootdir:|configfile:|testpaths:|plugins:|asyncio:|collecting\s*\.\.\.|collected\s+\d+\s+item)"
)
# Progress-only line containing exclusively passing dots (default or -q mode)
_PURE_DOT_PROGRESS_RE = re.compile(r"^(?:.+\.py\s+)?\.+(?:\s+\[\s*\d+%\])?$")
# Verbose `-v` passing line: `path/test_x.py::test_fn[with spaces] PASSED [ 12%]`
_VERBOSE_PASSED_RE = re.compile(r"^\S+\.py::.+\s+PASSED(?:\s+\[\s*\d+%\])?$")
# Recognized pytest final summary line (with or without `===` banners)
_FINAL_SUMMARY_RE = re.compile(
    r"^(?:=+\s*)?\d+\s+(?:passed|skipped|xfailed|xpassed|deselected|no tests ran)"
    r"(?:,\s*\d+\s+(?:passed|skipped|xfailed|xpassed|deselected|warnings?|errors?|failed))*"
    r"(?:\s+in\s+[0-9.]+s(?:\s+\([^)]+\))?)?(?:\s*=+)?$"
)
_NO_TESTS_RE = re.compile(r"^(?:=+\s*)?no tests ran in [0-9.]+s(?:\s*=+)?$")
_FAILURE_LINE_RE = re.compile(
    r"^(?:(?:FAILED|ERROR)\s+\S+|.+\.py::.+\s+(?:FAILED|ERROR)(?:\s+\[\s*\d+%\])?|=+\s*(?:FAILURES|ERRORS)\s*=+)$"
)


def _is_final_summary(line: str) -> bool:
    stripped = line.strip()
    return bool(_FINAL_SUMMARY_RE.match(stripped) or _NO_TESTS_RE.match(stripped))


def filter_pytest_output(text: str, argv: Sequence[str] = ()) -> FilterResult:
    """Remove recognized passing-test chatter and progress-only lines.

    Preserves final summary, warnings, skips, xfails, and unexpected lines.
    Falls back to raw if the output does not contain a recognized pytest summary
    or appears to contain failure/error markers.
    """
    if not text or not text.strip():
        return FilterResult(text=None, applied=False, reason="empty_output")

    lines = text.splitlines()

    # Locate the final summary line from the bottom (ignoring trailing blanks).
    summary_idx: int | None = None
    for idx in range(len(lines) - 1, -1, -1):
        stripped = lines[idx].strip()
        if not stripped:
            continue
        if _is_final_summary(stripped):
            summary_idx = idx
        break

    if summary_idx is None:
        return FilterResult(text=None, applied=False, reason="unrecognized_pytest_output")

    summary_line = lines[summary_idx].strip()
    if re.search(r"\b\d+\s+(?:failed|errors?)\b", summary_line, re.IGNORECASE):
        return FilterResult(text=None, applied=False, reason="pytest_failures_present")

    kept: list[str] = []
    omitted_count = 0
    in_preserved_section = False

    for idx, raw_line in enumerate(lines):
        stripped = raw_line.strip()

        if idx == summary_idx:
            in_preserved_section = False
            kept.append(raw_line)
            continue

        # Preserve entire warnings summary / short test summary / unexpected sections
        banner_match = _SECTION_BANNER_RE.match(stripped)
        if banner_match:
            title = banner_match.group(1).strip().lower()
            if title == "test session starts":
                in_preserved_section = False
                omitted_count += 1
                continue
            if "warning" in title or "short test summary" in title:
                in_preserved_section = True
                kept.append(raw_line)
                continue
            # Unknown banner: preserve and do not silently drop its contents
            in_preserved_section = True
            kept.append(raw_line)
            continue

        if in_preserved_section:
            kept.append(raw_line)
            continue

        if not stripped:
            # Drop redundant blank spacing outside preserved sections
            omitted_count += 1
            continue

        if _HEADER_META_RE.match(stripped):
            omitted_count += 1
            continue

        if _PURE_DOT_PROGRESS_RE.match(stripped):
            omitted_count += 1
            continue

        if _VERBOSE_PASSED_RE.match(stripped):
            omitted_count += 1
            continue

        # If a line indicates unexpected failure/error markers despite exit 0,
        # bail out to raw output for safety.
        if _FAILURE_LINE_RE.match(stripped):
            return FilterResult(text=None, applied=False, reason="pytest_unexpected_failure_marker")

        # Preserve skips, xfails, warnings, custom prints, and any unrecognized lines
        kept.append(raw_line)

    if omitted_count == 0:
        return FilterResult(text=None, applied=False, reason="already_compact")

    compact_lines = [f"[pytest] omitted {omitted_count} passing/header lines", *kept]
    return FilterResult(text="\n".join(compact_lines) + "\n", applied=True)
