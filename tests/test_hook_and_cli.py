"""Unit tests for PreToolUse hook evaluation and CLI install/uninstall/state."""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

from tokenwise.cli import (
    install_project,
    is_hook_installed,
    main as cli_main,
    uninstall_project,
)
from tokenwise.commands import validate_decoded_command
from tokenwise.hook import evaluate_hook_request, main as hook_main
from tokenwise.runner import decode_payload
from tokenwise.storage import get_data_dir, get_hooks_path, read_enabled_state, write_enabled_state


def _extract_payload_from_rewritten(rewritten_cmd: str) -> str:
    marker = "--payload '"
    idx = rewritten_cmd.index(marker) + len(marker)
    end = rewritten_cmd.index("'", idx)
    return rewritten_cmd[idx:end]


def test_install_preserves_existing_hooks_and_is_idempotent(tmp_path: Path) -> None:
    project = tmp_path / "repo with spaces"
    project.mkdir()
    hooks_path = get_hooks_path(project)
    hooks_path.parent.mkdir(parents=True, exist_ok=True)

    preexisting = {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "^Bash$",
                    "hooks": [{"type": "command", "command": "echo existing-pre"}],
                }
            ],
            "Stop": [
                {
                    "hooks": [{"type": "command", "command": "echo existing-stop"}],
                }
            ],
        },
        "customKey": True,
    }
    hooks_path.write_text(json.dumps(preexisting, indent=2), encoding="utf-8")

    # First install: starts disabled and preserves preexisting hooks
    res1 = install_project(project, log_scripts=["scripts/demo_logs.py"])
    assert res1["enabled"] is False
    assert res1["updated"] is False
    assert is_hook_installed(project) is True

    data_dir = get_data_dir(project)
    assert read_enabled_state(data_dir) == (False, "ok")

    doc1 = json.loads(hooks_path.read_text(encoding="utf-8"))
    assert doc1["customKey"] is True
    assert doc1["hooks"]["Stop"] == preexisting["hooks"]["Stop"]
    assert len(doc1["hooks"]["PreToolUse"]) == 2
    assert doc1["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == "echo existing-pre"

    # Re-install is idempotent and does not duplicate entries
    res2 = install_project(project)
    assert res2["updated"] is True
    doc2 = json.loads(hooks_path.read_text(encoding="utf-8"))
    assert len(doc2["hooks"]["PreToolUse"]) == 2

    # Save dummy artifact in .tokenwise/outputs to ensure uninstall keeps saved outputs
    artifact = data_dir / "outputs" / "run123" / "stdout.raw"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(b"saved raw bytes")

    # Uninstall removes ONLY TokenWise's hook
    ures = uninstall_project(project)
    assert ures["removed"] is True
    assert is_hook_installed(project) is False
    assert artifact.read_bytes() == b"saved raw bytes"

    doc3 = json.loads(hooks_path.read_text(encoding="utf-8"))
    assert doc3 == preexisting


def test_uninstall_removes_empty_hooks_file_when_no_other_hooks(tmp_path: Path) -> None:
    project = tmp_path / "clean_proj"
    project.mkdir()
    install_project(project)
    hooks_path = get_hooks_path(project)
    assert hooks_path.is_file()

    uninstall_project(project)
    assert not hooks_path.exists()


def test_cli_enable_disable_status_from_subdirectory(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    project = tmp_path / "proj"
    nested = project / "src" / "pkg"
    nested.mkdir(parents=True)

    assert cli_main(["install", "--project", str(project)]) == 0
    capsys.readouterr()

    monkeypatch.chdir(nested)
    assert cli_main(["status"]) == 0
    out = capsys.readouterr().out
    assert "installed" in out
    assert "disabled" in out

    assert cli_main(["enable"]) == 0
    capsys.readouterr()
    assert read_enabled_state(get_data_dir(project)) == (True, "ok")

    assert cli_main(["disable"]) == 0
    capsys.readouterr()
    assert read_enabled_state(get_data_dir(project)) == (False, "ok")


def test_hook_returns_empty_when_disabled_or_malformed(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    install_project(project)

    valid_event = json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "python -m pytest"},
            "cwd": str(project),
        }
    )

    # Disabled by default -> no rewrite
    assert evaluate_hook_request(valid_event, project_root=project) is None

    # Corrupt state.json -> fail closed (disabled)
    (get_data_dir(project) / "state.json").write_text("{bad json", encoding="utf-8")
    assert evaluate_hook_request(valid_event, project_root=project) is None

    # Enable, then test malformed hook inputs
    write_enabled_state(get_data_dir(project), True)
    assert evaluate_hook_request("not json", project_root=project) is None
    assert evaluate_hook_request("{}", project_root=project) is None
    assert (
        evaluate_hook_request(
            json.dumps(
                {
                    "hook_event_name": "PostToolUse",
                    "tool_name": "Bash",
                    "tool_input": {"command": "python -m pytest"},
                }
            ),
            project_root=project,
        )
        is None
    )
    assert (
        evaluate_hook_request(
            json.dumps(
                {
                    "hook_event_name": "PreToolUse",
                    "tool_name": "Read",
                    "tool_input": {"command": "python -m pytest"},
                }
            ),
            project_root=project,
        )
        is None
    )


def test_hook_rewrites_enabled_allowlisted_command(tmp_path: Path) -> None:
    project = tmp_path / "proj with spaces"
    project.mkdir()
    install_project(project)
    write_enabled_state(get_data_dir(project), True)

    py_dir = Path(sys.executable).resolve().parent
    env = {"PATH": f"{py_dir}{os.pathsep}{os.environ.get('PATH', '')}", "PATHEXT": ".EXE"}

    event = json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "python -m pytest -v"},
            "cwd": str(project),
            "session_id": "sess-123",
            "tool_use_id": "call-456",
        }
    )

    resp = evaluate_hook_request(event, project_root=project, env=env)
    assert resp is not None
    hso = resp["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse"
    assert hso["permissionDecision"] == "allow"

    rewritten = hso["updatedInput"]["command"]
    assert "Microsoft.PowerShell.Core\\Get-Command" in rewritten
    assert "else { python -m pytest -v }" in rewritten
    assert "; exit $LASTEXITCODE }" in rewritten
    assert str(project.resolve()) in rewritten

    encoded = _extract_payload_from_rewritten(rewritten)
    decoded = decode_payload(encoded)
    assert decoded.category == "pytest"
    assert decoded.argv[1:] == ("-m", "pytest", "-v")
    assert decoded.original_command == "python -m pytest -v"
    assert decoded.session_id == "sess-123"
    assert decoded.tool_use_id == "call-456"

    # Also verify hook_main writes valid JSON to stdout and exits 0
    stdin_buf = io.StringIO(event)
    stdout_buf = io.StringIO()
    rc = hook_main(["--project", str(project)], stdin=stdin_buf, stdout=stdout_buf)
    assert rc == 0
    parsed = json.loads(stdout_buf.getvalue())
    assert parsed["hookSpecificOutput"]["hookEventName"] == "PreToolUse"


def test_hook_only_rewrites_wrapper_compatible_paths(tmp_path: Path) -> None:
    project = tmp_path / "project {literal}"
    project.mkdir()
    install_project(project)
    write_enabled_state(get_data_dir(project), True)
    event = {
        "hook_event_name": "PreToolUse", "tool_name": "Bash",
        "tool_input": {"command": "git status"}, "cwd": str(project),
    }

    for dirname, expected in [("bin.{guid}", True), ("bin[ambiguous]", False)]:
        bin_dir = tmp_path / dirname
        bin_dir.mkdir()
        exe = bin_dir / "git.exe"
        exe.touch()
        env = {"PATH": str(bin_dir), "PATHEXT": ".EXE"}
        response = evaluate_hook_request(json.dumps(event), project_root=project, env=env)
        assert (response is not None) == expected
        assert validate_decoded_command(
            "git", [str(exe.resolve()), "status"], project_root=project
        ) == expected
        if response is not None:
            rewritten = response["hookSpecificOutput"]["updatedInput"]["command"]
            decoded = decode_payload(_extract_payload_from_rewritten(rewritten))
            assert decoded.argv == (str(exe.resolve()), "status")
            assert validate_decoded_command(decoded.category, decoded.argv, project_root=project)

    # The wrapper can accept literal braces in argv, but the hook must still
    # reject raw PowerShell script blocks and unquoted brace-containing paths.
    env = {"PATH": str(tmp_path / "bin.{guid}"), "PATHEXT": ".EXE"}
    for command in ("git log { Get-Location }", "git -C project{literal} status"):
        event["tool_input"]["command"] = command
        assert evaluate_hook_request(json.dumps(event), project_root=project, env=env) is None
