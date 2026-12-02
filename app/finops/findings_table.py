"""The clickable findings table: a small local Streamlit component (no third-party code)."""
from pathlib import Path

import streamlit.components.v1 as components

COMPONENT_DIR = Path(__file__).resolve().parents[1] / "components" / "findings_table"
COLUMNS = [dict(key="id", label="ID", align="left"),
           dict(key="scenario", label="Scenario", align="left"),
           dict(key="resource", label="Resource", align="left"),
           dict(key="department", label="Department", align="left"),
           dict(key="workload", label="Workload type", align="left"),
           dict(key="track", label="Track", align="left"),
           dict(key="saving", label="Expected saving per month", align="right")]
TONES = {"urgent": "bad", "savings": "ok", "review": "info", "governance": "warn",
         "deferred": "muted"}
ROW_HEIGHT, MAX_HEIGHT = 38, 520

_component = components.declare_component("findings_table", path=str(COMPONENT_DIR))


def make_rows(findings, track_names, money):
    """One row per finding: the text of each cell, a value to sort by, and the track's colour."""
    rows = []
    for r in findings:
        chosen = r["chosen"]
        saving = chosen["savings_expected"] if chosen and chosen["savings_expected"] is not None \
            else None
        rows.append(dict(
            id=r["finding_id"], tone=TONES.get(r["track"], "muted"),
            cells=dict(id=r["finding_id"], scenario=r["scenario_name"], resource=r["resource_name"],
                       department=r["department"], workload=r["workload_type"],
                       track=track_names[r["track"]], saving="" if saving is None else money(saving)),
            sort=dict(id=r["finding_id"], scenario=r["scenario_name"], resource=r["resource_name"],
                      department=r["department"], workload=r["workload_type"],
                      track=track_names[r["track"]], saving=-1e18 if saving is None else saving)))
    return rows


def table(rows, selected, palette, key="findings_table"):
    """Show the table. Returns {"id", "n"} for the latest click, or None before any click."""
    height = min(MAX_HEIGHT, ROW_HEIGHT * (len(rows) + 1) + 4) + 28
    keys = ("text", "muted", "surface", "grid", "border", "hover", "blue", "ok", "warn", "bad",
            "ok_bg", "warn_bg", "bad_bg", "info_bg")
    return _component(rows=rows, columns=COLUMNS, selected=selected, height=height,
                      max_height=MAX_HEIGHT, theme={k: palette[k] for k in keys},
                      hint="Click a row (or press Enter on it) to see the recommendation. "
                           "Click a column heading to sort.",
                      key=key, default=None)
