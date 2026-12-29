"""Independent local Streamlit dashboard for TokenWise.

Launch bound to loopback:
    python -m streamlit run dashboard.py --server.address 127.0.0.1
    python -m streamlit run dashboard.py --server.address 127.0.0.1 -- --project <path>
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

from tokenwise.dashboard_data import (
    build_activity_rows,
    format_freshness,
    load_dashboard_snapshot,
    load_run_output_texts,
    parse_dashboard_project,
    set_dashboard_enabled,
)

st.set_page_config(
    page_title="TokenWise dashboard",
    page_icon=":material/bolt:",
    layout="wide",
)

project_root: Path = parse_dashboard_project(sys.argv[1:])

st.title("TokenWise local monitor", anchor=False)
st.caption(f"Project: `{project_root}`")


def _on_toggle_change() -> None:
    desired = bool(st.session_state.get("tokenwise_enabled_toggle", False))
    try:
        set_dashboard_enabled(project_root, desired)
        st.session_state["tokenwise_toggle_error"] = None
    except OSError as exc:
        st.session_state["tokenwise_toggle_error"] = str(exc)


@st.fragment(run_every="3s")
def live_dashboard_section() -> None:
    snapshot = load_dashboard_snapshot(project_root, limit=100)

    # Keep the toggle synchronized with external CLI enable/disable changes.
    st.session_state["tokenwise_enabled_toggle"] = snapshot.enabled

    with st.container(border=True):
        ctrl_col1, ctrl_col2, ctrl_col3 = st.columns([2, 2, 2], vertical_alignment="center")

        with ctrl_col1:
            if snapshot.state_status == "ok":
                state_text = "Enabled" if snapshot.enabled else "Disabled"
            elif snapshot.state_status == "missing":
                state_text = "Disabled (state.json missing)"
            else:
                state_text = "Disabled (state.json invalid)"
            st.markdown(f"**Middleware state:** {state_text}")

        with ctrl_col2:
            hook_text = (
                "Installed (.codex/hooks.json)"
                if snapshot.hook_installed
                else "Not installed — run `tokenwise install`"
            )
            st.markdown(f"**Hook registration:** {hook_text}")

        with ctrl_col3:
            st.toggle(
                "Enable TokenWise optimization",
                key="tokenwise_enabled_toggle",
                on_change=_on_toggle_change,
                help="Updates the shared .tokenwise/state.json file read by the PreToolUse hook.",
            )

    toggle_err = st.session_state.get("tokenwise_toggle_error")
    if toggle_err:
        st.error(f"Could not update state.json: {toggle_err}", title="State update failed")

    if not snapshot.hook_installed:
        st.warning(
            "The Codex PreToolUse hook is not installed in this project yet. "
            "Run `tokenwise install` and review/trust the hook in Codex.",
            title="Hook not installed",
        )

    status_caption = (
        f"Auto-refresh: every 3s · Last checked: {snapshot.refreshed_at_utc} · "
        f"Data freshness: {format_freshness(snapshot.stats.latest_timestamp if snapshot.stats else None)}"
    )
    st.caption(status_caption)

    if snapshot.db_status == "unavailable":
        st.warning(
            f"SQLite telemetry could not be read right now ({snapshot.db_error}). "
            "The dashboard will retry automatically on the next refresh while the wrapper continues unaffected.",
            title="Telemetry database temporarily unavailable",
        )
        return

    if snapshot.db_status in ("missing", "empty") or snapshot.stats is None:
        with st.container(horizontal=True):
            st.metric("Captured commands", "0", border=True)
            st.metric("Est. tokens saved", "0", border=True)
            st.metric("Weighted savings", "0.0%", border=True)
            st.metric("Avg optimization time", "0.0 ms", border=True)

        st.info(
            "No captured commands have been recorded for this project yet. "
            "Enable TokenWise and run an allowlisted command (`pytest`, `git status`, or a configured log script) in Codex.",
            title="Waiting for command telemetry",
        )
        st.caption(
            "Estimated tool-output savings are computed locally from captured command streams. "
            "Actual model input token usage: unavailable in local hook telemetry."
        )
        return

    stats = snapshot.stats
    estimators_label = ", ".join(stats.estimators) if stats.estimators else "unknown"
    if len(stats.estimators) > 1:
        st.warning("Historical runs use mixed estimation methods. Compare savings within the same estimator.")

    with st.container(horizontal=True):
        st.metric(
            "Captured commands",
            f"{stats.total_runs}",
            delta=f"{stats.optimized_runs} optimized · {stats.passthrough_runs + stats.fallback_runs} raw",
            delta_color="off",
            border=True,
        )
        st.metric(
            "Est. tokens saved",
            f"{stats.total_saved_tokens:,}",
            delta=f"{stats.total_input_tokens:,} -> {stats.total_output_tokens:,} est. tokens",
            delta_color="off",
            border=True,
        )
        st.metric(
            "Weighted savings",
            f"{stats.weighted_savings_pct:.1f}%",
            delta=f"estimator: {estimators_label}",
            delta_color="off",
            border=True,
        )
        st.metric(
            "Avg optimization time",
            f"{stats.avg_optimization_ms:.2f} ms",
            delta=f"{stats.total_input_bytes:,} -> {stats.total_output_bytes:,} bytes",
            delta_color="off",
            border=True,
        )

    st.caption(
        "Estimated tool-output reductions are measured locally on captured stdout/stderr (including recovery hints). "
        "Actual model input token usage: unavailable in local hook telemetry."
    )

    with st.card("Recent command activity", icon=":material/history:"):
        rows = build_activity_rows(snapshot.runs)
        df = pd.DataFrame(rows)
        st.dataframe(
            df,
            hide_index=True,
            alt="Recent captured TokenWise commands with estimated token savings and processing durations",
            column_config={
                "Input tokens": st.column_config.NumberColumn("Input tokens", format="%d"),
                "Output tokens": st.column_config.NumberColumn("Output tokens", format="%d"),
                "Saved tokens": st.column_config.NumberColumn("Saved tokens", format="%d"),
                "Savings %": st.column_config.NumberColumn("Savings %", format="%.1f%%"),
                "Cmd ms": st.column_config.NumberColumn("Cmd ms", format="%.1f"),
                "Opt ms": st.column_config.NumberColumn("Opt ms", format="%.2f"),
            },
        )

    st.subheader("Inspect run output", anchor=False)
    run_map = {r.run_id: r for r in snapshot.runs}
    run_ids = [r.run_id for r in snapshot.runs]

    def _format_run_option(rid: str) -> str:
        rec = run_map[rid]
        return f"{rec.timestamp} | {rec.category} | {rec.status} | exit {rec.exit_code} | {rec.command} ({rid})"

    selected_id = st.selectbox(
        "Select a recorded run to compare raw and emitted output",
        options=run_ids,
        format_func=_format_run_option,
        key="selected_run_id",
    )

    if selected_id and selected_id in run_map:
        rec = run_map[selected_id]
        run_savings = (
            (rec.saved_tokens / rec.input_tokens * 100.0) if rec.input_tokens > 0 else 0.0
        )
        st.table(
            {
                "Run ID": rec.run_id,
                "Command": rec.command,
                "Category / status": f"{rec.category} · {rec.status}"
                + (f" ({rec.fallback_reason})" if rec.fallback_reason else ""),
                "Exit code": str(rec.exit_code),
                "Bytes (raw -> emitted)": f"{rec.input_bytes:,} -> {rec.output_bytes:,}",
                "Est. tokens (raw -> emitted)": (
                    f"{rec.input_tokens:,} -> {rec.output_tokens:,} "
                    f"(saved {rec.saved_tokens:,}, {run_savings:.1f}%, {rec.estimator})"
                ),
                "Durations": (
                    f"command {rec.command_duration_ms:.1f} ms · "
                    f"optimization {rec.optimization_duration_ms:.2f} ms"
                ),
                "CLI recovery": f"`tokenwise show {rec.run_id}`",
            },
            border="horizontal",
            width="content",
            alt="Metadata and timing details for the selected TokenWise command run",
        )

        texts = load_run_output_texts(snapshot.data_dir, rec.run_id)
        if texts["error"]:
            st.error(texts["error"], title="Could not read saved run files")
        else:
            left, right = st.columns(2)
            with left.card("Raw stdout (saved)", icon=":material/description:"):
                raw_text = texts["raw_stdout"] or ""
                if raw_text:
                    st.code(raw_text, language=None)
                else:
                    st.caption("(empty stdout)")

            with right.card("Emitted stdout (model-visible)", icon=":material/compress:"):
                opt_text = texts["optimized_stdout"]
                if opt_text is None:
                    st.caption("(stdout.optimized file unavailable)")
                elif opt_text:
                    st.code(opt_text, language=None)
                else:
                    st.caption("(empty stdout)")

            raw_err = texts["raw_stderr"] or ""
            if raw_err:
                with st.card("Raw stderr (preserved byte-for-byte)", icon=":material/error_outline:"):
                    st.code(raw_err, language=None)


live_dashboard_section()
