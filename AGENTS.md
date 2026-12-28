# TokenWise — shared agent instructions

## Objective

Deliver a functional, local Codex CLI context-optimization MVP in three days. The architecture was approved on 2026-12-28. TokenWise independently implements deterministic command-aware filtering using a `PreToolUse` hook and a Python wrapper, with SQLite telemetry, local output files and a Streamlit dashboard.

## Read before working

- [Research](docs/research.md) contains verified capabilities, reference projects and remaining feasibility risks.
- [Implementation plan](docs/plan.md) defines scope, interfaces, milestones, prerequisites and acceptance criteria. Follow its milestone order.
- [Evaluation](docs/evaluation.md) defines the benchmark and metrics.

## Agent handoff

Only one agent changes the repository at a time.

| Agent | Responsibilities |
| --- | --- |
| Codex (GPT-6.2) | Research, architecture, planning, independent review, integration testing, critical debugging and final evaluation |
| OpenCode (Gemini 4 Neon) | Review the approved plan, implement milestones M0–M4, run unit tests and document usage |

OpenCode starts with M0, the Windows wrapper and storage smoke test. It must pass before implementation of M1 begins. If blocked, record the exact failing command, sandbox mode, observed error and attempted fixes in the milestone log in `docs/plan.md`, then hand back to Codex for diagnosis. Preserve the user's existing security settings.

After each milestone, update its status in `docs/plan.md`, including changed areas, test commands, results and any decisions or known issues. Keep the README aligned with commands that actually work. Review the current Git status before making changes, preserve existing work, and avoid committing runtime data or credentials.

## Engineering constraints

- Keep the core small, readable and deterministic. Prefer Python standard library modules and pure filter functions. Avoid additional LLM calls, background services for the core and cross-platform abstractions unnecessary for Windows PowerShell.
- Keep the initial command allowlist narrow. Validate arguments at both hook and wrapper boundaries. Execute an argument list with `shell=False`; pass unsupported shell syntax through to Codex.
- The hook only decides whether to rewrite. The wrapper executes the original supported command once under the normal Codex execution path. Preserve its working directory, environment, stderr and exit code. Keep native permission enforcement and sandbox settings in place; never add a blanket approval rule for the wrapper.
- On uncertainty or failure, prefer original output. Nonzero exits always receive raw output in the MVP. Save raw bytes before emitting any optimized result. Telemetry, storage or filter failures must never cause a second execution or replace the child's exit code.
- The dashboard runs as an independent local process. The wrapper must work with the dashboard stopped or unavailable. Use a shared data directory for communication.
- Keep stored output local. Do not expose a dashboard beyond loopback, commit runtime data, or collect credentials. Preserve existing hook definitions and require Codex's normal hook review and trust flow.
- Report estimated tool-output reductions separately from actual model input usage. Label missing telemetry as unavailable.

## Validation

Use `python -m pytest` for unit tests. Run the milestone-specific tests in `docs/plan.md` before marking work complete. Real CLI integration is required for M0 and M5. Benchmark with identical model, reasoning effort, prompts and starting repository state as specified in `docs/evaluation.md`.

Optional features remain deferred until required milestones pass. If a proposed change affects the approved architecture, permission model or three-day schedule, record it and raise it with the project owner.
