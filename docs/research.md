# Technical research

**Research date** 2026-12-28. The project owner approved the `PreToolUse` hook + Python wrapper architecture, including the possibility that native approval prompts differ for rewritten commands. Existing sandbox and permission enforcement must be preserved.

## Local environment

| Component | Observed |
| --- | --- |
| Codex CLI | 0.175.0; `hooks` and `unified_exec` enabled |
| Shell | Windows PowerShell 5.1 in the research environment; a Windows Store `pwsh.exe` alias is present |
| Python | 3.15.2; pytest 8.4.2 installed |
| SQLite | 3.53.4; FTS5 available |
| Git / Node.js | 2.45.1 / 26.13.1 |
| Python dependencies | Streamlit, tiktoken, Typer and Rich were absent during inspection |
| OpenCode | Installed; script execution and log writes were constrained by the research sandbox. User reports it is configured and working. |

Python 3.12 was detected but its Store executable could not launch in the research environment. Start M0 with the working Python interpreter and verify the dashboard dependencies in a virtual environment. [Streamlit package metadata](https://pypi.org/project/streamlit/) lists Python 3.15 support. The actual dependency installation remains untested.

## Codex capabilities and experiments

The [hook documentation](https://developers.openai.com/codex/hooks) describes a trusted project's `.codex/hooks.json` and user-level `$CODEX_HOME/hooks.json`. A synchronous `PreToolUse` command hook receives JSON through stdin, with shell calls matched as `Bash` and the command in `tool_input.command`. It can return empty output to continue natively, or `hookSpecificOutput` containing `hookEventName: "PreToolUse"`, `permissionDecision: "allow"` and `updatedInput.command` to rewrite the call. Codex evaluates native permissions on the rewritten command. The installed version was [0.175.0](https://github.com/openai/codex/releases/tag/rust-v0.175.0).

| Capability | Evidence |
| --- | --- |
| Shell interception and rewriting | Installed CLI invoked the hook; the rewritten marker was executed successfully. |
| Post-execution result replacement | `PostToolUse` with `continue: false` and `stopReason` replaced the model-visible result with a marker. |
| Exit-code metadata | A command exited 7. Native model output contained code 7; the post-hook payload contained only stdout, and its replacement lost the exit-code header. |
| Live toggle | An external flag was changed between two calls in one mock-model session. The first command was rewritten and the second went through natively. |
| Wrapper and storage | Both the test wrapper and original Python script were denied file access in a nested Windows workspace-write sandbox. Full wrapper execution and storage remain unverified in the user's regular CLI. |
| Usage data | `PostModelRequest` received per-request counts from the mock response. `codex exec --json` emitted cumulative usage for the fresh session. Persisted session JSONL contained token counts and a model context window value. |
| Compaction | `PreCompact` and `PostCompact` are documented and present in the locally generated app-server schema. Their live behavior was not tested. |

The experiments used temporary configuration and a local mock Responses provider. No paid model calls were made. A successful shell probe used temporary `windows.sandbox = "unelevated"` and selected Windows PowerShell by excluding the Store alias from its child PATH. Hook trust was bypassed only for the isolated, vetted probe. Production setup must use normal hook trust and the user's existing sandbox configuration. The probes establish working hook behavior; they do not establish reliable wrapper file access in the normal Windows session.

## Integration decision

Use `PreToolUse` to route a narrow set of commands through a Python wrapper. The wrapper receives the child exit code directly and can save complete output before filtering. `PostToolUse` replacement cannot reliably preserve the native exit information, so it is unsuitable as the primary optimization path. See the [Codex hook implementation and tests](https://github.com/openai/codex/blob/main/codex-rs/core/tests/suite/hooks.rs) for additional behavior and coverage. The upstream main branch can differ from the installed release; prefer the local observations above.

Native approvals and sandboxing remain in Codex. Wrapping changes what the command safety classifier sees, so existing allow rules may produce different prompts. Do not approve escalation through hooks, change command rules or infer permission from a hook's `permission_mode` field alone. A wrapper can alter TTY behavior, output timing and interleaving, which is why the MVP targets finite, non-interactive commands and preserves both output streams.

## Reference projects

| Project | Design | TokenWise lesson |
| --- | --- | --- |
| RTK | Rust command proxy; native Codex hook rewriting; command-specific filters; exit-code handling and output recovery | Use a conservative command allowlist, deterministic filters and a raw-output fallback. Its documentation explicitly notes classifier and workspace storage limitations. [Codex integration](https://github.com/rtk-ai/rtk/blob/develop/hooks/codex/README.md) · [Architecture](https://github.com/rtk-ai/rtk/blob/develop/docs/contributing/ARCHITECTURE.md) |
| Context Mode | Hooks and MCP tools; local execution and SQLite FTS5 indexing for selective retrieval | Keep full output accessible locally and present only a compact result to the model. Indexed search and post-compaction restoration can remain outside the MVP. [How it works](https://github.com/mksglu/context-mode/blob/main/docs/how-it-works.md) · [Algorithms](https://github.com/mksglu/context-mode/blob/main/docs/algorithms.md) |

Implement TokenWise independently. A known failure pattern in command summarizers is presenting a successful-looking test summary when collection or fixture errors occurred; preserve full failure output and require recognized success formats. [RTK issue and reproduction](https://github.com/rtk-ai/rtk/issues/2317) · [pytest exit codes](https://docs.pytest.org/en/stable/reference/exit-codes.html)

## Telemetry

- **Tool output estimates** use a fixed tokenizer encoding, preferably tiktoken `o200k_base`, including any recovery hint and unchanged stderr. Report bytes alongside token estimates. These are estimates for output text, not measurements of total model usage.
- **Actual input usage** can be collected from `codex exec --json` fresh-session `turn.completed.usage`. `PostModelRequest` offers request-level telemetry with an available usage object and request ID. The local mock demonstrated these fields; a real-model run is needed to validate actual values. [Non-interactive mode](https://developers.openai.com/codex/noninteractive) · [Hook telemetry](https://developers.openai.com/codex/hooks)
- **Context and compaction** can be obtained from native app-server token usage events or compaction hooks. The local app-server schema includes last/total usage and `modelContextWindow`. Treat any utilization ratio as an approximation and defer live integration. Persisted JSONL is version-sensitive. [App Server](https://developers.openai.com/codex/app-server)

The primary feasibility gate is the Windows wrapper smoke test in M0. The other remaining risks are argument classification, installation quoting, output loss, local data permissions, concurrent telemetry writes and the distinction between estimated output reduction and actual model usage.
