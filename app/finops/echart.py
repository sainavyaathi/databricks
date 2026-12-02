"""The stacked department chart: a local Streamlit component that draws it with ECharts.

The component folder holds the unmodified official ECharts file (see VERSION.txt there); the
page only sends it data and colours."""
from pathlib import Path

import streamlit.components.v1 as components

from .data import NO_TEAM
from .overview import OTHER

COMPONENT_DIR = Path(__file__).resolve().parents[1] / "components" / "stacked_bar"
LABEL_SHARE = 0.10  # a number is written on a segment only if it spans at least this much

# A department keeps its colour whatever is filtered. Muted, evenly weighted colours (a
# colour-blind-friendly family), leaving out red, which means "spend rose" on the line chart.
COLORS = {
    "light": ["#4e79a7", "#f28e2b", "#76b7b2", "#edc948", "#b07aa1", "#9c755f", "#59a14f"],
    "dark": ["#7aa6d1", "#f5a04a", "#8fcbc6", "#f0d36a", "#c493b8", "#b5907a", "#7bbf70"],
}
GREYS = {"light": {NO_TEAM: "#a8adb5", OTHER: "#d3d6dc"},
         "dark": {NO_TEAM: "#8d939e", OTHER: "#5b616c"}}


def luminance(hex_colour):
    channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def label_colour(fill):
    """White or near-black numbers, whichever reads better on the segment's colour."""
    return "#ffffff" if contrast(fill, "#ffffff") >= contrast(fill, "#111111") else "#111111"

_component = components.declare_component("stacked_bar", path=str(COMPONENT_DIR))


def colour_of(name, plan, mode):
    if name in GREYS[mode]:
        return GREYS[mode][name]
    return COLORS[mode][plan.index(name)]


def series_for(buckets, plan, mode):
    """One series per department (largest first), with its colour and label colour."""
    out = []
    for name in buckets.columns:
        colour = colour_of(name, plan, mode)
        out.append(dict(name=name, color=colour, values=[float(v) for v in buckets[name]],
                        label_color=label_colour(colour)))
    return out


def stacked_bar(buckets, plan, mode, palette, key="department_chart"):
    rows = list(buckets.index)
    totals = buckets.sum(axis=1)
    height = int(min(900, max(340, 24 * len(rows) + 110)))  # tall enough for the tooltip
    return _component(
        rows=rows, series=series_for(buckets, plan, mode), height=height,
        max_total=max(float(totals.max()), 1.0) if len(rows) else 1.0, label_share=LABEL_SHARE,
        theme={k: palette[k] for k in ("text", "muted", "surface", "grid", "border")},
        key=key, default=None)
