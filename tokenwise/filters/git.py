"""Pure deterministic output filter for `git status` commands."""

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

    lines = text.splitlines()
    if not any(_GIT_RECOGNIZED_HEADER_RE.match(line) for line in lines):
        return FilterResult(text=None, applied=False, reason="unrecognized_git_status_output")

    kept: list[str] = []
    removed = 0

    for line in lines:
        if not line.strip():
            removed += 1
            continue
        if _GIT_ADVICE_RE.match(line):
            removed += 1
            continue
        kept.append(line)

    if removed == 0:
        return FilterResult(text=None, applied=False, reason="already_compact")

    return FilterResult(text="\n".join(kept) + "\n", applied=True)
