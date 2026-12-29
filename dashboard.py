"""Independent local Streamlit dashboard for TokenWise."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

from tokenwise.dashboard_data import (
    DashboardSnapshot,
    build_activity_rows,
    format_freshness,
    load_dashboard_snapshot,
    load_run_output_texts,
    parse_dashboard_project,
    set_dashboard_enabled,
)
from tokenwise.dashboard_history import history_grid
from tokenwise.dashboard_theme import render_theme_picker
from tokenwise.storage import RunRecord

st.set_page_config(page_title="TokenWise | Local monitor", layout="wide")
st.html("""
<style>
  .st-key-metric_count, .st-key-metric_saved, .st-key-metric_reduction,
  .st-key-metric_overhead, .st-key-optimization_control, .st-key-output_comparison {
    background-color: color-mix(in srgb, currentColor 3.2%, transparent);
    border-radius: .4rem;
  }
  .st-key-optimization_control label:has(input[role="switch"]) {
    transform: scale(1.35);
    transform-origin: left center;
  }
  div:has(> [role="dialog"] .st-key-oled_dialog) {
    background-color: #0A0A0A;
    border: 1px solid #262626;
    box-shadow: none;
  }
  div:has(> div > [role="dialog"] .st-key-oled_dialog) {
    background-color: rgb(0 0 0 / 65%);
  }
</style>
""")
project_root: Path = parse_dashboard_project(sys.argv[1:])


def _on_toggle_change() -> None:
    try:
        set_dashboard_enabled(project_root, st.session_state["tokenwise_enabled_toggle"])
        st.session_state["tokenwise_toggle_error"] = None
    except OSError as exc:
        st.session_state["tokenwise_toggle_error"] = str(exc)


def _dismiss_run() -> None:
    st.session_state.pop("inspected_run", None)
    st.session_state.pop("inspected_data_dir", None)
    st.session_state.pop("history_table", None)


def render_overview(snapshot: DashboardSnapshot) -> None:
    stats = snapshot.stats
    st.subheader("Overview", anchor=False)
    st.caption("All recorded commands | Local output estimates include stderr and recovery hints. Actual model input usage is unavailable.")
    count, saved, reduction, overhead = st.columns(4, gap="small")
    with count.container(border=True, key="metric_count"):
        st.metric("Processed commands", f"{stats.total_runs:,}" if stats else "0")
    with saved.container(border=True, key="metric_saved"):
        st.metric("Est. tokens saved", f"{stats.total_saved_tokens:,}" if stats else "0")
    with reduction.container(border=True, key="metric_reduction"):
        st.metric("Weighted reduction", f"{stats.weighted_savings_pct:.1f}%" if stats and stats.total_input_tokens else "—")
    with overhead.container(border=True, key="metric_overhead"):
        st.metric("Avg. optimization overhead", f"{stats.avg_optimization_ms:.2f} ms" if stats and stats.total_runs else "—")
    if not stats or not stats.total_runs:
        return

    st.caption(
        f"{stats.optimized_runs:,} optimized | "
        f"{stats.passthrough_runs + stats.fallback_runs:,} raw | "
        f"Estimation method: {', '.join(stats.estimators) or 'unknown'}"
    )
    mixed = len(stats.estimators) > 1
    unit = "bytes" if mixed else "estimated tokens"
    raw = stats.total_input_bytes if mixed else stats.total_input_tokens
    emitted = stats.total_output_bytes if mixed else stats.total_output_tokens
    with st.container(border=True, key="output_comparison", gap="small"):
        chart, context = st.columns([3, 2], vertical_alignment="center")
        with chart:
            st.vega_lite_chart(
                pd.DataFrame({"Stream": ["Raw", "Emitted"], "Amount": [raw, emitted]}),
                spec={
                    "background": "transparent",
                    "mark": {"type": "bar", "cornerRadiusEnd": 2, "size": 19},
                    "encoding": {
                        "x": {"field": "Amount", "type": "quantitative", "stack": None, "scale": {"zero": True, "domain": [0, max(raw, emitted, 1)], "nice": True},
                              "axis": {"title": None, "format": ",d", "tickCount": 5, "grid": True}},
                        "y": {"field": "Stream", "type": "nominal", "sort": ["Raw", "Emitted"],
                              "axis": {"title": None, "ticks": False, "domain": False, "labelPadding": 8}},
                        "color": {"field": "Stream", "type": "nominal",
                                  "scale": {"domain": ["Raw", "Emitted"]}, "legend": None},
                        "tooltip": [{"field": "Stream", "type": "nominal"},
                                    {"field": "Amount", "type": "quantitative", "format": ","}],
                    },
                    "config": {"view": {"stroke": None}},
                },
                height=100, width="stretch",
                alt=f"Raw output: {raw:,} {unit}; emitted output: {emitted:,} {unit}.",
            )
        with context:
            st.markdown(f"**Output comparison ({unit})**")
            st.markdown(f"**{stats.total_input_tokens:,} → {stats.total_output_tokens:,} estimated tokens**")
            st.caption(f"{stats.total_input_bytes:,} → {stats.total_output_bytes:,} bytes")
            if mixed:
                st.caption(":orange[**Mixed estimators.**] Compare savings within the same method.")


def render_history(runs: tuple[RunRecord, ...], data_dir: Path) -> None:
    st.subheader("Command history", anchor=False)
    st.caption("Latest 100 captures · filters and sorting apply to this history.")
    search_col, sort_col = st.columns([2, 1])
    with search_col:
        search = st.text_input("Search commands", placeholder="e.g. git status", key="history_search")
    with sort_col:
        sort_by = st.selectbox(
            "Sort by",
            ["Newest first", "Oldest first", "Tokens saved (high to low)",
             "Tokens saved (low to high)", "Reduction (high to low)", "Reduction (low to high)"],
            key="history_sort",
        )
    category_col, status_col, exit_col, method_col = st.columns([1, 1, 1, 1.4])
    with category_col:
        categories = st.multiselect("Category", sorted({r.category for r in runs}), key="history_category", placeholder="All")
    with status_col:
        statuses = st.multiselect("Processing status", sorted({r.status for r in runs}), key="history_status", placeholder="All")
    with exit_col:
        outcome = st.selectbox("Execution status", ["All", "Success", "Nonzero exit"], key="history_exit")
    with method_col:
        methods = st.multiselect("Estimation method", sorted({r.estimator for r in runs}), key="history_method", placeholder="All")

    matches = [
        r for r in runs
        if search.strip().casefold() in r.command.casefold()
        and (not categories or r.category in categories)
        and (not statuses or r.status in statuses)
        and (not methods or r.estimator in methods)
        and (outcome == "All" or (r.exit_code == 0) == (outcome == "Success"))
    ]
    if sort_by == "Oldest first":
        matches.sort(key=lambda r: r.timestamp)
    elif sort_by.startswith("Tokens"):
        matches.sort(key=lambda r: r.saved_tokens, reverse=sort_by.endswith("(high to low)"))
    elif sort_by.startswith("Reduction"):
        matches.sort(key=lambda r: r.saved_tokens / r.input_tokens if r.input_tokens else 0, reverse=sort_by.endswith("(high to low)"))

    st.caption(f"Showing {len(matches):,} of {len(runs):,} recent commands | Click a row to inspect.")
    if not matches:
        st.info("No matching commands. Change the search or filters to see other captures.")
        return

    run_map = {run.run_id: run for run in matches}
    inspected = st.session_state.get("inspected_run")
    selected_id = history_grid(
        build_activity_rows(matches),
        inspected.run_id if inspected else None,
        sort_by,
    )
    if selected_id in run_map and inspected is None:
        st.session_state["inspected_run"] = run_map[selected_id]
        st.session_state["inspected_data_dir"] = data_dir
        # Keep the dialog outside the timed fragment.
        st.rerun()


@st.dialog("Command details", width="large", on_dismiss=_dismiss_run)
def inspect_run(rec: RunRecord, data_dir: Path) -> None:
    # Scope the OLED backdrop to this dialog. Streamlit's theme otherwise
    # uses a lighter modal overlay even with a black main background.
    panel_key = "oled_dialog" if st.context.theme.type == "dark" else "command_dialog"
    with st.container(key=panel_key, gap="small"):
        render_details(rec, data_dir)
        if st.button("Close", key="close_command_details"):
            _dismiss_run()
            st.rerun()


def render_details(rec: RunRecord, data_dir: Path) -> None:
    st.caption(f"{rec.timestamp} | Run ID: {rec.run_id}")
    st.code(rec.command, language=None, wrap_lines=True)
    pct = rec.saved_tokens / rec.input_tokens * 100 if rec.input_tokens else None
    a, b, c, d = st.columns(4)
    a.markdown(f"**Exit code**\n\n{rec.exit_code} · {'Success' if rec.exit_code == 0 else 'Nonzero exit'}")
    b.markdown(f"**Est. tokens**\n\n{rec.input_tokens:,} → {rec.output_tokens:,}")
    c.markdown(f"**Est. reduction**\n\n{pct:.1f}% · {rec.saved_tokens:,} saved" if pct is not None else "**Est. reduction**\n\nUnavailable")
    d.markdown(f"**Optimization overhead**\n\n{rec.optimization_duration_ms:.2f} ms")
    st.caption(
        f"{rec.category} · {rec.status} · {rec.estimator} · "
        f"Command duration {rec.command_duration_ms:.1f} ms · {rec.input_bytes:,} → {rec.output_bytes:,} bytes"
    )
    if rec.fallback_reason:
        st.text(f"Fallback: {rec.fallback_reason}")
    st.caption("Token counts include stderr and recovery hints. The comparison below shows stdout.")
    texts = load_run_output_texts(data_dir, rec.run_id)
    if texts["error"]:
        st.error(texts["error"], title="Could not read saved run files")
    else:
        left, right = st.columns(2)
        for panel, title, value in [
            (left, "Original stdout", texts["raw_stdout"]),
            (right, "Emitted stdout", texts["optimized_stdout"]),
        ]:
            with panel:
                st.markdown(f"**{title}**")
                st.code(value if value else ("(file unavailable)" if value is None else "(empty stdout)"),
                        language=None, line_numbers=True, wrap_lines=True, height=340)
        if texts["raw_stderr"]:
            st.markdown("**Raw stderr (preserved)**")
            st.code(texts["raw_stderr"], language=None, wrap_lines=True, height=200)
    with st.expander("Recover exact saved output"):
        st.caption(f"Run ID: {rec.run_id}")
        st.code(f"tokenwise show {rec.run_id}", language="powershell")
        st.code(f"tokenwise show {rec.run_id} --optimized", language="powershell")


@st.fragment(run_every="3s")
def live_dashboard_section() -> None:
    snapshot = load_dashboard_snapshot(project_root, limit=100)
    title, controls, appearance = st.columns([3.2, 1.6, 0.6], gap="small", vertical_alignment="center")
    with title:
        st.title("TokenWise", anchor=False)
        st.caption(f"{project_root} | Refresh every 3s | {format_freshness(snapshot.stats.latest_timestamp if snapshot.stats else None)}", help=f"Last checked {snapshot.refreshed_at_utc}")
    with controls:
        with st.container(border=True, key="optimization_control", gap="small"):
            st.session_state["tokenwise_enabled_toggle"] = snapshot.enabled
            state = "Enabled" if snapshot.enabled else "Disabled"
            if snapshot.state_status != "ok":
                state += f" (state.json {snapshot.state_status})"
            state_color = "green" if snapshot.enabled else "gray"
            status, switch = st.columns([3, 1], gap="small", vertical_alignment="center")
            with status:
                st.markdown(f"**Optimization** :{state_color}[**{state}**]")
                st.caption(f"Hook {'installed' if snapshot.hook_installed else 'missing'}")
            with switch:
                st.toggle("Enable optimization", key="tokenwise_enabled_toggle", on_change=_on_toggle_change,
                          label_visibility="collapsed", help="Updates shared state for the next eligible Codex command.")
    with appearance:
        render_theme_picker()
    if st.session_state.get("tokenwise_toggle_error"):
        st.error(st.session_state["tokenwise_toggle_error"], title="State update failed")
    if not snapshot.hook_installed:
        st.warning("Run `tokenwise install` and review/trust the hook in Codex.", title="Hook not installed")
    if snapshot.db_status == "unavailable":
        st.warning(f"SQLite telemetry could not be read right now ({snapshot.db_error}). Retrying automatically.")
        return
    render_overview(snapshot)
    if not snapshot.runs:
        st.info("Enable TokenWise and run an allowlisted command in Codex to start recording telemetry.", title="Waiting for command telemetry")
        return
    render_history(snapshot.runs, snapshot.data_dir)


live_dashboard_section()
if "inspected_run" in st.session_state:
    inspect_run(st.session_state["inspected_run"], st.session_state["inspected_data_dir"])
