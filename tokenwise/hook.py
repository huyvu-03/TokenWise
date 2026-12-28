"""Codex PreToolUse hook entry point for TokenWise.

Reads Codex hook stdin JSON, validates the event, enabled state, and allowlisted
command, and emits a controlled PowerShell rewrite targeting ``runner.py``.
Never executes the target command.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path
from typing import Any, Mapping, TextIO

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tokenwise.commands import CommandMatch, classify_command, ps_single_quote, tokenize_simple_command
from tokenwise.storage import get_data_dir, is_enabled, read_config

PAYLOAD_VERSION = 1


def encode_payload(payload: Mapping[str, Any]) -> str:
    """Encode runner metadata and validated argv as URL-safe base64 JSON."""
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def build_wrapper_command(
    *,
    python_exe: str | Path,
    runner_script: str | Path,
    project_root: Path,
    match: CommandMatch,
    session_id: str | None = None,
    tool_use_id: str | None = None,
    command_cwd: Path | None = None,
) -> str:
    """Build the controlled PowerShell command invoking the TokenWise runner."""
    wire_payload: dict[str, Any] = {
        "v": PAYLOAD_VERSION,
        "category": match.category,
        "argv": list(match.argv),
        "original_command": match.original_command,
    }
    if session_id:
        wire_payload["session_id"] = session_id
    if tool_use_id:
        wire_payload["tool_use_id"] = tool_use_id

    encoded = encode_payload(wire_payload)
    # Append `; exit $LASTEXITCODE` because `pwsh.exe -Command` collapses bare
    # native nonzero exit codes to 1 without an explicit exit propagation.
    wrapper = (
        f"& {ps_single_quote(str(python_exe))} {ps_single_quote(str(runner_script))} "
        f"--project {ps_single_quote(str(project_root))} "
        f"--payload {ps_single_quote(encoded)}; exit $LASTEXITCODE"
    )
    # The hook's PATH and the actual PowerShell session can differ. Confirm
    # the original command still resolves to the same native executable in
    # that shell (including aliases/functions), before taking the wrapper path.
    tokens = tokenize_simple_command(match.original_command)
    if not tokens or tuple(tokens[1:]) != match.argv[1:]:
        raise ValueError("Invalid original command for wrapper")
    head = ps_single_quote(tokens[0])
    executable = ps_single_quote(match.argv[0])
    condition = (
        f"$tw_cmd -and $tw_cmd.CommandType -eq 'Application' -and $tw_cmd.Path -eq {executable}"
    )
    if command_cwd is not None:
        condition += f" -and (Get-Location).ProviderPath -eq {ps_single_quote(str(command_cwd.resolve()))}"
    return (
        f"$tw_cmd = Microsoft.PowerShell.Core\\Get-Command -Name {head} -ErrorAction SilentlyContinue "
        f"| Select-Object -First 1; if ({condition}) {{ {wrapper} }} "
        f"else {{ {match.original_command} }}"
    )


def evaluate_hook_request(
    raw_input: str,
    *,
    project_root: Path,
    python_exe: str | Path | None = None,
    runner_script: str | Path | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Process a raw Codex PreToolUse stdin string.

    Returns the hook response JSON dict to emit on stdout, or ``None`` if the
    command should run natively without rewriting.
    """
    if not raw_input or not raw_input.strip():
        return None

    try:
        payload = json.loads(raw_input)
    except json.JSONDecodeError:
        return None

    if not isinstance(payload, dict):
        return None
    if payload.get("hook_event_name") != "PreToolUse":
        return None
    if payload.get("tool_name") != "Bash":
        return None

    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    command = tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        return None

    resolved_project = project_root.resolve()
    data_dir = get_data_dir(resolved_project)
    if not is_enabled(data_dir):
        return None

    config = read_config(data_dir)
    raw_cwd = payload.get("cwd")
    if isinstance(raw_cwd, str) and raw_cwd.strip():
        cwd = Path(raw_cwd)
    else:
        cwd = resolved_project

    match = classify_command(
        command,
        project_root=resolved_project,
        cwd=cwd,
        log_scripts=config.get("log_scripts", ()),
        env=env,
    )
    if match is None:
        return None

    resolved_python = Path(python_exe).resolve() if python_exe else Path(sys.executable).resolve()
    resolved_runner = (
        Path(runner_script).resolve()
        if runner_script
        else (Path(__file__).resolve().parent / "runner.py")
    )

    session_id = payload.get("session_id")
    tool_use_id = payload.get("tool_use_id")

    rewritten = build_wrapper_command(
        python_exe=resolved_python,
        runner_script=resolved_runner,
        project_root=resolved_project,
        match=match,
        session_id=session_id if isinstance(session_id, str) else None,
        tool_use_id=tool_use_id if isinstance(tool_use_id, str) else None,
        command_cwd=cwd,
    )

    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "updatedInput": {
                "command": rewritten,
            },
        }
    }


def main(
    argv: list[str] | None = None,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> int:
    """CLI entry point invoked by Codex PreToolUse hook."""
    parser = argparse.ArgumentParser(prog="tokenwise-hook", add_help=False)
    parser.add_argument("--project", required=True)
    try:
        args, _unknown = parser.parse_known_args(argv)
    except SystemExit:
        return 0

    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout

    try:
        raw_input = in_stream.read()
        response = evaluate_hook_request(
            raw_input,
            project_root=Path(args.project),
        )
        if response is not None:
            out_stream.write(json.dumps(response, ensure_ascii=False))
            out_stream.flush()
    except Exception:
        # Fail open to native execution on any unexpected hook error.
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
