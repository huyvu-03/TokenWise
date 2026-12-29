"""Command-line interface for TokenWise."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from tokenwise.commands import ps_single_quote
from tokenwise.metrics import prepare_tokenizer, tokenizer_cache_dir, estimate_tokens_from_bytes
from tokenwise.storage import (
    atomic_write_text,
    get_data_dir,
    get_hooks_path,
    get_summary_stats,
    read_config,
    read_enabled_state,
    read_run_streams,
    resolve_project_root,
    validate_run_id,
    write_config,
    write_enabled_state,
)

HOOK_TIMEOUT_SECONDS = 10


def build_hook_command(
    *,
    project_root: Path,
    python_exe: Path | None = None,
    hook_script: Path | None = None,
) -> str:
    """Build the PowerShell PreToolUse hook command for `.codex/hooks.json`."""
    resolved_python = (python_exe or Path(sys.executable)).resolve()
    resolved_hook = (hook_script or (Path(__file__).resolve().parent / "hook.py")).resolve()
    resolved_project = project_root.resolve()
    return (
        f"& {ps_single_quote(str(resolved_python))} {ps_single_quote(str(resolved_hook))} "
        f"--project {ps_single_quote(str(resolved_project))}"
    )


def _is_tokenwise_hook_entry(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    if entry.get("type") != "command":
        return False
    cmd = entry.get("command")
    if not isinstance(cmd, str):
        return False
    normalized = cmd.replace("/", "\\").lower()
    return (
        normalized.startswith("& '")
        and "\\tokenwise\\hook.py' --project '" in normalized
        and normalized.endswith("'")
    )


def is_hook_installed(project_root: Path) -> bool:
    """Return True if `.codex/hooks.json` contains a TokenWise PreToolUse hook."""
    hooks_path = get_hooks_path(project_root)
    if not hooks_path.is_file():
        return False
    try:
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return False
    pre_tool_use = hooks.get("PreToolUse")
    if not isinstance(pre_tool_use, list):
        return False
    for matcher_block in pre_tool_use:
        if not isinstance(matcher_block, dict):
            continue
        inner_hooks = matcher_block.get("hooks")
        if not isinstance(inner_hooks, list):
            continue
        if any(_is_tokenwise_hook_entry(h) for h in inner_hooks):
            return True
    return False


def install_project(
    project_root: Path,
    *,
    python_exe: Path | None = None,
    hook_script: Path | None = None,
    log_scripts: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Install or update TokenWise's project-local hook and data directory."""
    resolved_project = project_root.resolve()
    data_dir = get_data_dir(resolved_project)
    data_dir.mkdir(parents=True, exist_ok=True)
    # Protect runtime records even in target projects with no root .gitignore.
    ignore_path = data_dir / ".gitignore"
    if not ignore_path.exists():
        atomic_write_text(ignore_path, "*\n")

    enabled, state_status = read_enabled_state(data_dir)
    if state_status != "ok":
        write_enabled_state(data_dir, False)
        enabled = False

    if log_scripts is not None:
        write_config(data_dir, log_scripts=list(log_scripts))

    hooks_path = get_hooks_path(resolved_project)
    if hooks_path.exists():
        try:
            raw_text = hooks_path.read_text(encoding="utf-8")
            doc = json.loads(raw_text) if raw_text.strip() else {}
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot parse existing {hooks_path}: {exc}") from exc
        if not isinstance(doc, dict):
            raise ValueError(f"Existing {hooks_path} must contain a JSON object.")
    else:
        doc = {}

    hooks_obj = doc.get("hooks")
    if hooks_obj is None:
        hooks_obj = {}
        doc["hooks"] = hooks_obj
    elif not isinstance(hooks_obj, dict):
        raise ValueError(f"Existing {hooks_path} has non-object 'hooks' field.")

    pre_tool_use = hooks_obj.get("PreToolUse")
    if pre_tool_use is None:
        pre_tool_use = []
        hooks_obj["PreToolUse"] = pre_tool_use
    elif not isinstance(pre_tool_use, list):
        raise ValueError(f"Existing {hooks_path} has non-list 'hooks.PreToolUse' field.")

    hook_command = build_hook_command(
        project_root=resolved_project,
        python_exe=python_exe,
        hook_script=hook_script,
    )
    new_entry = {
        "type": "command",
        "command": hook_command,
        "timeout": HOOK_TIMEOUT_SECONDS,
    }

    updated_existing = False
    for matcher_block in pre_tool_use:
        if not isinstance(matcher_block, dict):
            continue
        inner_hooks = matcher_block.get("hooks")
        if not isinstance(inner_hooks, list):
            continue
        for idx, existing in enumerate(inner_hooks):
            if _is_tokenwise_hook_entry(existing):
                if matcher_block.get("matcher") == "^Bash$" or len(inner_hooks) == 1:
                    inner_hooks[idx] = new_entry
                    matcher_block["matcher"] = "^Bash$"
                else:
                    # Changing a group's matcher also changes unrelated hooks.
                    # A legacy registration with a different matcher needs its own group.
                    inner_hooks.pop(idx)
                    pre_tool_use.append({"matcher": "^Bash$", "hooks": [new_entry]})
                updated_existing = True
                break
        if updated_existing:
            break

    if not updated_existing:
        pre_tool_use.append(
            {
                "matcher": "^Bash$",
                "hooks": [new_entry],
            }
        )

    atomic_write_text(hooks_path, json.dumps(doc, indent=2) + "\n")

    return {
        "project_root": resolved_project,
        "hooks_path": hooks_path,
        "data_dir": data_dir,
        "enabled": enabled,
        "updated": updated_existing,
        "hook_command": hook_command,
    }


def uninstall_project(project_root: Path) -> dict[str, Any]:
    """Remove only TokenWise's hook registration while preserving other hooks and saved data."""
    resolved_project = project_root.resolve()
    hooks_path = get_hooks_path(resolved_project)
    if not hooks_path.exists():
        return {"project_root": resolved_project, "hooks_path": hooks_path, "removed": False}

    try:
        raw_text = hooks_path.read_text(encoding="utf-8")
        doc = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot parse existing {hooks_path}: {exc}") from exc

    if not isinstance(doc, dict):
        raise ValueError(f"Existing {hooks_path} must contain a JSON object.")

    hooks_obj = doc.get("hooks")
    if not isinstance(hooks_obj, dict):
        return {"project_root": resolved_project, "hooks_path": hooks_path, "removed": False}

    pre_tool_use = hooks_obj.get("PreToolUse")
    if not isinstance(pre_tool_use, list):
        return {"project_root": resolved_project, "hooks_path": hooks_path, "removed": False}

    removed = False
    new_pre_tool_use: list[Any] = []
    for matcher_block in pre_tool_use:
        if not isinstance(matcher_block, dict):
            new_pre_tool_use.append(matcher_block)
            continue
        inner_hooks = matcher_block.get("hooks")
        if not isinstance(inner_hooks, list):
            new_pre_tool_use.append(matcher_block)
            continue
        filtered = [h for h in inner_hooks if not _is_tokenwise_hook_entry(h)]
        if len(filtered) != len(inner_hooks):
            removed = True
            if filtered:
                updated_block = dict(matcher_block)
                updated_block["hooks"] = filtered
                new_pre_tool_use.append(updated_block)
        else:
            new_pre_tool_use.append(matcher_block)

    if not removed:
        return {"project_root": resolved_project, "hooks_path": hooks_path, "removed": False}

    if new_pre_tool_use:
        hooks_obj["PreToolUse"] = new_pre_tool_use
    else:
        hooks_obj.pop("PreToolUse", None)

    if not hooks_obj:
        doc.pop("hooks", None)

    if not doc:
        hooks_path.unlink(missing_ok=True)
    else:
        atomic_write_text(hooks_path, json.dumps(doc, indent=2) + "\n")

    return {"project_root": resolved_project, "hooks_path": hooks_path, "removed": True}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tokenwise",
        description="TokenWise - lightweight context-optimization middleware for Codex CLI.",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_install = sub.add_parser("install", help="Install project-local Codex PreToolUse hook")
    p_install.add_argument("--project", default=None, help="Target project root directory")
    p_install.add_argument("--prepare-tokenizer", action="store_true", help="Prepare the persistent optional tokenizer cache (may download vocabulary at setup)")
    p_install.add_argument(
        "--log-script",
        action="append",
        default=None,
        help="Configure a finite Python log script relative to the project root (repeatable)",
    )

    p_uninstall = sub.add_parser("uninstall", help="Remove TokenWise hook registration")
    p_uninstall.add_argument("--project", default=None, help="Target project root directory")

    p_enable = sub.add_parser("enable", help="Enable live TokenWise optimization")
    p_enable.add_argument("--project", default=None, help="Target project root directory")

    p_disable = sub.add_parser("disable", help="Disable live TokenWise optimization")
    p_disable.add_argument("--project", default=None, help="Target project root directory")

    p_status = sub.add_parser("status", help="Show TokenWise installation and runtime status")
    p_status.add_argument("--project", default=None, help="Target project root directory")

    p_show = sub.add_parser("show", help="Recover raw or optimized output for a recorded run")
    p_show.add_argument("run_id", help="Recorded TokenWise run ID")
    p_show.add_argument(
        "--optimized",
        action="store_true",
        help="Display the actual emitted (optimized) stdout instead of raw output",
    )
    p_show.add_argument("--project", default=None, help="Target project root directory")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.subcommand == "install":
        project_root = resolve_project_root(args.project, for_install=True)
        try:
            result = install_project(project_root, log_scripts=args.log_script)
        except ValueError as exc:
            sys.stderr.write(f"Error: {exc}\n")
            return 1
        action = "Updated" if result["updated"] else "Installed"
        state_label = "enabled" if result["enabled"] else "disabled"
        print(f"{action} TokenWise hook in {result['hooks_path']}")
        print(f"Data directory: {result['data_dir']}")
        print(f"Optimization state: {state_label}")
        if args.prepare_tokenizer:
            try:
                prepare_tokenizer(tokenizer_cache_dir(result["data_dir"]))
                print("Tokenizer cache prepared.")
            except Exception as exc:
                print(f"Tokenizer preparation unavailable ({type(exc).__name__}); using byte estimate if needed.", file=sys.stderr)
        print("Next steps:")
        print("  1. Start Codex in this project and review/trust the PreToolUse hook.")
        if not result["enabled"]:
            print("  2. Run `tokenwise enable` when ready to activate optimization.")
        return 0

    project_root = resolve_project_root(args.project)
    data_dir = get_data_dir(project_root)

    if args.subcommand == "uninstall":
        try:
            result = uninstall_project(project_root)
        except ValueError as exc:
            sys.stderr.write(f"Error: {exc}\n")
            return 1
        if result["removed"]:
            print(f"Removed TokenWise hook from {result['hooks_path']}")
            print(f"Saved data in {data_dir} was preserved.")
        else:
            print(f"No TokenWise hook found in {result['hooks_path']}")
        return 0

    if args.subcommand == "enable":
        write_enabled_state(data_dir, True)
        print(f"TokenWise enabled for {project_root}")
        if not is_hook_installed(project_root):
            print(
                f"Warning: TokenWise hook is not installed in {get_hooks_path(project_root)}. "
                "Run `tokenwise install` first."
            )
        return 0

    if args.subcommand == "disable":
        write_enabled_state(data_dir, False)
        print(f"TokenWise disabled for {project_root}")
        return 0

    if args.subcommand == "status":
        installed = is_hook_installed(project_root)
        enabled, state_status = read_enabled_state(data_dir)
        config = read_config(data_dir)
        print(f"Project root:  {project_root}")
        print(f"Hook status:   {'installed' if installed else 'not installed'} ({get_hooks_path(project_root)})")
        if state_status == "ok":
            state_desc = "enabled" if enabled else "disabled"
        elif state_status == "missing":
            state_desc = "disabled (state.json missing)"
        else:
            state_desc = "disabled (state.json invalid)"
        print(f"Optimization:  {state_desc}")
        print(f"Data dir:      {data_dir}")
        print(f"Estimator:     {estimate_tokens_from_bytes(b'', cache_dir=tokenizer_cache_dir(data_dir))[1]}")
        scripts = config.get("log_scripts", [])
        print(f"Log scripts:   {', '.join(scripts) if scripts else '(none configured)'}")
        try:
            stats = get_summary_stats(data_dir)
        except Exception as exc:
            print(f"Telemetry:     unavailable ({exc})")
        else:
            if stats is None or stats.total_runs == 0:
                print("Telemetry:     no runs recorded yet")
            else:
                estimators = ", ".join(stats.estimators) if stats.estimators else "unknown"
                print(
                    f"Recorded runs: {stats.total_runs} "
                    f"(optimized: {stats.optimized_runs}, "
                    f"passthrough: {stats.passthrough_runs}, "
                    f"fallback: {stats.fallback_runs})"
                )
                print(
                    f"Est. tokens:   {stats.total_input_tokens} -> {stats.total_output_tokens} "
                    f"(saved {stats.total_saved_tokens}, {stats.weighted_savings_pct:.1f}% weighted; "
                    f"estimator: {estimators})"
                )
        return 0

    if args.subcommand == "show":
        try:
            safe_id = validate_run_id(args.run_id)
            stdout_bytes, stderr_bytes = read_run_streams(
                data_dir, safe_id, optimized=bool(args.optimized)
            )
        except ValueError as exc:
            sys.stderr.write(f"Error: {exc}\n")
            return 1
        except FileNotFoundError:
            sys.stderr.write(f"Error: saved output for run '{args.run_id}' was not found in {data_dir}.\n")
            return 1
        except OSError as exc:
            sys.stderr.write(f"Error reading saved output for run '{args.run_id}': {exc}\n")
            return 1

        if stdout_bytes:
            out_buf = getattr(sys.stdout, "buffer", None)
            if out_buf is not None:
                out_buf.write(stdout_bytes)
                out_buf.flush()
            else:
                sys.stdout.write(stdout_bytes.decode("utf-8", errors="replace"))
                sys.stdout.flush()
        if stderr_bytes:
            err_buf = getattr(sys.stderr, "buffer", None)
            if err_buf is not None:
                err_buf.write(stderr_bytes)
                err_buf.flush()
            else:
                sys.stderr.write(stderr_bytes.decode("utf-8", errors="replace"))
                sys.stderr.flush()
        return 0

    return 2
