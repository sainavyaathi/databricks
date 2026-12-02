"""Figures that need more than a plain Plotly call."""
import pandas as pd
import plotly.graph_objects as go

from .theme import PALETTES


def money(x):
    return f"-${-x:,.0f}" if x < 0 else f"${x:,.0f}"


def names(kind):
    return (f"Spend rose from the previous {kind}", "Spend fell or stayed the same",
            f"Partial {kind} (not a full {kind})")


def spend_figure(series: pd.Series, mode: str, kind="day", incomplete=(), spans=None,
                 through=None):
    """Spend per day or per week as red and green line segments over matching light fills.

    ``series`` is indexed by the start of each day or week. A segment is red when spend rose
    from the previous full day or week, and green when it fell or stayed the same. Days or
    weeks that are not complete (cut off at the edge of the range, or still filling) are drawn
    as hollow markers and take no part in the colouring."""
    p = PALETTES[mode]
    up_name, down_name, partial_name = names(kind)
    incomplete = set(incomplete)
    spans = spans or {}
    days = [k for k in series.index if k not in incomplete]
    values = [float(series[k]) for k in days]
    styles = {"up": (up_name, p["red"], p["red_fill"]),
              "down": (down_name, p["green"], p["green_fill"])}

    figure = go.Figure()
    # the key always lists "rose" before "fell", whichever comes first in the data
    for key in ("up", "down"):
        name, color, fill = styles[key]
        figure.add_scatter(x=[None], y=[None], mode="lines", name=name, legendgroup=key,
                           line=dict(color=color, width=2.5))
    # one trace per pair of buckets, so each fill is its own shape under its own segment
    directions = []
    for i in range(1, len(days)):
        key = "up" if values[i] > values[i - 1] else "down"
        directions.append(key)
        name, color, fill = styles[key]
        figure.add_scatter(x=[days[i - 1], days[i]], y=[values[i - 1], values[i]], mode="lines",
                           name=name, legendgroup=key, showlegend=False,
                           fill="tozeroy", fillcolor=fill,
                           line=dict(color=color, width=2.5, shape="linear"), hoverinfo="skip")

    def describe(bucket):
        first, last = spans.get(bucket, (bucket, bucket))
        if kind == "week":
            return f"Week of {first:%d %b} – {last:%d %b}"
        return f"{bucket:%d %b %Y}"

    # one invisible trace carries the hover text for every bucket
    notes = []
    for bucket in series.index:
        if bucket in incomplete:
            last = spans.get(bucket, (bucket, bucket))[1]
            until = (f" through {through:%H:%M} UTC"
                     if through is not None and last.date() == through.date() else "")
            notes.append([describe(bucket), f"Partial {kind}{until}: not a full {kind}"])
        else:
            j = days.index(bucket)
            if j == 0:
                notes.append([describe(bucket), f"First full {kind} shown"])
            else:
                change = values[j] - values[j - 1]
                notes.append([describe(bucket), f"{'▲ up' if change > 0 else '▼ down'} "
                                                f"{money(abs(change))} from the previous {kind}"])
    figure.add_scatter(x=list(series.index), y=[float(v) for v in series.values], mode="markers",
                       name="Spend over time", showlegend=False, customdata=notes,
                       marker=dict(size=14, opacity=0),
                       hovertemplate="%{customdata[0]}<br>$%{y:,.0f}<br>%{customdata[1]}"
                                     "<extra></extra>")
    if kind == "week" and days:  # few points: show them
        colours = [p["muted"]] + [p["red"] if d == "up" else p["green"] for d in directions]
        figure.add_scatter(x=days, y=values, mode="markers", showlegend=False, hoverinfo="skip",
                           marker=dict(size=8, color=colours,
                                       line=dict(width=2, color=p["surface"])))
    if days:
        last_up = len(days) > 1 and values[-1] > values[-2]
        figure.add_scatter(x=[days[-1]], y=[values[-1]], mode="markers+text",
                           text=[money(values[-1])], textposition="top left", cliponaxis=False,
                           showlegend=False, hoverinfo="skip",
                           marker=dict(size=10, color=p["red"] if last_up else p["green"],
                                       line=dict(width=2, color=p["surface"])),
                           textfont=dict(color=p["text"]))
    # the axis starts above $0 so changes between points are visible
    low, high = (min(values), max(values)) if values else (0.0, 1.0)
    span = (high - low) or max(high * 0.1, 1.0)
    bottom, top = max(0.0, low - 0.35 * span), high + 0.15 * span
    picked = [b for b in series.index if b in incomplete]
    if picked:
        heights, hover = [], []
        for bucket in picked:
            so_far = float(series[bucket])
            heights.append(so_far if bottom <= so_far <= top else bottom + 0.04 * (top - bottom))
            hover.append([describe(bucket), f"{money(so_far)} so far (partial {kind})"])
        # a dashed grey link from the last full point, so the line visibly reaches the newest
        # (partial) point without colouring it as a rise or a fall
        if days and picked[-1] > days[-1]:
            figure.add_scatter(x=[days[-1], picked[-1]], y=[values[-1], heights[-1]], mode="lines",
                               showlegend=False, hoverinfo="skip",
                               line=dict(color=p["muted"], width=2, dash="dot"))
        figure.add_scatter(
            x=picked, y=heights, mode="markers", name=partial_name, customdata=hover,
            hovertemplate="%{customdata[0]}<br>%{customdata[1]}<extra></extra>",
            marker=dict(symbol="diamond-open", size=11, color=p["muted"],
                        line=dict(width=2, color=p["muted"])))
    # Explicit: the legend-only traces above have no dates, and Plotly would otherwise guess a
    # number axis and draw nothing.
    figure.update_xaxes(type="date")
    if kind == "week" and len(series) <= 14:
        figure.update_xaxes(tickmode="array", tickvals=list(series.index),
                            ticktext=[f"{d.day} {d:%b}" for d in series.index])
    figure.update_yaxes(tickprefix="$", range=[bottom, top])
    figure.update_layout(legend=dict(orientation="h", y=1.12), margin=dict(r=70))
    return figure
