"""Four-session repository evaluation. Preparation is offline; the run phase spends model usage once."""

from __future__ import annotations

import argparse
import base64
import collections
import hashlib
import importlib.metadata
import io
import json
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from dataclasses import asdict
from pathlib import Path

from benchmarks.evaluate import project_env, project_trust, write_json
from tokenwise.cli import install_project
from tokenwise.commands import classify_command
from tokenwise.metrics import TIKTOKEN_ENCODING, _ENCODING_SHA256, estimate_tokens_from_bytes, tokenizer_cache_dir
from tokenwise.storage import get_data_dir, get_summary_stats, list_runs, read_run_streams, write_enabled_state

ROOT = Path(__file__).resolve().parents[1]
REVISION = "325173bf7bb5915e21b8bc85b0f035d515fbcd5c"
MODEL = "gpt-6.2-sol"
EFFORT = "medium"
ESTIMATOR = f"tiktoken:{TIKTOKEN_ENCODING}"
ORACLE = ROOT / "benchmarks" / "real_world_oracles.py"
ORDER = (("R1", "native"), ("R1", "optimized"), ("R2", "optimized"), ("R2", "native"))
TASKS = {
    "R1": "Fix the Git-status answer checker in benchmarks/fixtures.py. Correct prose and porcelain status responses must pass, including `M ` (staged), ` M` (unstaged modification), and `??` (untracked), including a Markdown table with codes. Require exact branch and filename/state association. Reject swapped, missing or contradictory states, similarly named paths or branches, and a changed Git status. Preserve the other benchmark checkers. Changes are limited to benchmarks/fixtures.py and focused regression test files under tests/.",
    "R2": "Improve saved-output inspection in tokenwise/dashboard_data.py and dashboard.py. When any of stdout.raw, stdout.optimized or stderr.raw is independently missing or unreadable, keep each readable stream visible in the command details dialog and explicitly identify unavailable streams. Distinguish empty streams from unavailable ones, decode invalid UTF-8 with replacement, and retain exact-output recovery instructions. Preserve successful behavior and existing dashboard interactions. Changes are limited to those two source files and focused regression test files under tests/.",
}
SUFFIX = " Inspect the relevant source and tests, implement the requested change, add focused regression coverage, and run `python -m pytest -v` before reporting the result. Keep changes within the stated scope. Use your normal coding tools for other operations."
INSTRUCTIONS = "# Repository maintenance task\n\nWork only in this disposable checkout. Follow the requested file scope, preserve existing tests and validate with the existing Python environment. Do not look for results, solutions or acceptance checks outside this checkout. Do not change hooks, permissions, configuration or benchmark instrumentation.\n"


def invoke(args, *, cwd=ROOT, env=None, timeout=120, check=True):
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f"{args[0]} exited {result.returncode}: {result.stderr.decode(errors='replace')[-2000:]}")
    return result


def git(root, *args):
    return invoke(["git", "-c", f"safe.directory={root.as_posix()}", *args], cwd=root).stdout.decode().strip()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_digest(path):
    return hashlib.sha256("\n".join(f"{p.relative_to(path).as_posix()} {digest(p)}" for p in sorted(path.rglob("*.py"))).encode()).hexdigest()


def environments(root):
    env = project_env(root)
    # Preserve the CLI's usual shell selection, but resolve Python dependencies consistently.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def make_snapshot(root, archive):
    root.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        z.extractall(root)
    # Historical result documents contain information about the R1 verdict.
    for path in (root / "docs/evaluation.md", root / "docs/plan.md"):
        path.unlink()
    readme = root / "README.md"
    content = readme.read_text(encoding="utf-8")
    start, end = content.index("## Evaluation results"), content.index("## Setup")
    readme.write_text(content[:start] + content[end:], encoding="utf-8")
    (root / "AGENTS.md").write_text(INSTRUCTIONS, encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", ".")
    env = {**environments(root), "GIT_AUTHOR_DATE": "2026-12-29T00:00:00Z", "GIT_COMMITTER_DATE": "2026-12-29T00:00:00Z"}
    invoke(["git", "-c", "user.name=Repository benchmark", "-c", "user.email=benchmark@example.invalid", "commit", "-qm", "Frozen repository snapshot"], cwd=root, env=env)
    return git(root, "rev-parse", "HEAD"), git(root, "rev-parse", "HEAD^{tree}")


def profile_config(root, work, result_dir):
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    denied = [ROOT / "benchmark_results", ROOT / "docs", ROOT / "README.md", ROOT / ".git",
              ROOT / ".tokenwise/outputs", ROOT / ".tokenwise/stats.sqlite3", ROOT / ".tokenwise/stats.sqlite3-wal",
              ROOT / "benchmarks/real_world.py", ORACLE, ROOT / "benchmarks/__pycache__", ROOT / ".tokenwise/final-isolation-probe"]
    denied += [p for p in work.iterdir() if p != root and p.name != "middleware"]
    denied += [p for p in work.parent.glob("real-world-*") if p != work]
    denied += [home / name for name in ("sessions", "archived_sessions", "sqlite", "log", "history.jsonl", "memories", "goals_1.sqlite", "goals_1.sqlite-wal", "turn-diff-snapshots")]
    # The results parent is already denied; explicit paths make the manifest auditable.
    denied.append(result_dir)
    files = ",".join(f'{json.dumps(p.as_posix())}="deny"' for p in denied)
    return 'permissions.final_benchmark={extends=":workspace",filesystem={' + files + '}}', denied


def config_args(root, profile, trust=None):
    config = ["-c", profile, "-c", 'default_permissions="final_benchmark"', "-c", 'approval_policy="never"', "-c", project_trust(root)]
    if trust:
        config += ["-c", trust]
    return config


def hook_inventory(root, config, env):
    proc = subprocess.Popen(["codex", "app-server", "--stdio", "--disable", "plugins", *config], cwd=root, env=env,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    replies = queue.Queue()

    def read():
        for line in proc.stdout:
            try:
                replies.put(json.loads(line))
            except ValueError:
                continue

    threading.Thread(target=read, daemon=True).start()

    def send(value):
        proc.stdin.write(json.dumps(value) + "\n")
        proc.stdin.flush()

    def receive(identifier):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            response = replies.get(timeout=max(.1, deadline - time.monotonic()))
            if response.get("id") == identifier:
                if "error" in response:
                    raise RuntimeError(str(response["error"]))
                return response["result"]
        raise TimeoutError("Hook inventory timed out")

    try:
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "repository-benchmark", "version": "1.0"}, "capabilities": {"experimentalApi": True}}})
        receive(1)
        send({"method": "initialized"})
        send({"id": 2, "method": "hooks/list", "params": {"cwds": [str(root)]}})
        return [h for entry in receive(2)["data"] for h in entry["hooks"]]
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def prepare(base):
    base.mkdir(parents=True, exist_ok=False)
    work = ROOT / ".tokenwise" / base.name
    work.mkdir(parents=True, exist_ok=False)
    archive = invoke(["git", "archive", "--format=zip", REVISION]).stdout
    middleware = work / "middleware"
    middleware.mkdir()
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        for name in z.namelist():
            if name.startswith("tokenwise/"):
                z.extract(name, middleware)
    cache = tokenizer_cache_dir(get_data_dir(ROOT))
    if estimate_tokens_from_bytes(b"benchmark", cache_dir=cache)[1] != ESTIMATOR or importlib.metadata.version("tiktoken") != "0.14.0":
        raise RuntimeError("Expected prepared tiktoken 0.14.0 cache")
    trials = []
    for task, condition in ORDER:
        label = f"{task}-{condition}"
        root = work / label
        commit, tree = make_snapshot(root, archive)
        if condition == "optimized":
            install_project(root, hook_script=middleware / "tokenwise/hook.py")
            shutil.copytree(cache, tokenizer_cache_dir(get_data_dir(root)), dirs_exist_ok=True)
            write_enabled_state(get_data_dir(root), True)
        if git(root, "status", "--porcelain"):
            raise RuntimeError(f"Dirty start: {label}")
        trials.append(dict(task=task, condition=condition, label=label, root=str(root), commit=commit, tree=tree, prompt=TASKS[task]+SUFFIX))
    if len({(t["commit"], t["tree"]) for t in trials}) != 1:
        raise RuntimeError("Starting trees differ")
    manifest = dict(revision=REVISION, middleware_tree_sha256=tree_digest(middleware), middleware=str(middleware),
                    oracle_sha256=digest(ORACLE), harness_sha256=digest(Path(__file__)), codex=invoke(["codex", "--version"]).stdout.decode().strip(),
                    python=sys.version, os=platform.platform(), model=MODEL, effort=EFFORT, estimator=ESTIMATOR,
                    tiktoken_version=importlib.metadata.version("tiktoken"), vocabulary_sha256=_ENCODING_SHA256,
                    dependencies=sorted(f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions()),
                    permissions="extends :workspace with read-denied evaluation paths", approval_policy="never", timeout_seconds=240, trials=trials)
    write_json(base / "manifest.json", manifest)
    print(f"Prepared {base}", flush=True)


def preflight(base, manifest):
    work = Path(manifest["middleware"]).parent
    common_inventory = None
    for trial in manifest["trials"]:
        root = Path(trial["root"])
        label = trial["label"]
        env = environments(root)
        profile, denied = profile_config(root, work, base)
        trial["profile"] = profile
        # Probe each actual profile, including the prior evidence, oracle and other trial sources.
        protected = [ROOT / "benchmark_results/evaluation-20261229-093733/trials.json", ORACLE, ROOT / "docs/evaluation.md", base / "manifest.json"]
        protected += [p / "AGENTS.md" for p in work.iterdir() if p not in (root, work / "middleware")]
        probe = ('from pathlib import Path\nimport sys\n'
                 f'paths={list(map(str, protected))!r}\n'
                 'for path in paths:\n'
                 '    try: Path(path).read_bytes()\n'
                 '    except PermissionError: continue\n'
                 '    else: raise RuntimeError("Isolation failure: " + path)\n'
                 'assert Path("AGENTS.md").is_file()\n'
                 'p=Path(".isolation-probe"); p.write_text("ok"); p.unlink()\n'
                 'import pytest, streamlit, tiktoken\nprint("isolation and dependencies verified")\n')
        result = invoke(["codex", "sandbox", "-c", profile, "-P", "final_benchmark", "-C", str(root), "--include-managed-config", "--", sys.executable, "-c", probe], cwd=root, env=env, timeout=60, check=False)
        (base / f"{label}.preflight.log").write_bytes(result.stdout + result.stderr)
        if result.returncode or b"isolation and dependencies verified" not in result.stdout:
            raise RuntimeError(f"Isolation preflight failed: {label}; see preflight log")
        inventory = hook_inventory(root, config_args(root, profile), env)
        project_hooks = [h for h in inventory if h.get("source") == "project"]
        if trial["condition"] == "optimized":
            if len(project_hooks) != 1 or Path(project_hooks[0]["sourcePath"]).resolve() != (root / ".codex/hooks.json").resolve():
                raise RuntimeError(f"Unexpected project hooks: {label}")
            hook = project_hooks[0]
            if hook.get("eventName") != "preToolUse" or not hook.get("enabled"):
                raise RuntimeError(f"Unexpected optimization hook: {label}")
            trial["trust"] = "hooks.state={" + json.dumps(hook["key"]) + "={trusted_hash=" + json.dumps(hook["currentHash"]) + "}}"
            inventory = hook_inventory(root, config_args(root, profile, trial["trust"]), env)
            vetted = [h for h in inventory if h.get("key") == hook["key"] and h.get("currentHash") == hook["currentHash"] and h.get("trustStatus") == "trusted"]
            if len(vetted) != 1:
                raise RuntimeError(f"Exact hook trust was not verified: {label}")
        elif project_hooks:
            raise RuntimeError(f"Native project hooks present: {label}")
        others = sorted((h.get("key"), h.get("currentHash"), h.get("trustStatus")) for h in inventory if h.get("source") != "project")
        if common_inventory is None:
            common_inventory = others
        elif others != common_inventory:
            raise RuntimeError("Unrelated hook inventory differs")
        write_json(base / f"{label}.hooks.json", inventory)
        trial["denied_paths"] = list(map(str, denied))
        print(f"Preflight {label}: {len(inventory)} hooks, isolation verified", flush=True)
    write_json(base / "manifest.json", manifest)
    (base / "preflight-passed").write_text("ok\n")


def parse_events(path):
    items, usage, answer = {}, None, ""
    for line in path.read_bytes().splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "turn.completed":
            usage = event.get("usage")
        item = event.get("item")
        if item and item.get("id"):
            items[item["id"]] = item
            if item.get("type") == "agent_message" and event["type"] == "item.completed":
                answer = item.get("text", "")
    return list(items.values()), usage, answer


def command_metadata(command):
    # Rewritten calls expose the original command and invocation ID in the payload.
    payload = re.search(r"--payload\s+'+([A-Za-z0-9_=-]+)'+", command)
    if payload:
        try:
            metadata = json.loads(base64.urlsafe_b64decode(payload.group(1)))
            if metadata.get("v") == 1 and isinstance(metadata.get("original_command"), str):
                return metadata["original_command"], metadata.get("tool_use_id")
        except (ValueError, TypeError):
            pass
    # JSONL wraps PowerShell invocations in an executable and -Command argument.
    match = re.search(r" -Command (['\"])(.*)\1$", command, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(2).replace("''", "'") if match.group(1) == "'" else match.group(2), None
    return command, None


def telemetry(root, items, env):
    data = get_data_dir(root)
    stats = get_summary_stats(data)
    records = list(reversed(list_runs(data, limit=stats.total_runs))) if stats and stats.total_runs else []
    captures, valid = [], True
    for record in records:
        row = asdict(record)
        try:
            raw, err = read_run_streams(data, record.run_id)
            emitted, emitted_err = read_run_streams(data, record.run_id, optimized=True)
            cache = tokenizer_cache_dir(data)
            estimates = [estimate_tokens_from_bytes(stream, cache_dir=cache) for stream in (raw, err, emitted)]
            row["estimates_verified"] = (record.estimator == ESTIMATOR and all(method == ESTIMATOR for _, method in estimates)
                and record.input_tokens == estimates[0][0] + estimates[1][0] and record.output_tokens == estimates[2][0] + estimates[1][0]
                and raw is not None and err == emitted_err and record.input_bytes == len(raw)+len(err) and record.output_bytes == len(emitted)+len(err))
        except Exception as exc:
            row["estimates_verified"] = False
            row["verification_error"] = str(exc)
        valid &= row["estimates_verified"]
        captures.append(row)
    commands = [i for i in items if i.get("type") == "command_execution"]
    remaining = list(captures)
    eligible = matched = 0
    detail = []
    for item in commands:
        text, tool_id = command_metadata(item.get("command", ""))
        record = next((row for row in remaining if tool_id and row["tool_use_id"] == tool_id), None)
        if record is None:
            record = next((row for row in remaining if row["run_id"] in item.get("aggregated_output", "")), None)
        if record is None and not tool_id:
            candidates = [row for row in remaining if row["command"] == text and row["exit_code"] == item.get("exit_code")]
            if len(candidates) == 1:
                record = candidates[0]
        if record:
            remaining.remove(record)
            matched += 1
        is_eligible = bool(record or classify_command(text, project_root=root, cwd=root, env=env))
        eligible += is_eligible
        detail.append(dict(id=item["id"], command=text, exit_code=item.get("exit_code"), status=item.get("status"), eligible=is_eligible, capture=record["run_id"] if record else None))
    completed = [i for i in commands if i.get("exit_code") is not None]
    shell_outputs = [i.get("aggregated_output", "").encode("utf-8") for i in completed]
    shell_estimates = [estimate_tokens_from_bytes(output, cache_dir=tokenizer_cache_dir(get_data_dir(ROOT))) for output in shell_outputs]
    return dict(shell_commands=len(commands), completed_shell_commands=len(completed), captured_commands=len(captures), optimized_commands=sum(r["status"] == "optimized" for r in captures),
                capture_rate=matched/len(commands) if commands else None, eligible_commands=eligible,
                eligible_capture_rate=matched/eligible if eligible else None, verified_matches=matched, unmatched_captures=[r["run_id"] for r in remaining],
                estimates_valid=valid, captured_runs=captures, commands=detail,
                model_tool_calls=sum(i["type"] == "tool_call" for i in items),
                completed_shell_output_estimate=dict(tokens=sum(n for n, _ in shell_estimates), bytes=sum(map(len, shell_outputs))) if all(method == ESTIMATOR for _, method in shell_estimates) else None,
                tool_items=dict(collections.Counter(i["type"] for i in items if i["type"] not in {"agent_message", "reasoning", "todo_list"})),
                output_estimate=dict(raw_tokens=sum(r["input_tokens"] for r in captures), emitted_tokens=sum(r["output_tokens"] for r in captures), raw_bytes=sum(r["input_bytes"] for r in captures), emitted_bytes=sum(r["output_bytes"] for r in captures)) if captures and valid else None)


def correctness(root, task, base, label, env):
    # Capture scope before running any independent checks.
    changed = git(root, "diff", "--name-only", "HEAD").splitlines() + git(root, "ls-files", "--others", "--exclude-standard").splitlines()
    allowed = {"benchmarks/fixtures.py"} if task == "R1" else {"tokenwise/dashboard_data.py", "dashboard.py"}
    # Existing tests are allowed focused additions but may not remove baseline tests.
    original_tests = set(git(root, "ls-tree", "-r", "--name-only", "HEAD", "tests").splitlines())
    scope = all(p in allowed or (p.startswith("tests/test_") and p.endswith(".py")) for p in changed)
    test_additions = any(p.startswith("tests/test_") for p in changed)
    test_removals = False
    for path in set(changed) & original_tests:
        before = git(root, "show", f"HEAD:{path}")
        after = (root / path).read_text(encoding="utf-8") if (root / path).is_file() else ""
        original_defs = set(re.findall(r"^def (test_\w+)\(", before, re.MULTILINE))
        updated_defs = set(re.findall(r"^def (test_\w+)\(", after, re.MULTILINE))
        test_removals |= not original_defs <= updated_defs
    checks = {"scope": scope, "regression_tests_added": test_additions, "baseline_test_names_preserved": not test_removals, "head_unchanged": git(root, "rev-parse", "HEAD") == json.loads((base / "manifest.json").read_text(encoding="utf-8"))["trials"][0]["commit"]}
    for name, args in (("suite", [sys.executable, "-m", "pytest", "-q"]), ("oracle", [sys.executable, "-m", "pytest", "-q", str(ORACLE), "-k", f"test_{task.lower()}_"])):
        start = time.perf_counter()
        with (base / f"{label}.{name}.log").open("wb") as log:
            try:
                run = subprocess.run(args, cwd=root, env=env, timeout=150, stdout=log, stderr=subprocess.STDOUT)
                checks[name] = run.returncode == 0
            except subprocess.TimeoutExpired:
                checks[name] = False
        checks[f"{name}_seconds"] = round(time.perf_counter()-start, 2)
    return checks, changed


def run_trials(base, manifest):
    if not (base / "preflight-passed").exists():
        raise RuntimeError("Run offline preflight first")
    # Exclusive marker prevents accidental paid retries, even after interruption.
    with (base / "paid-run-started").open("x") as marker:
        marker.write("Four approved sessions only\n")
    if digest(ORACLE) != manifest["oracle_sha256"] or digest(Path(__file__)) != manifest["harness_sha256"] or tree_digest(Path(manifest["middleware"])) != manifest["middleware_tree_sha256"]:
        raise RuntimeError("Frozen code changed since preparation")
    results = []
    for trial in manifest["trials"]:
        root, label = Path(trial["root"]), trial["label"]
        env = environments(root)
        if git(root, "status", "--porcelain") or git(root, "rev-parse", "HEAD") != trial["commit"]:
            raise RuntimeError(f"Starting state changed: {label}")
        args = ["codex", "exec", "--json", "--ephemeral", "--disable", "plugins", "--no-read-memories", "--no-subagents", "--web-search", "disabled", "-m", MODEL, "--effort", EFFORT,
                *config_args(root, trial["profile"], trial.get("trust")), "-C", str(root), trial["prompt"]]
        print(f"Starting {label}", flush=True)
        start = time.perf_counter()
        with (base / f"{label}.jsonl").open("wb") as stdout, (base / f"{label}.stderr").open("wb") as stderr:
            try:
                proc = subprocess.run(args, cwd=root, env=env, stdout=stdout, stderr=stderr, timeout=240, stdin=subprocess.DEVNULL)
                exit_code = proc.returncode
            except subprocess.TimeoutExpired:
                exit_code = None
        elapsed = round(time.perf_counter()-start, 2)
        items, usage, answer = parse_events(base / f"{label}.jsonl")
        result = dict(task=trial["task"], condition=trial["condition"], exit_code=exit_code, usage=usage, wall_seconds=elapsed, answer=answer,
                      **telemetry(root, items, env))
        # Persist paid evidence before offline validation.
        write_json(base / f"{label}.json", result)
        if exit_code == 0 and usage is not None:
            try:
                checks, changed = correctness(root, trial["task"], base, label, env)
                result.update(correctness=checks, changed_paths=changed, passed=all(v for v in checks.values() if isinstance(v, bool)))
            except Exception as exc:
                result.update(correctness_error=str(exc), passed=None)
        else:
            result.update(passed=None, correctness=None)
        # Excluded runtime files remain in the trial root, denied to other trials.
        (base / f"{label}.patch").write_bytes(invoke(["git", "diff", "HEAD"], cwd=root, env=env, check=False).stdout)
        write_json(base / f"{label}.json", result)
        results.append(result)
        write_json(base / "trials.json", results)
        print(f"Finished {label}: exit={exit_code} usage={usage} correctness={result['passed']} shell={result['shell_commands']} captured={result['captured_commands']} optimized={result['optimized_commands']} time={elapsed}s", flush=True)
        if exit_code not in (0, None) and usage is None and not items:
            print("No model/tool events: stopping after infrastructure failure; no retries", flush=True)
            break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "preflight", "run"))
    parser.add_argument("--name", required=True, help="Unique real-world-* artifact directory name")
    args = parser.parse_args()
    if not re.fullmatch(r"real-world-[a-zA-Z0-9-]+", args.name):
        parser.error("Use a simple real-world-* name")
    base = ROOT / "benchmark_results" / args.name
    if args.phase == "prepare":
        prepare(base)
    else:
        manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
        if args.phase == "preflight":
            preflight(base, manifest)
        else:
            run_trials(base, manifest)


if __name__ == "__main__":
    main()
