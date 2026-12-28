"""Pure command-aware output filters for TokenWise."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class FilterResult:
    """Outcome of a pure command-aware filter."""

    text: str | None
    applied: bool
    reason: str | None = None


def apply_filter(category: str, text: str, argv: Sequence[str] = ()) -> FilterResult:
    """Dispatch stdout text to the pure filter for *category*."""
    from tokenwise.filters.git import filter_git_status_output
    from tokenwise.filters.logs import filter_logs_output
    from tokenwise.filters.pytest import filter_pytest_output

    if category == "pytest":
        return filter_pytest_output(text, argv)
    if category == "git":
        return filter_git_status_output(text, argv)
    if category == "logs":
        return filter_logs_output(text, argv)
    return FilterResult(text=None, applied=False, reason=f"unsupported_category:{category}")
