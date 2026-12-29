"""Pure deterministic output filters for read-only Git commands (`status`, `log`, `diff`)."""

from __future__ import annotations

import re
from typing import Sequence

from tokenwise.filters import FilterResult

_GIT_RECOGNIZED_HEADER_RE = re.compile(
    r"^(?:"
    r"On branch .+|"
    r"HEAD detached (?:at|from) .+|"
    r"Not currently on any branch\.|"
    r"You are currently (?:rebasing|bisecting|cherry-picking|reverting)|"
    r"Changes to be committed:|"
    r"Changes not staged for commit:|"
    r"Unmerged paths:|"
    r"Untracked files:|"
    r"Ignored files:|"
    r"No commits yet|"
    r"nothing to commit|"
    r"nothing added to commit"
    r")"
)

# Recognized parenthesized Git advice lines emitted by `git status`
_GIT_ADVICE_RE = re.compile(
    r"^ {2}\((?:"
    r'use "git [^"]+"[^)]*|'
    r"use 'git [^']+'[^)]*|"
    r'fix conflicts and run "git [^"]+"[^)]*|'
    r"fix conflicts and run 'git [^']+'[^)]*"
    r")\)$"
)

_GIT_COMMIT_RE = re.compile(r"^commit [0-9a-f]{7,64}(?: .+)?$")
_GIT_STAT_LINE_RE = re.compile(r"^\s*(\S.*?)\s*\|\s*(\d+)\s+([+-]+)\s*$")
_GIT_STAT_SUMMARY_RE = re.compile(r"^\s*\d+\s+files?\s+changed\b")
_GIT_DIFF_HEADER_RE = re.compile(r"^diff --git a/(.+) b/(.+)$")


def _split_lf_lines(text: str) -> tuple[list[str], bool]:
    """Split strictly on ``\\n`` so Unicode line separators (e.g. U+2028) are never altered."""
    has_trailing_nl = text.endswith("\n")
    body = text[:-1] if has_trailing_nl else text
    return body.split("\n"), has_trailing_nl


def _join_lf_lines(lines: list[str], has_trailing_nl: bool) -> str:
    joined = "\n".join(lines)
    return joined + "\n" if has_trailing_nl else joined


def _extract_git_subcommand(argv: Sequence[str]) -> str | None:
    """Return the Git subcommand (`status`, `log`, `diff`) from *argv*."""
    idx = 1 if argv else 0
    while idx < len(argv):
        token = argv[idx]
        if token in ("-c", "-C"):
            idx += 2
            continue
        return token
    return None


def _compact_stat_line(line: str) -> tuple[str, bool]:
    """Compact `--stat` histogram bars while preserving insertion/deletion direction."""
    match = _GIT_STAT_LINE_RE.match(line.rstrip("\r"))
    if match:
        path_part = match.group(1).strip()
        count_part = match.group(2)
        bars = match.group(3)
        has_plus = "+" in bars
        has_minus = "-" in bars
        if has_plus and has_minus:
            # Mixed bars convey the relative insertion/deletion proportions.
            return line, False
        elif has_plus:
            indicator = "+"
        else:
            indicator = "-"
        compacted = f"{path_part} | {count_part} ({indicator})"
        if len(compacted) < len(line):
            return compacted, True
    return line, False


def filter_git_status_output(text: str, argv: Sequence[str] = ()) -> FilterResult:
    """Remove recognized repetitive Git advice and blank formatting.

    Preserves all paths, status distinctions, branch/divergence information,
    and warnings. Already compact output (such as ``git status --short``)
    passes through unchanged.
    """
    if not text or not text.strip():
        return FilterResult(text=None, applied=False, reason="empty_output")

    # `git status --short` is already compact; leave it raw.
    if "--short" in argv or "-s" in argv:
        return FilterResult(text=None, applied=False, reason="already_compact")

    lines, has_trailing_nl = _split_lf_lines(text)
    if not any(_GIT_RECOGNIZED_HEADER_RE.match(line.rstrip("\r")) for line in lines):
        return FilterResult(text=None, applied=False, reason="unrecognized_git_status_output")

    kept: list[str] = []
    removed = 0

    for line in lines:
        stripped_cr = line.rstrip("\r")
        if not stripped_cr.strip():
            removed += 1
            continue
        if _GIT_ADVICE_RE.match(stripped_cr):
            removed += 1
            continue
        kept.append(line)

    if removed == 0:
        return FilterResult(text=None, applied=False, reason="already_compact")

    return FilterResult(text=_join_lf_lines(kept, has_trailing_nl), applied=True)


def filter_git_log_output(text: str, argv: Sequence[str] = ()) -> FilterResult:
    """Compact standard `git log` output while preserving hashes, authors, dates, messages, and stats."""
    if not text or not text.strip():
        return FilterResult(text=None, applied=False, reason="empty_output")

    if "--oneline" in argv:
        return FilterResult(text=None, applied=False, reason="already_compact")

    lines, has_trailing_nl = _split_lf_lines(text)
    if not any(_GIT_COMMIT_RE.match(line.rstrip("\r")) for line in lines):
        return FilterResult(text=None, applied=False, reason="unrecognized_git_log_output")

    out: list[str] = []
    compacted = False
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped_cr = line.rstrip("\r")
        if _GIT_COMMIT_RE.match(stripped_cr):
            header_parts = [stripped_cr.strip()]
            i += 1
            if i < n and lines[i].startswith("Merge:"):
                header_parts.append(lines[i].strip())
                i += 1
            if i + 1 >= n or not lines[i].startswith("Author:") or not lines[i + 1].startswith("Date:"):
                return FilterResult(text=None, applied=False, reason="unrecognized_git_log_output")
            header_parts.append(lines[i][len("Author:") :].strip())
            header_parts.append(lines[i + 1][len("Date:") :].strip())
            i += 2
            compacted = True
            out.append(" | ".join(header_parts))
            continue

        # Default log messages are indented by four spaces. Keep them verbatim.
        compact_line, changed = (line, False)
        if "--stat" in argv and not line.startswith("    "):
            compact_line, changed = _compact_stat_line(line)
        if changed:
            out.append(compact_line)
            compacted = True
        else:
            out.append(line)
        i += 1

    if not compacted:
        return FilterResult(text=None, applied=False, reason="already_compact")

    return FilterResult(text=_join_lf_lines(out, has_trailing_nl), applied=True)


def _filter_git_diff_stat(lines: list[str], has_trailing_nl: bool) -> FilterResult:
    if not any(
        _GIT_STAT_LINE_RE.match(line.rstrip("\r")) or _GIT_STAT_SUMMARY_RE.match(line.rstrip("\r"))
        for line in lines
    ):
        return FilterResult(text=None, applied=False, reason="unrecognized_git_diff_output")

    out: list[str] = []
    changed_any = False
    for line in lines:
        stripped_cr = line.rstrip("\r")
        if not stripped_cr.strip():
            changed_any = True
            continue
        compact_line, changed = _compact_stat_line(stripped_cr)
        if changed:
            changed_any = True
            out.append(compact_line)
        else:
            out.append(line)

    if not changed_any:
        return FilterResult(text=None, applied=False, reason="already_compact")
    return FilterResult(text=_join_lf_lines(out, has_trailing_nl), applied=True)


def filter_git_diff_output(text: str, argv: Sequence[str] = ()) -> FilterResult:
    """Compact redundant file labels while retaining patch content and metadata."""
    if not text or not text.strip():
        return FilterResult(text=None, applied=False, reason="empty_output")

    if "--name-only" in argv or "--name-status" in argv:
        return FilterResult(text=None, applied=False, reason="already_compact")

    lines, has_trailing_nl = _split_lf_lines(text)
    if "--stat" in argv:
        return _filter_git_diff_stat(lines, has_trailing_nl)

    if not any(_GIT_DIFF_HEADER_RE.match(line.rstrip("\r")) for line in lines):
        return FilterResult(text=None, applied=False, reason="unrecognized_git_diff_output")

    out: list[str] = []
    removed_any = False
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        header_match = _GIT_DIFF_HEADER_RE.match(line.rstrip("\r"))
        if not header_match:
            out.append(line)
            i += 1
            continue

        old_path, new_path = header_match.group(1), header_match.group(2)
        section_start = i
        i += 1
        while i < n and not _GIT_DIFF_HEADER_RE.match(lines[i].rstrip("\r")):
            i += 1
        section = lines[section_start:i]

        # Only drop an exact pair of redundant file labels before a text hunk.
        # All other metadata, including blob hashes and /dev/null, stays intact.
        first_hunk = next((j for j, s in enumerate(section) if s.startswith("@@ ")), None)
        if first_hunk is not None and first_hunk >= 3 and (
            section[first_hunk - 2].rstrip("\r") == f"--- a/{old_path}"
            and section[first_hunk - 1].rstrip("\r") == f"+++ b/{new_path}"
        ):
            out.extend(section[:first_hunk - 2])
            out.extend(section[first_hunk:])
            removed_any = True
        else:
            out.extend(section)

    if not removed_any:
        return FilterResult(text=None, applied=False, reason="already_compact")

    return FilterResult(text=_join_lf_lines(out, has_trailing_nl), applied=True)


def filter_git_output(text: str, argv: Sequence[str] = ()) -> FilterResult:
    """Dispatch read-only Git stdout to the matching subcommand filter."""
    subcmd = _extract_git_subcommand(argv)
    if subcmd == "log":
        return filter_git_log_output(text, argv)
    if subcmd == "diff":
        return filter_git_diff_output(text, argv)
    return filter_git_status_output(text, argv)
