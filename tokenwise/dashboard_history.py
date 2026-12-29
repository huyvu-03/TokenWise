"""Interactive command history grid, scoped to the Streamlit dashboard."""
from __future__ import annotations

import streamlit as st


_COLUMNS = [
    ("Timestamp", "Timestamp"), ("Command", "Command"),
    ("Category", "Category"), ("Status", "Status"), ("Exit", "Exit"),
    ("Saved tokens", "Est. saved"), ("Savings %", "Reduction"),
    ("Opt ms", "Overhead (ms)"), ("Estimator", "Estimator"),
    ("Input tokens", "Input tokens"), ("Output tokens", "Output tokens"),
    ("Cmd ms", "Command (ms)"), ("Run ID", "Run ID"),
]

_HISTORY_GRID = st.components.v2.component(
    "tokenwise_history_grid",
    html="""
    <div class="toolbar">
      <details class="columns"><summary>Columns</summary><div class="column-options"></div></details>
      <details class="find"><summary>Find</summary><input type="search" aria-label="Find in history" placeholder="Find in table"></details>
      <button type="button" class="export">Download CSV</button>
      <button type="button" class="expand" aria-expanded="false">Expand</button>
    </div>
    <div class="grid-scroll" tabindex="0" aria-label="Scrollable command history">
      <table aria-label="Command history">
        <thead></thead><tbody></tbody>
      </table>
    </div>
    """,
    css="""
    :host { font-family: var(--st-font, sans-serif); color: var(--st-text-color); }
    .toolbar { display: flex; justify-content: flex-end; align-items: flex-start; gap: .4rem; margin-bottom: .35rem; font-size: .78rem; }
    .toolbar button, summary { background: var(--st-background-color); border: 1px solid var(--st-border-color, #D4DFE1); border-radius: .3rem; padding: .3rem .55rem; color: inherit; cursor: pointer; font: inherit; }
    .toolbar details { position: relative; }
    .toolbar details > div, .toolbar .find input { position: absolute; top: calc(100% + .25rem); right: 0; z-index: 3; min-width: 10rem; padding: .5rem; background: var(--st-secondary-background-color); border: 1px solid var(--st-border-color, #D4DFE1); border-radius: .3rem; color: inherit; }
    .column-options { max-height: 230px; overflow-y: auto; }
    .column-options label { display: flex; align-items: center; gap: .35rem; white-space: nowrap; padding: .15rem; }
    .grid-scroll { height: 300px; overflow: auto; border: 1px solid var(--st-border-color, #D4DFE1); border-radius: .4rem; }
    .grid-scroll.expanded { height: min(70vh, 800px); }
    table { border-collapse: separate; border-spacing: 0; width: max-content; min-width: 100%; font-size: .8rem; background: var(--st-background-color); }
    th, td { padding: .48rem .55rem; white-space: nowrap; border-bottom: 1px solid var(--st-dataframe-border-color, var(--st-border-color)); border-right: 1px solid color-mix(in srgb, var(--st-border-color) 65%, transparent); text-align: left; }
    th { position: sticky; top: 0; z-index: 1; background: var(--st-dataframe-header-background-color, var(--st-secondary-background-color)); padding: 0; }
    th button { width: 100%; padding: .55rem; border: 0; background: transparent; color: inherit; text-align: left; font: inherit; font-weight: 500; cursor: pointer; }
    th button:hover { background: color-mix(in srgb, var(--st-primary-color) 9%, transparent); }
    td.command { min-width: 16rem; max-width: 28rem; overflow: hidden; text-overflow: ellipsis; }
    td.number { text-align: right; font-variant-numeric: tabular-nums; }
    tbody tr { cursor: pointer; }
    tbody tr:hover, tbody tr:focus-visible { background: color-mix(in srgb, var(--st-primary-color) 8%, var(--st-background-color)); }
    .grid-scroll[data-mode="dark"] table { background: var(--st-code-background-color); }
    .grid-scroll[data-mode="dark"] tbody tr:hover, .grid-scroll[data-mode="dark"] tbody tr:focus-visible { background: var(--st-secondary-background-color); }
    tbody tr.selected, .grid-scroll[data-mode="dark"] tbody tr.selected { background: color-mix(in srgb, var(--st-primary-color) 18%, var(--st-background-color)); }
    tbody tr:focus-visible { outline: 2px solid var(--st-primary-color); outline-offset: -2px; }
    """,
    js=r"""
    export default function ({data, parentElement, setTriggerValue}) {
      const grid = parentElement.querySelector(".grid-scroll");
      const surface = getComputedStyle(parentElement.host ?? parentElement)
        .getPropertyValue("--st-background-color").trim().toLowerCase();
      grid.dataset.mode = surface === "#000000" || surface === "rgb(0, 0, 0)" ? "dark" : "light";
      const head = grid.querySelector("thead");
      const body = grid.querySelector("tbody");
      const options = parentElement.querySelector(".column-options");
      const find = parentElement.querySelector("input[type=search]");
      const expand = parentElement.querySelector(".expand");
      // Keep local controls and scroll position across telemetry refreshes.
      const state = grid.historyState ??= {hidden: new Set(["Run ID"]), sort: null, descending: false};
      if (state.externalSort !== data.sort) {
        state.externalSort = data.sort;
        state.sort = null;
      }
      const columns = data.columns;
      function visibleRows() {
        const query = find.value.trim().toLowerCase();
        const rows = data.rows.filter(row => Object.values(row).some(value => String(value).toLowerCase().includes(query)));
        if (state.sort) {
          rows.sort((a,b) => {
            const x = a[state.sort], y = b[state.sort];
            const cmp = typeof x === "number" && typeof y === "number" ? x-y : String(x).localeCompare(String(y));
            return state.descending ? -cmp : cmp;
          });
        }
        return rows;
      }
      function openRow(row) {
        for (const tr of body.rows) tr.classList.toggle("selected", tr.dataset.runId === row.dataset.runId);
        setTriggerValue("selected", row.dataset.runId);
      }
      function render() {
        const visible = columns.filter(([key]) => !state.hidden.has(key));
        const rows = visibleRows();
        const signature = JSON.stringify([visible, rows, data.selected, state.sort, state.descending]);
        if (state.signature === signature) return;
        state.signature = signature;
        const header = document.createElement("tr");
        for (const [key, label] of visible) {
          const th = document.createElement("th");
          th.scope = "col";
          if (state.sort === key) th.setAttribute("aria-sort", state.descending ? "descending" : "ascending");
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = label + (state.sort === key ? (state.descending ? " \u2193" : " \u2191") : "");
          button.onclick = () => {
            state.descending = state.sort === key ? !state.descending : false;
            state.sort = key;
            render();
          };
          th.append(button);
          header.append(th);
        }
        head.replaceChildren(header);
        const fragment = document.createDocumentFragment();
        for (const record of rows) {
          const tr = document.createElement("tr");
          tr.tabIndex = 0;
          tr.dataset.runId = record["Run ID"];
          tr.classList.toggle("selected", record["Run ID"] === data.selected);
          tr.setAttribute("aria-label", record.Command + ", " + record.Timestamp);
          for (const [key] of visible) {
            const td = document.createElement("td");
            let value = record[key];
            if (key === "Command") {
              td.className = "command";
              td.title = value;
            }
            if (typeof value === "number") td.classList.add("number");
            if (key === "Savings %") value = value.toFixed(1) + "%";
            if (key === "Opt ms") value = value.toFixed(2);
            if (key === "Cmd ms") value = value.toFixed(1);
            td.textContent = value;
            tr.append(td);
          }
          fragment.append(tr);
        }
        body.replaceChildren(fragment);
      }
      body.onclick = event => {
        const row = event.target.closest("tr");
        if (row) openRow(row);
      };
      body.onkeydown = event => {
        if (event.key !== "Enter" && event.key !== " ") return;
        const row = event.target.closest("tr");
        if (row) { event.preventDefault(); openRow(row); }
      };
      if (!options.children.length) {
        for (const [key, label] of columns) {
          const wrapper = document.createElement("label");
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.checked = !state.hidden.has(key);
          checkbox.onchange = () => {
            if (checkbox.checked) state.hidden.delete(key);
            else if (state.hidden.size < columns.length - 1) state.hidden.add(key);
            else checkbox.checked = true;
            // Re-render using the latest data handler.
            find.oninput();
          };
          wrapper.append(checkbox, document.createTextNode(label));
          options.append(wrapper);
        }
      }
      find.oninput = render;
      expand.onclick = () => {
        const expanded = grid.classList.toggle("expanded");
        expand.textContent = expanded ? "Collapse" : "Expand";
        expand.setAttribute("aria-expanded", String(expanded));
      };
      parentElement.querySelector(".export").onclick = () => {
        const escape = value => '"' + String(value ?? "").replaceAll('"', '""') + '"';
        const keys = columns.map(([key]) => key);
        const csv = [keys.map(escape), ...visibleRows().map(row => keys.map(key => escape(row[key])))].map(row => row.join(",")).join("\r\n");
        const url = URL.createObjectURL(new Blob([csv], {type: "text/csv;charset=utf-8"}));
        const link = document.createElement("a");
        link.href = url;
        link.download = "tokenwise-history.csv";
        link.click();
        URL.revokeObjectURL(url);
      };
      render();
    }
    """,
)


def history_grid(rows: list[dict], selected_id: str | None, sort_by: str) -> str | None:
    """Render a hoverable grid and return a transient selected run ID."""
    result = _HISTORY_GRID(
        key="history_table",
        data={"rows": rows, "columns": _COLUMNS, "selected": selected_id, "sort": sort_by},
        on_selected_change=lambda: None,
    )
    return result.selected
