"""Run deterministic and fresh-session Codex comparisons on disposable fixtures.

From the TokenWise checkout, run using the project virtual environment:
    python -m benchmarks.evaluate --model gpt-6.2-sol --effort medium --pairs 1

The Codex trials use the signed-in CLI and consume model usage. Only the exact
TokenWise hook hash is trusted for each optimized invocation; no global trust
configuration or permission rules are edited.
"""

from __future__ import annotations

import argparse
import json
import platform
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from benchmarks.fixtures import (COMMANDS, PROMPTS, STRICT_GIT_PROMPT, EXPANDED_COMMANDS,
                                 EXPANDED_PROMPTS, EXPANDED_RETENTION, check_result, create_fixture, copy_benchmark_tokenizer)
from tokenwise.metrics import TIKTOKEN_ENCODING, _ENCODING_SHA256, estimate_tokens_from_bytes, tokenizer_cache_dir
from importlib.metadata import version
from tokenwise.cli import install_project
from tokenwise.hook import evaluate_hook_request
from tokenwise.storage import get_data_dir, list_runs, read_run_streams, write_enabled_state


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def project_env(root: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    # The elevated Windows sandbox uses a separate identity. Scope Git's
    # trusted ownership exception to this self-created benchmark fixture only.
    count = int(env.get("GIT_CONFIG_COUNT", "0"))
    env[f"GIT_CONFIG_KEY_{count}"] = "safe.directory"
    env[f"GIT_CONFIG_VALUE_{count}"] = root.as_posix()
    env["GIT_CONFIG_COUNT"] = str(count + 1)
    return env


def project_trust(root: Path) -> str:
    return "projects={" + json.dumps(str(root)) + '={trust_level="trusted"}}'


def discover_trust(root: Path, discovery_home: Path, env: dict[str, str]) -> str:
    """Ask the installed app-server for the exact test hook's key/hash offline."""
    discovery_home.mkdir(exist_ok=True)
    (discovery_home / "config.toml").write_text(
        "[projects." + json.dumps(str(root)) + ']\ntrust_level = "trusted"\n', encoding="utf-8"
    )
    discovery_env = {**env, "CODEX_HOME": str(discovery_home)}
    proc = subprocess.Popen(
        ["codex", "app-server", "--stdio", "--disable", "plugins"],
        cwd=root, env=discovery_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
    )
    responses: queue.Queue = queue.Queue()

    def read_responses() -> None:
        for line in proc.stdout:
            try:
                responses.put(json.loads(line))
            except json.JSONDecodeError:
                continue

    threading.Thread(target=read_responses, daemon=True).start()

    def send(message: dict) -> None:
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()

    def receive(request_id: int) -> dict:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            result = responses.get(timeout=max(0.1, deadline - time.monotonic()))
            if result.get("id") == request_id:
                if "error" in result:
                    raise RuntimeError(str(result["error"]))
                return result["result"]
        raise TimeoutError("app-server hook discovery timed out")

    try:
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "tokenwise-benchmark", "version": "0.1.0"}, "capabilities": {"experimentalApi": True}}})
        receive(1)
        send({"method": "initialized"})
        send({"id": 2, "method": "hooks/list", "params": {"cwds": [str(root)]}})
        inventory = receive(2)
        hooks = [item for entry in inventory["data"] for item in entry["hooks"]]
        expected = root / ".codex" / "hooks.json"
        matching = [h for h in hooks if h.get("source") == "project" and Path(h["sourcePath"]) == expected]
        if len(hooks) != 1 or len(matching) != 1 or matching[0].get("eventName") != "preToolUse":
            raise RuntimeError("Unexpected hook inventory for isolated benchmark")
        hook = matching[0]
        # The CLI 0.175.0 dotted override parser splits paths on periods.
        # A TOML inline table preserves the complete, literal hook key.
        return "hooks.state={" + json.dumps(hook["key"]) + "={trusted_hash=" + json.dumps(hook["currentHash"]) + "}}"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def capture_runs(root: Path) -> list[dict]:
    return [
        {
            "run_id": r.run_id, "category": r.category, "status": r.status,
            "command": r.command, "exit_code": r.exit_code, "estimator": r.estimator,
            "raw_bytes": r.input_bytes, "emitted_bytes": r.output_bytes,
            "raw_tokens": r.input_tokens, "emitted_tokens": r.output_tokens,
            "saved_tokens": r.saved_tokens, "command_ms": r.command_duration_ms,
            "optimization_ms": r.optimization_duration_ms, "fallback_reason": r.fallback_reason,
        }
        for r in reversed(list_runs(get_data_dir(root)))
    ]


def deterministic_comparison(base: Path, task: str, *, command: str | None = None, label: str | None = None) -> dict:
    label = label or task
    root = base / f"direct-{label}"
    create_fixture(root, task)
    if task == "pytest":
        # A successful verbose suite measures the filter independently of the
        # model's repair. The real task still starts with the deliberate bug.
        (root / "app.py").write_text("def clamp_counter(value):\n    return max(0, value)\n", encoding="utf-8")
    install_project(root, log_scripts=["scripts/demo_logs.py"] if task == "logs" else None)
    copy_benchmark_tokenizer(root)
    write_enabled_state(get_data_dir(root), True)
    env = project_env(root)
    shell = shutil.which("pwsh") or shutil.which("powershell")
    assert shell is not None
    original = command or {**COMMANDS, **EXPANDED_COMMANDS}[task]
    event = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(root), "tool_input": {"command": original}}
    response = evaluate_hook_request(json.dumps(event), project_root=root, env=env)
    if response is None:
        raise RuntimeError(f"No rewrite for {task}")
    rewrite = response["hookSpecificOutput"]["updatedInput"]["command"]
    durations = {}
    exits = {}
    for condition, command in [("native", original + "; exit $LASTEXITCODE"), ("optimized", rewrite)]:
        start = time.perf_counter()
        result = subprocess.run([shell, "-NoProfile", "-Command", command], cwd=root, env=env, capture_output=True, timeout=60)
        durations[condition] = round((time.perf_counter() - start) * 1000, 1)
        exits[condition] = result.returncode
        (base / f"direct-{label}-{condition}.stdout").write_bytes(result.stdout)
        (base / f"direct-{label}-{condition}.stderr").write_bytes(result.stderr)
    records = capture_runs(root)
    if len(records) != 1:
        raise RuntimeError(f"Expected one wrapped run for {task}, got {len(records)}")
    record = records[0]
    raw, raw_err = read_run_streams(get_data_dir(root), record["run_id"])
    emitted, emitted_err = read_run_streams(get_data_dir(root), record["run_id"], optimized=True)
    required = {
        "pytest": [b"62 passed", b"counter compatibility mode"],
        "git": [b"On branch main", b"staged.txt", b"modified.txt", b"new file.txt", b"Changes to be committed", b"Changes not staged for commit", b"Untracked files"],
        "logs": [b"WARNING task queue growing", b"DB_CONN_TIMEOUT", b"storage.db:5432", b"Traceback", b"TimeoutError: database connection timed out"],
        **EXPANDED_RETENTION,
    }[task] if label == task else []
    retention = {line.decode(): line in raw and line in emitted for line in required}
    return {**record, "task": label, "wall_ms": durations, "exit_codes": exits,
            "critical_retention": retention, "stderr_identical": raw_err == emitted_err,
            "raw_passthrough": raw == emitted}


def codex_trial(base: Path, task: str, condition: str, pair: int, model: str, effort: str, *, prompt: str | None = None) -> dict:
    label = f"{task}-{pair}-{condition}"
    root = base / label
    create_fixture(root, task)
    env = project_env(root)
    args = ["codex", "exec", "--json", "--ephemeral", "--disable", "plugins", "-m", model,
            "-c", f'model_reasoning_effort="{effort}"', "-c", 'approval_policy="never"',
            "--sandbox", "workspace-write", "-c", project_trust(root), "-C", str(root)]
    if condition == "optimized":
        install_project(root, log_scripts=["scripts/demo_logs.py"] if task == "logs" else None)
        copy_benchmark_tokenizer(root)
        write_enabled_state(get_data_dir(root), True)
        args.extend(["-c", discover_trust(root, base / "discovery-home", env)])
    prompt = prompt or {**PROMPTS, **EXPANDED_PROMPTS}[task]
    args.append(prompt)
    print(f"Starting {label} ({model}, {effort})", flush=True)
    start = time.perf_counter()
    events, stderr = b"", b""
    try:
        res = subprocess.run(args, cwd=root, env=env, capture_output=True, timeout=240)
        events, stderr = res.stdout, res.stderr
        exit_code = res.returncode
    except subprocess.TimeoutExpired as exc:
        events, stderr = exc.stdout or b"", exc.stderr or b""
        exit_code = None
    elapsed = round(time.perf_counter() - start, 2)
    (base / f"{label}.jsonl").write_bytes(events)
    (base / f"{label}.stderr").write_bytes(stderr)
    usage, answer, tool_calls = None, "", 0
    for line in events.splitlines():
        try:
            e = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if e.get("type") == "turn.completed":
            usage = e.get("usage")
        item = e.get("item", {})
        if e.get("type") == "item.completed":
            if item.get("type") == "agent_message":
                answer = item.get("text", "")
            if item.get("type") == "command_execution":
                tool_calls += 1
    checks = check_result(root, task, answer) if exit_code == 0 and usage is not None else {}
    result = {"task": task, "condition": condition, "pair": pair, "model": model, "effort": effort,
              "exit_code": exit_code, "usage": usage, "wall_seconds": elapsed, "command_calls": tool_calls,
              "correctness": checks, "passed": bool(checks) and all(checks.values()),
              "captured_runs": capture_runs(root), "fixture": str(root), "prompt": prompt, "answer": answer}
    write_json(base / f"{label}.json", result)
    print(f"Finished {label}: exit={exit_code}, correct={result['passed']}, usage={usage}, captured={len(result['captured_runs'])}, seconds={elapsed}", flush=True)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="gpt-6.2-sol")
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--pairs", type=int, default=1)
    parser.add_argument("--deterministic-only", action="store_true")
    parser.add_argument("--strict-git-pair", action="store_true", help="Run a controlled Git-only pair using literal git status")
    parser.add_argument("--expanded", action="store_true", help="Include Git log/diff trials and test-tool output fixtures")
    args = parser.parse_args()
    expected_estimator = f"tiktoken:{TIKTOKEN_ENCODING}"
    if estimate_tokens_from_bytes(b"benchmark preflight", cache_dir=tokenizer_cache_dir(get_data_dir(Path.cwd())))[1] != expected_estimator:
        raise SystemExit("Prepare the project tokenizer first: tokenwise install --prepare-tokenizer")
    def check_estimators(rows):
        if any(row["estimator"] != expected_estimator for row in rows):
            raise SystemExit("Estimator mismatch: saved results must not be aggregated as a comparable benchmark.")
    base = Path("benchmark_results").resolve() / time.strftime("evaluation-%Y%m%d-%H%M%S")
    base.mkdir(parents=True, exist_ok=False)
    cli_version = subprocess.run(["codex", "--version"], capture_output=True, text=True, check=True).stdout.strip()
    write_json(base / "manifest.json", {"codex": cli_version, "python": platform.python_version(),
                                        "model": args.model, "effort": args.effort, "sandbox": "workspace-write",
                                        "approval_policy": "never", "prompts": PROMPTS,
                                        "estimator": expected_estimator, "tiktoken_version": version("tiktoken"), "vocabulary_sha256": _ENCODING_SHA256,
                                        "strict_git_prompt": STRICT_GIT_PROMPT, "pairs": args.pairs,
                                        "expanded": args.expanded, "expanded_prompts": EXPANDED_PROMPTS if args.expanded else {}})
    print("Results directory:", base, flush=True)
    if args.strict_git_pair:
        trials = []
        for condition in ("native", "optimized"):
            trials.append(codex_trial(base, "git", condition, 1, args.model, args.effort, prompt=STRICT_GIT_PROMPT))
            write_json(base / "trials.json", trials)
            check_estimators(trials[-1]["captured_runs"])
        return
    direct = []
    tasks = {**COMMANDS, **EXPANDED_COMMANDS} if args.expanded else COMMANDS
    for task in tasks:
        row = deterministic_comparison(base, task)
        direct.append(row)
        print(f"Direct {task}: {row['raw_tokens']} -> {row['emitted_tokens']} ({row['estimator']}), retention={all(row['critical_retention'].values())}", flush=True)
    write_json(base / "deterministic.json", direct)
    check_estimators(direct)
    if args.expanded:
        from benchmarks.test_tool_outputs import compare_test_tool_outputs

        edge_cases = []
        for task, command, label in [
            ("git_log", "git log --oneline", "git_log_compact"),
            ("git_diff", "git diff --name-only", "git_diff_compact"),
            ("git_diff", "git diff --stat", "git_diff_stat"),
            ("git_log", "git log missing-tokenwise-ref", "git_log_failure"),
        ]:
            row = deterministic_comparison(base, task, command=command, label=label)
            edge_cases.append(row)
            print(f"Direct {label}: {row['raw_tokens']} -> {row['emitted_tokens']}, exit={row['exit_codes']}", flush=True)
        write_json(base / "expanded-edge-cases.json", edge_cases)
        check_estimators(edge_cases)
        fixture_results = compare_test_tool_outputs(base)
        write_json(base / "test-tool-fixtures.json", fixture_results)
        check_estimators(fixture_results["results"])
    trials = []
    if not args.deterministic_only:
        for pair in range(1, args.pairs + 1):
            order = ("native", "optimized") if pair % 2 else ("optimized", "native")
            for task in tasks:
                for condition in order:
                    trials.append(codex_trial(base, task, condition, pair, args.model, args.effort))
                    write_json(base / "trials.json", trials)
                    check_estimators(trials[-1]["captured_runs"])
    print("Completed:", base, flush=True)


if __name__ == "__main__":
    main()
