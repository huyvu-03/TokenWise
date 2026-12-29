"""Shared command allowlist, strict PowerShell-safe tokenizer, and validator."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

# Characters rejected anywhere in a command because of PowerShell/shell
# metacharacter, interpolation, escape, or multi-statement semantics.
_ALWAYS_FORBIDDEN_CHARS = frozenset("\r\n\x00|&;><`$(){}*?[]~#‘’“”")

# Additional characters rejected when unquoted.
_UNQUOTED_FORBIDDEN_CHARS = frozenset("@,%")

_PYTEST_ALLOWED_FLAGS = frozenset({"-v", "-q"})
_GIT_LOG_FLAGS = frozenset(
    {"--stat", "--oneline", "--name-status", "--name-only", "--no-merges", "--first-parent"}
)
_GIT_DIFF_FLAGS = frozenset(
    {"--staged", "--cached", "--stat", "--name-status", "--name-only"}
)
_CARGO_TEST_BOOL_FLAGS = frozenset(
    {"--workspace", "--all-targets", "--lib", "--bins", "--tests", "--doc", "--no-fail-fast", "-q", "--quiet"}
)
_CARGO_TEST_VALUE_FLAGS = frozenset({"-p", "--package", "--test", "--bin"})
_GO_TEST_BOOL_FLAGS = frozenset({"-v", "-race", "-short"})
_PYTHON_NAMES = frozenset({"python", "python.exe"})
_PYTEST_NAMES = frozenset({"pytest", "pytest.exe"})
_GIT_NAMES = frozenset({"git", "git.exe"})
_CARGO_NAMES = frozenset({"cargo", "cargo.exe"})
_GO_NAMES = frozenset({"go", "go.exe"})


@dataclass(frozen=True)
class CommandMatch:
    """Validated allowlisted command ready for wrapper transport."""

    category: str
    argv: tuple[str, ...]
    original_command: str


def ps_single_quote(value: str) -> str:
    """Quote a literal string safely for PowerShell single-quoted strings."""
    return "'" + value.replace("'", "''") + "'"


def tokenize_simple_command(command: str) -> list[str] | None:
    """Parse a simple Windows PowerShell command without shell syntax.

    Returns a list of literal tokens, or ``None`` if the command contains shell
    metacharacters, pipelines, redirections, command substitutions, variable
    references, backtick escapes, multiple statements, environment assignments,
    or uncertain quoting.
    """
    if not isinstance(command, str):
        return None
    stripped = command.strip()
    if not stripped:
        return None

    # PowerShell requires its call operator for a quoted executable path.
    # Accept only this leading literal invocation; every other '&' is rejected.
    literal_call = stripped.startswith(("& ", "&\t"))
    if literal_call:
        stripped = stripped[1:].lstrip(" \t")
        if not stripped:
            return None
    elif stripped.startswith(("'", '"')):
        # A quoted string in command position is an expression, not a command.
        return None

    for ch in stripped:
        if ch in _ALWAYS_FORBIDDEN_CHARS:
            return None

    tokens: list[str] = []
    i = 0
    n = len(stripped)

    while i < n:
        while i < n and stripped[i] in (" ", "\t"):
            i += 1
        if i >= n:
            break

        ch = stripped[i]
        if ch in ("'", '"'):
            quote = ch
            i += 1
            start = i
            while i < n and stripped[i] != quote:
                # Reject backslash-before-quote in double quotes due to
                # Win32/PowerShell escaping ambiguity.
                if quote == '"' and stripped[i] == "\\" and i + 1 < n and stripped[i + 1] == '"':
                    return None
                i += 1
            if i >= n:
                # Unclosed quote
                return None
            token = stripped[start:i]
            i += 1
            # Reject glued tokens like "foo"bar or 'a''b'
            if i < n and stripped[i] not in (" ", "\t"):
                return None
            if not token:
                return None
            tokens.append(token)
        else:
            start = i
            while i < n and stripped[i] not in (" ", "\t"):
                if stripped[i] in ("'", '"') or stripped[i] in _UNQUOTED_FORBIDDEN_CHARS:
                    return None
                i += 1
            token = stripped[start:i]
            if not token:
                return None
            tokens.append(token)

    if not tokens:
        return None

    # Reject leading environment assignment style (e.g. FOO=1 pytest)
    if "=" in tokens[0]:
        return None

    return tokens


def _is_native_exe(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() == ".exe"


def _search_path_first_match(name: str, env: dict[str, str] | None = None) -> Path | None:
    """Locate the first executable/script match on PATH without searching cwd.

    Returns the first matching candidate across PATH directories (checking
    PowerShell script ``.ps1`` and ``PATHEXT`` entries) so that ``.ps1``,
    ``.cmd``, or ``.bat`` shims take precedence and cause native passthrough
    instead of being bypassed in favor of a later ``.exe``.
    """
    effective_env = env if env is not None else os.environ
    raw_path = effective_env.get("PATH") or effective_env.get("Path") or ""
    if not raw_path:
        return None

    has_ext = bool(Path(name).suffix)
    if has_ext:
        candidate_names = [name]
    else:
        raw_pathext = effective_env.get("PATHEXT", ".COM;.EXE;.BAT;.CMD")
        exts: list[str] = []
        for ext in (".ps1", *raw_pathext.split(os.pathsep)):
            cleaned = ext.strip().lower()
            if cleaned and not cleaned.startswith("."):
                cleaned = "." + cleaned
            if cleaned and cleaned not in exts:
                exts.append(cleaned)
        candidate_names = [f"{name}{ext}" for ext in exts]

    for entry in raw_path.split(os.pathsep):
        cleaned_dir = entry.strip().strip('"')
        if not cleaned_dir or cleaned_dir in (".", "./", ".\\"):
            continue
        dir_path = Path(cleaned_dir)
        if not dir_path.is_absolute() or not dir_path.is_dir():
            continue
        for cand_name in candidate_names:
            cand_path = dir_path / cand_name
            if cand_path.is_file():
                return cand_path.resolve()
    return None


def resolve_native_executable(
    head: str,
    *,
    allowed_names: frozenset[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> str | None:
    """Resolve *head* strictly to an existing native ``.exe`` file.

    Leaves aliases, functions, ``.cmd``/``.bat``/``.ps1`` shims, and ambiguous
    resolutions unmatched (returns ``None``).
    """
    if not head or not head.strip():
        return None

    head_path = Path(head)
    base_name = head_path.name.lower()
    if base_name not in allowed_names:
        return None

    # Explicit path (contains directory separator or drive specifier)
    if any(sep in head for sep in ("\\", "/")) or ":" in head:
        if head_path.is_absolute():
            resolved = head_path.resolve()
        elif cwd is not None:
            resolved = (cwd / head_path).resolve()
        else:
            return None
        if not _is_native_exe(resolved):
            return None
        if resolved.name.lower() not in allowed_names:
            return None
        return str(resolved)

    first_match = _search_path_first_match(head, env=env)
    if first_match is None:
        return None
    if not _is_native_exe(first_match):
        return None
    if first_match.name.lower() not in allowed_names:
        return None
    return str(first_match)


def _is_safe_pytest_target(token: str) -> bool:
    if not token or token.startswith("-"):
        return False
    # Reject option-like tokens or empty node separators
    if token.strip() != token:
        return False
    return True


def _validate_pytest_args(args: Sequence[str]) -> bool:
    for arg in args:
        if arg.startswith("-"):
            if arg not in _PYTEST_ALLOWED_FLAGS:
                return False
        elif not _is_safe_pytest_target(arg):
            return False
    return True


def _resolve_within_project(
    path_arg: str,
    *,
    project_root: Path,
    cwd: Path,
) -> Path | None:
    if not path_arg or path_arg.strip() != path_arg or path_arg.startswith("-"):
        return None
    try:
        candidate = Path(path_arg)
        if not candidate.is_absolute():
            candidate = cwd / candidate
        candidate_resolved = candidate.resolve()
        proj_resolved = project_root.resolve()
    except OSError:
        return None

    proj_str = str(proj_resolved)
    cand_str = str(candidate_resolved)
    if proj_str.startswith("\\\\?\\"):
        proj_str = proj_str[4:]
    if cand_str.startswith("\\\\?\\"):
        cand_str = cand_str[4:]
    try:
        if os.path.commonpath([os.path.normcase(proj_str), os.path.normcase(cand_str)]) != os.path.normcase(proj_str):
            return None
    except ValueError:
        return None
    return candidate_resolved


def _is_positive_int_str(token: str) -> bool:
    return token.isascii() and token.isdigit() and bool(token.lstrip("0"))


def _is_safe_positional_arg(token: str) -> bool:
    return bool(token) and token.strip() == token and not token.startswith("-")


def _validate_git_log_args(args: Sequence[str]) -> bool:
    idx = 0
    after_dashdash = False
    while idx < len(args):
        token = args[idx]
        if after_dashdash:
            if not _is_safe_positional_arg(token):
                return False
            idx += 1
            continue
        if token == "--":
            after_dashdash = True
            idx += 1
            continue
        if token in _GIT_LOG_FLAGS:
            idx += 1
            continue
        if token == "-n":
            if idx + 1 >= len(args) or not _is_positive_int_str(args[idx + 1]):
                return False
            idx += 2
            continue
        if token.startswith("--max-count="):
            if not _is_positive_int_str(token.partition("=")[2]):
                return False
            idx += 1
            continue
        if token.startswith("-") and len(token) >= 2 and _is_positive_int_str(token[1:]):
            idx += 1
            continue
        if token.startswith("-"):
            return False
        if not _is_safe_positional_arg(token):
            return False
        idx += 1
    return True


def _validate_git_diff_args(args: Sequence[str]) -> bool:
    idx = 0
    after_dashdash = False
    while idx < len(args):
        token = args[idx]
        if after_dashdash:
            if not _is_safe_positional_arg(token):
                return False
            idx += 1
            continue
        if token == "--":
            after_dashdash = True
            idx += 1
            continue
        if token in _GIT_DIFF_FLAGS:
            idx += 1
            continue
        if token.startswith("-"):
            return False
        if not _is_safe_positional_arg(token):
            return False
        idx += 1
    return True


def _validate_git_args(
    args: Sequence[str],
    *,
    project_root: Path,
    cwd: Path,
) -> bool:
    idx = 0
    safe_directory: str | None = None
    seen_big_c = False
    git_cwd = cwd

    while idx < len(args):
        token = args[idx]
        if token == "-c":
            if safe_directory is not None or idx + 1 >= len(args):
                return False
            key, sep, value = args[idx + 1].partition("=")
            if not sep or key.lower() != "safe.directory":
                return False
            safe_directory = value
            idx += 2
        elif token == "-C":
            if seen_big_c or idx + 1 >= len(args):
                return False
            resolved_cwd = _resolve_within_project(args[idx + 1], project_root=project_root, cwd=cwd)
            if resolved_cwd is None:
                return False
            git_cwd = resolved_cwd
            seen_big_c = True
            idx += 2
        else:
            break

    if safe_directory is not None and _resolve_within_project(
        safe_directory, project_root=project_root, cwd=git_cwd
    ) is None:
        return False

    remaining = args[idx:]
    if not remaining:
        return False
    subcmd = remaining[0]
    sub_args = remaining[1:]
    if subcmd == "status":
        return len(sub_args) == 0 or (len(sub_args) == 1 and sub_args[0] == "--short")
    if subcmd == "log":
        return _validate_git_log_args(sub_args)
    if subcmd == "diff":
        return _validate_git_diff_args(sub_args)
    return False


def _validate_cargo_test_args(args: Sequence[str]) -> bool:
    if not args or args[0] != "test":
        return False
    idx = 1
    while idx < len(args):
        token = args[idx]
        if token in _CARGO_TEST_BOOL_FLAGS:
            idx += 1
            continue
        if token in _CARGO_TEST_VALUE_FLAGS:
            if idx + 1 >= len(args) or not _is_safe_positional_arg(args[idx + 1]):
                return False
            idx += 2
            continue
        if token.startswith("-"):
            return False
        if not _is_safe_positional_arg(token):
            return False
        idx += 1
    return True


def _validate_go_test_args(args: Sequence[str]) -> bool:
    if not args or args[0] != "test":
        return False
    idx = 1
    while idx < len(args):
        token = args[idx]
        if token in _GO_TEST_BOOL_FLAGS:
            idx += 1
            continue
        if token == "-count":
            if idx + 1 >= len(args) or not _is_positive_int_str(args[idx + 1]):
                return False
            idx += 2
            continue
        if token.startswith("-count="):
            if not _is_positive_int_str(token.partition("=")[2]):
                return False
            idx += 1
            continue
        if token == "-timeout":
            if idx + 1 >= len(args) or not _is_safe_positional_arg(args[idx + 1]):
                return False
            idx += 2
            continue
        if token.startswith("-timeout="):
            if not _is_safe_positional_arg(token.partition("=")[2]):
                return False
            idx += 1
            continue
        if token == "-run":
            if idx + 1 >= len(args) or not _is_safe_positional_arg(args[idx + 1]):
                return False
            idx += 2
            continue
        if token.startswith("-run="):
            if not _is_safe_positional_arg(token.partition("=")[2]):
                return False
            idx += 1
            continue
        if token.startswith("-"):
            return False
        if not _is_safe_positional_arg(token):
            return False
        idx += 1
    return True


def _matches_configured_log_script(
    script_arg: str,
    *,
    project_root: Path,
    cwd: Path,
    log_scripts: Sequence[str],
) -> bool:
    if not log_scripts:
        return False

    candidate_resolved = _resolve_within_project(
        script_arg, project_root=project_root, cwd=cwd
    )
    if candidate_resolved is None:
        return False

    if candidate_resolved.suffix.lower() != ".py":
        return False

    proj_resolved = project_root.resolve()
    candidate_key = os.path.normcase(str(candidate_resolved))
    for configured in log_scripts:
        if not configured or not configured.strip():
            continue
        try:
            cfg_path = Path(configured)
            if not cfg_path.is_absolute():
                cfg_path = proj_resolved / cfg_path
            cfg_resolved = cfg_path.resolve()
        except OSError:
            continue
        if os.path.normcase(str(cfg_resolved)) == candidate_key:
            return True
    return False


def classify_command(
    command: str,
    *,
    project_root: Path,
    cwd: Path | None = None,
    log_scripts: Sequence[str] = (),
    env: dict[str, str] | None = None,
) -> CommandMatch | None:
    """Classify and validate a raw Codex shell command string.

    Returns a :class:`CommandMatch` with resolved native executable and
    validated argv, or ``None`` if the command should remain native.
    """
    tokens = tokenize_simple_command(command)
    if not tokens:
        return None

    effective_cwd = (cwd or project_root).resolve()
    head = tokens[0]
    head_name = Path(head).name.lower()
    rest = tokens[1:]

    # 1. Direct `pytest ...`
    if head_name in _PYTEST_NAMES:
        exe = resolve_native_executable(
            head, allowed_names=_PYTEST_NAMES, cwd=effective_cwd, env=env
        )
        if exe and _validate_pytest_args(rest):
            return CommandMatch(
                category="pytest",
                argv=(exe, *rest),
                original_command=command.strip(),
            )
        return None

    # 2. `python -m pytest ...` OR configured finite log script `python <script.py>`
    if head_name in _PYTHON_NAMES:
        exe = resolve_native_executable(
            head, allowed_names=_PYTHON_NAMES, cwd=effective_cwd, env=env
        )
        if not exe:
            return None
        if len(rest) >= 2 and rest[0] == "-m" and rest[1] == "pytest":
            if _validate_pytest_args(rest[2:]):
                return CommandMatch(
                    category="pytest",
                    argv=(exe, "-m", "pytest", *rest[2:]),
                    original_command=command.strip(),
                )
            return None
        if len(rest) == 1 and _matches_configured_log_script(
            rest[0],
            project_root=project_root,
            cwd=effective_cwd,
            log_scripts=log_scripts,
        ):
            return CommandMatch(
                category="logs",
                argv=(exe, rest[0]),
                original_command=command.strip(),
            )
        return None

    # 3. Read-only Git commands (`status`, `log`, `diff`) with optional project-scoped `-C` / `-c safe.directory`
    if head_name in _GIT_NAMES:
        exe = resolve_native_executable(
            head, allowed_names=_GIT_NAMES, cwd=effective_cwd, env=env
        )
        if exe and _validate_git_args(rest, project_root=project_root, cwd=effective_cwd):
            return CommandMatch(
                category="git",
                argv=(exe, *rest),
                original_command=command.strip(),
            )
        return None

    # 4. `cargo test ...`
    if head_name in _CARGO_NAMES:
        exe = resolve_native_executable(
            head, allowed_names=_CARGO_NAMES, cwd=effective_cwd, env=env
        )
        if exe and _validate_cargo_test_args(rest):
            return CommandMatch(
                category="cargo_test",
                argv=(exe, *rest),
                original_command=command.strip(),
            )
        return None

    # 5. `go test ...`
    if head_name in _GO_NAMES:
        exe = resolve_native_executable(
            head, allowed_names=_GO_NAMES, cwd=effective_cwd, env=env
        )
        if exe and _validate_go_test_args(rest):
            return CommandMatch(
                category="go_test",
                argv=(exe, *rest),
                original_command=command.strip(),
            )
        return None

    return None


def validate_decoded_command(
    category: str,
    argv: Sequence[str],
    *,
    project_root: Path,
    cwd: Path | None = None,
    log_scripts: Sequence[str] = (),
) -> bool:
    """Revalidate decoded wrapper payload arguments against the shared allowlist."""
    if not isinstance(category, str) or not argv:
        return False
    if not all(isinstance(part, str) and part != "" for part in argv):
        return False
    for part in argv:
        if any(ch in _ALWAYS_FORBIDDEN_CHARS for ch in part):
            return False

    exe_path = Path(argv[0])
    if not exe_path.is_absolute() or not _is_native_exe(exe_path):
        return False

    exe_name = exe_path.name.lower()
    rest = list(argv[1:])
    effective_cwd = (cwd or project_root).resolve()

    if category == "pytest":
        if exe_name in _PYTEST_NAMES:
            return _validate_pytest_args(rest)
        if exe_name in _PYTHON_NAMES:
            return len(rest) >= 2 and rest[0] == "-m" and rest[1] == "pytest" and _validate_pytest_args(rest[2:])
        return False

    if category == "git":
        return exe_name in _GIT_NAMES and _validate_git_args(
            rest, project_root=project_root, cwd=effective_cwd
        )

    if category == "logs":
        return (
            exe_name in _PYTHON_NAMES
            and len(rest) == 1
            and _matches_configured_log_script(
                rest[0],
                project_root=project_root,
                cwd=effective_cwd,
                log_scripts=log_scripts,
            )
        )

    if category == "cargo_test":
        return exe_name in _CARGO_NAMES and _validate_cargo_test_args(rest)

    if category == "go_test":
        return exe_name in _GO_NAMES and _validate_go_test_args(rest)

    return False
