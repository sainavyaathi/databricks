"""Run:  streamlit run dashboard.py"""
import re
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from finops import charts as C
from finops import echart as EC
from finops import evidence as EV
from finops import explain as E
from finops import findings_table as FT
from finops import overview as O
from finops import reload as R
from finops import settings as S
from finops import theme as T
from finops.data import NO_TEAM, DataError, Source
from finops.pipeline import run
from finops.prioritize import CRITERIA, order, topsis

MAIN_PAGES = ["Cost overview", "Findings", "Priority", "Scenarios and assumptions"]
MORE_PAGES = ["Recommendations"]  # a separate page, read when someone wants it on its own
PAGES = MAIN_PAGES + MORE_PAGES
# one Material icon per page, shown in the sidebar instead of a radio circle
PAGE_ICONS = {"Cost overview": ":material/dashboard:", "Findings": ":material/fact_check:",
              "Recommendations": ":material/lightbulb:", "Priority": ":material/flag:",
              "Scenarios and assumptions": ":material/tune:"}

st.set_page_config(page_title="Databricks cost recommendations", layout="wide")


@st.cache_data(show_spinner="Analysing the system tables...", max_entries=2)
def load(path: str, modified: float):
    return run(S.db_path())


def money(x):
    return C.money(x)


def html(markup):
    st.markdown(markup, unsafe_allow_html=True)


def current_mode():
    state = st.session_state
    if "theme_mode" not in state:
        asked = st.query_params.get("theme")
        try:
            system = st.context.theme.type
        except Exception:  # no browser information available
            system = None
        state["theme_mode"] = asked if asked in T.PALETTES else (
            system if system in T.PALETTES else "light")
    return state["theme_mode"]


def set_theme():
    value = st.session_state.get("theme_widget")
    if value:  # clicking the chosen option again must not clear it
        st.session_state["theme_mode"] = value.lower()
        st.query_params["theme"] = value.lower()


def pick(column, label, options, key, default, **kwargs):
    """A selectbox that keeps its value across pages and resets once it is not offered.
    The value is passed as ``index``; set only through session state, the browser would show
    the first option after the list is closed without a choice."""
    state = st.session_state
    if state.get(key, default) not in options:
        state[key] = default
    current = state.setdefault(key, default)
    # A changed option list gets a brand-new widget. Reusing one lets the browser send its old
    # value back when that option reappears, which undoes the reset.
    if state.get(f"{key}_options") != list(options):
        state[f"{key}_options"] = list(options)
        state[f"{key}_version"] = state.get(f"{key}_version", 0) + 1
    widget = f"{key}_widget_{state[f'{key}_version']}"
    if state.get(widget, current) != current:
        del state[widget]
    return column.selectbox(label, options, index=options.index(current), key=widget,
                            on_change=lambda w=widget: state.update({key: state[w]}), **kwargs)


mode = current_mode()
palette = T.PALETTES[mode]
html(T.css(mode))


def chart(figure, height, y_title=None, x_title=None):
    figure.update_layout(**T.plotly_layout(mode))
    figure.update_layout(height=height, yaxis_title=y_title, xaxis_title=x_title)
    figure.update_layout(margin=dict(l=10, r=figure.layout.margin.r or 10, t=10, b=10))
    st.plotly_chart(figure)


def label(r):
    return f"{r['finding_id']} · {r['resource_name']} · {r['scenario_name']}"


@st.cache_data(show_spinner="Running the scenario query...", max_entries=64)
def scenario_signal(path: str, modified: float, number: int):
    source = Source(S.db_path())
    return E.signal(source, number), E.sql_for(source, number)


@st.cache_data(show_spinner=False, max_entries=2)
def resource_names(path: str, modified: float):
    rows = Source(S.db_path()).query("""SELECT job_id AS id, name FROM lakeflow.jobs
        UNION SELECT warehouse_id, warehouse_name FROM compute.warehouses""")
    return dict(zip(rows.id, rows["name"]))


@st.cache_data(show_spinner=False, max_entries=64)
def run_history(path: str, modified: float, job_id: str):
    return Source(S.db_path()).query(f"""
        WITH a AS (SELECT job_run_id, run_id, min(period_start_time) AS started,
                          max(execution_duration_seconds) AS exec_s,
                          max(setup_duration_seconds) AS setup_s, max(result_state) AS state
                   FROM lakeflow.job_task_run_timeline WHERE job_id = '{job_id}'
                   GROUP BY job_run_id, run_id)
        SELECT job_run_id, min(started) AS started, sum(exec_s) / 60.0 AS run_minutes,
               max(setup_s) / 60.0 AS setup_minutes,
               count(*) FILTER (state = 'FAILED') AS failed_attempts
        FROM a GROUP BY job_run_id ORDER BY 2""")


def signal_chart(frame, spec):
    # shape as well as colour, so colour never carries the status alone
    style = {"Flagged": (palette["orange"], "diamond"), "On hold": ("#f2a600", "square"),
             "Not flagged": (palette["blue"], "circle")}
    figure = go.Figure()
    guide = palette["muted"]
    if spec["kind"] == "bar":
        frame = frame.sort_values("value")
        for status, (colour, _) in style.items():
            part = frame[frame.status == status]
            if len(part):
                figure.add_bar(x=part.value, y=part.shown, orientation="h", name=status,
                               marker=dict(color=colour,
                                           pattern_shape="/" if status != "Not flagged" else ""),
                               customdata=part.hover, hovertemplate="%{customdata}<extra></extra>")
        figure.update_yaxes(categoryorder="array", categoryarray=list(frame.shown))
        if spec["limit"] is not None and spec["limit"] > 0:
            figure.add_vline(x=spec["limit"], line_dash="dash", line_color=guide,
                             annotation_text="threshold", annotation_position="bottom right",
                             annotation_font_color=palette["text"])
        figure.update_layout(showlegend=True, legend=dict(orientation="h", y=1.08))
        chart(figure, max(260, 24 * len(frame) + 100), x_title=spec["title"])
    else:
        for status, (colour, symbol) in style.items():
            part = frame[frame.status == status]
            if len(part):
                figure.add_scatter(
                    x=part.x, y=part.y, name=status, mode="markers+text",
                    text=[n if status != "Not flagged" else "" for n in part.shown],
                    # labels near the right edge point inwards so they are not cut off
                    textposition=["top left" if x >= frame.x.max() else "top center"
                                  for x in part.x], cliponaxis=False, customdata=part.hover,
                    hovertemplate="%{customdata}<extra></extra>",
                    textfont=dict(color=palette["text"]),
                    marker=dict(color=colour, symbol=symbol, size=12))
        kind = "log" if spec["log"] else "linear"
        figure.update_xaxes(type=kind)
        figure.update_yaxes(type=kind)
        if spec["x_limit"] is not None:
            figure.add_vline(x=spec["x_limit"], line_dash="dash", line_color=guide)
        if spec["y_limit"] is not None:
            figure.add_hline(y=spec["y_limit"], line_dash="dash", line_color=guide)
        figure.update_layout(legend=dict(orientation="h", y=1.08))
        chart(figure, 440, spec["y_title"], spec["x_title"])


def outcome(r):
    if r["track"] in ("savings", "urgent") and r["chosen"]:
        return (f"{r['resource_name']}: {r['chosen']['name']} "
                f"({money(r['chosen']['savings_expected'])}/month, {r['track']})")
    words = {"review": "review, no saving claimed", "governance": "governance",
             "deferred": "on hold until another fix", "urgent": "urgent, escalate"}
    extra = (f", untagged {money(r['untagged_cost'])}" if r["track"] == "governance" else "")
    return f"{r['resource_name']}: {words.get(r['track'], r['track'])}{extra}"


def text(value):
    """Keep dollar signs from being read as maths in Markdown."""
    return str(value).replace("$", "\\$")


def scenario_view(number, found):
    """The scenario's comparison table: one row per resource, with its status and hover text."""
    info = E.EXPLAIN[number]
    frame, sql = scenario_signal(str(path), path.stat().st_mtime, number)
    names = resource_names(str(path), path.stat().st_mtime)
    status = {r["resource_id"]: "On hold" if r["track"] == "deferred" else "Flagged"
              for r in found}
    view = frame.copy()
    view["resource"] = view.resource.astype(str)
    view["status"] = view.resource.map(status).fillna("Not flagged")
    view["shown"] = [names.get(i, i) for i in view.resource]
    measures = [c for c in frame.columns if c != "resource"]
    view["hover"] = [row.shown + "<br>" + "<br>".join(
        f"{c.replace('_', ' ')}: {getattr(row, c):,.2f}" if c not in ("x", "y") else
        f"{info['chart'][c + '_title']}: {getattr(row, c):,.2f}" for c in measures)
        for row in view.itertuples()]
    return view, measures, sql, names


CONFIDENCE = {1: "Low", 2: "Medium", 3: "High"}


def show_recommendation(r):
    """The full recommendation for one finding: the fix and why, the numbers, every option."""
    html(T.note({"urgent": "bad", "savings": "ok"}.get(r["track"], "info"), r["justification"]))
    c = r["chosen"]
    if c:
        st.markdown(text(f"**Recommended fix:** {c['name']}"))
        if c.get("note"):
            st.caption(c["note"])
        cards = [
            ("Expected saving", f"{money(c['savings_expected'])}/mo",
             f"range {money(c['savings_low'])} to {money(c['savings_high'])}"),
            ("Effort", f"{c['effort_hours']:g} hours", "to make the change"),
            ("Confidence", CONFIDENCE.get(r["confidence"], "n/a"),
             "click to see how it is worked out")]
        html(T.cards(cards, EV.confidence_explanation(r)))
    if r["options"]:
        st.subheader("All options compared")
        table = pd.DataFrame([{
            "Option": o["name"], "Eligible": "Yes" if o["eligible"] else "No",
            "Rejection reason": o["reject_reason"] or "",
            "Savings/month (low)": o["savings_low"],
            "Savings/month (expected)": o["savings_expected"],
            "Savings/month (high)": o["savings_high"], "12-month net": o["net_benefit_12m"],
            "Payback (months)": o["payback_months"], "Effort (h)": f"{o['effort_hours']:g}",
            "Risk (1-5)": o["risk"], "Runtime, end to end (min)": o["runtime_minutes"],
            "Note": o["note"]} for o in r["options"]])
        html(T.table(table.dropna(axis=1, how="all")))


def explore_scenario():
    asked = st.query_params.get("scenario", "1")
    default = int(asked) - 1 if asked.isdigit() and 1 <= int(asked) <= 21 else 0
    number = st.selectbox("Scenario", list(S.SCENARIOS), index=default,
                          format_func=lambda n: f"{n}. {S.SCENARIOS[n]}")
    info = E.EXPLAIN[number]
    found = [r for r in results if r["scenario"] == number]
    needs = (f"**Also needs** `{info['supplementary']}`, which is **not** a system table."
             if info["supplementary"] else "**System tables are enough** to detect it.")
    st.markdown(text(
        f"1. **What it is:** {info['what']}\n"
        f"2. **Where to look:** {info['tables'].rstrip('.')}. {needs}\n"
        f"3. **How it is identified:** {info['rule']}\n"
        f"4. **Possible recommendations:** {info['fixes']}\n"
        f"5. **In your data:** " + ("; ".join(outcome(r) for r in found) or "not found") + "."))

    view, measures, sql, names = scenario_view(number, found)
    signal_chart(view, info["chart"])
    st.caption("Hover for values, drag to zoom, double-click to reset. Orange is flagged; "
               "dashed lines are thresholds." + (f" {info['note']}" if info["note"] else ""))

    jobs = list(view.resource)  # scenarios 2 to 15 return one row per job
    if 2 <= number <= 15 and jobs:
        st.subheader("Look at one job over time")
        first = next((r["resource_id"] for r in found if r["resource_id"] in jobs), jobs[0])
        job = st.selectbox("Job", sorted(jobs), index=sorted(jobs).index(first),
                           format_func=lambda i: names.get(i, i), key=f"history_job_{number}")
        history = run_history(str(path), path.stat().st_mtime, job)
        column, title = {12: ("setup_minutes", "Setup minutes per run"),
                         15: ("failed_attempts", "Failed attempts per run")}.get(
            number, ("run_minutes", "Execution minutes per run"))
        figure = go.Figure(go.Scatter(x=history.started, y=history[column], mode="markers",
                                      marker=dict(color=palette["blue"], size=6),
                                      hovertemplate="%{x|%d %b %H:%M}: %{y:.1f}<extra></extra>"))
        changed = Source(S.db_path()).query(
            f"SELECT deployed_at FROM sim.code_changes WHERE job_id = '{job}'")
        for when in changed.deployed_at:
            figure.add_vline(x=when, line_dash="dash", line_color=palette["orange"])
        chart(figure, 320, title)
        if len(changed):
            st.caption("The orange dashed line marks a recorded code change.")

    with st.expander("How to identify it: the query behind the chart"):
        html(T.code(sql))
        st.caption("Dates are filled in from this data. Locally, get_data.py accepts the "
                   "system. names. Not tested on a real Databricks workspace.")
    with st.expander("Query result"):
        html(T.table(view[["shown", "status", *measures]].rename(columns={"shown": "resource"})))


# ---------------------------------------------------------------- load the data
out, problem = None, None
path = S.db_path()
try:
    out = load(str(path), path.stat().st_mtime if path.exists() else 0.0)
except (DataError, FileNotFoundError) as error:
    problem = str(error)

# ---------------------------------------------------------------- top bar
left, middle, right = st.columns([6, 1.9, 1.6], vertical_alignment="center")
if out:
    through = out["through"]
    left.markdown(
        f'<div class="ck-source"><span class="ck-dot"></span><span>Reading '
        f'{out["source_path"]} · simulated · through {through:%d %b %Y %H:%M} UTC</span></div>',
        unsafe_allow_html=True)
else:
    left.markdown('<div class="ck-source"><span>No data loaded</span></div>',
                  unsafe_allow_html=True)
st.session_state["theme_widget"] = mode.title()
middle.segmented_control("Theme", ["Light", "Dark"], key="theme_widget", on_change=set_theme,
                         label_visibility="collapsed")
reload_clicked = right.button("Reload data", icon=":material/refresh:", width="stretch",
                              help="Generates the simulated system tables up to now (about a "
                                   "minute) and refreshes this page.")
if reload_clicked:
    with st.spinner("Generating system tables up to now. This takes about a minute..."):
        succeeded, message = R.refresh_data()
    if succeeded:
        st.cache_data.clear()
        st.session_state["flash"] = ("ok", message)
        st.rerun()
    html(T.note("bad", message))
flash = st.session_state.pop("flash", None)
if flash and out:
    until = f"{out['through']:%d %b %Y %H:%M}"
    html(T.note(flash[0], f"{flash[1]} Cost data now runs through {until} UTC."))
if problem:
    html(T.note("bad", problem + " Use Reload data to generate it."))
    st.stop()

results, costs, flags = out["results"], out["costs"], out["flags"]
ranked = sorted((r for r in results if r["track"] == "savings"), key=lambda r: r["rank"])

def go_to(page_name):
    st.session_state["page"] = page_name


if "page" not in st.session_state:
    asked = st.query_params.get("page")
    st.session_state["page"] = asked if asked in PAGES else PAGES[0]
page = st.session_state["page"]


def nav_radio(label_text, options, key, hidden=False):
    """One group of sidebar pages. Only the group that holds the current page has a selection."""
    wanted = page if page in options else None
    if st.session_state.get(key) != wanted:
        st.session_state.pop(key, None)
    return st.sidebar.radio(
        label_text, options, index=options.index(wanted) if wanted else None, key=key,
        format_func=lambda name: f"{PAGE_ICONS[name]} {name}",
        label_visibility="collapsed" if hidden else "visible",
        on_change=lambda: go_to(st.session_state[key]))


nav_radio("Page", MAIN_PAGES, "nav_main")
st.sidebar.caption("More")
nav_radio("More pages", MORE_PAGES, "nav_more", hidden=True)
st.sidebar.caption("Simulated data. Prices and savings are invented. Databricks cost only.")
st.title(page)

# ---------------------------------------------------------------- Cost overview
if page == "Cost overview":
    c1, c2, c3 = st.columns(3)
    days = pick(c1, "Date range", list(O.RANGES), "ov_range", 30, format_func=O.RANGES.get)
    department = pick(c2, "Department", O.departments(costs), "ov_department", O.ALL_DEPARTMENTS)
    period, start, end = O.date_window(costs, days)
    workload = pick(c3, "Workload type", O.workload_options(period, department), "ov_type",
                    O.ALL_TYPES)
    rows = O.select(period, department, workload)
    last_day = costs.usage_date.max()
    partial = last_day if through < last_day + pd.Timedelta(days=1) else None
    caption = f"{start:%d %b %Y} to {end:%d %b %Y}."
    if partial is not None:
        caption += f" {partial:%d %b} is a partial day: data runs through {through:%H:%M} UTC."
    st.caption(caption)

    savings, unpriced = O.potential_savings(flags, department, workload)
    untagged = float(rows[rows.department == NO_TEAM].cost.sum())
    k1, k2, k3 = st.columns(3)
    k1.markdown(T.kpi("Total cost spent", money(rows.cost.sum()),
                      help_text="Databricks cost for the selected date range, department and "
                                "workload type."), unsafe_allow_html=True)
    k2.markdown(T.kpi(
        "Potential savings (monthly estimate)", f"{money(savings)}/mo",
        f"{unpriced} flagged resource(s) have no dollar estimate" if unpriced else "",
        "From waste flags, one per resource. A snapshot: it follows department and workload "
        "type, not the date range. Untagged spend is not counted here unless the resource is also "
        "wasting money (for example an idle cluster); missing tags are a governance finding "
        "with no dollar saving."), unsafe_allow_html=True)
    k3.markdown(T.kpi(
        "Untagged spend", money(untagged),
        f"{untagged / rows.cost.sum():.1%} of total cost" if rows.cost.sum() > 0 else "",
        "Cost with no team tag, for the selected date range, department and workload type. "
        "It is shown separately and is not part of Potential savings."), unsafe_allow_html=True)

    if rows.empty:
        html(T.note("info", "No spend for these filters."))
    else:
        st.subheader("Spend over time")
        daily = O.daily_spend(rows, start, end)
        # Weekly points use whole Monday-to-Sunday weeks, so the first week is not cut short by
        # the date filter (the data before it exists); only the newest week can be incomplete.
        wk_start = max(costs.usage_date.min(), O.week_start(start)) if O.time_kind(days) == "week" \
            else start
        wk_rows = O.select(costs[costs.usage_date >= wk_start], department, workload)
        over_time, incomplete, spans, kind = O.spend_over_time(
            wk_rows, wk_start, end, days, partial if partial in daily.index else None)
        chart(C.spend_figure(over_time, mode, kind, incomplete, spans, through), 320,
              f"USD per {kind}")
        whole_note = ("The first week includes days before the date range so that it is a whole "
                      "week. " if kind == "week" and wk_start < start else "")
        every = ("Each point is a calendar week (Monday to Sunday). " if kind == "week" else "")
        st.caption(f"{every}Red: spend rose from the previous {kind}. Green: it fell or stayed "
                   f"the same. A hollow marker is a partial {kind} (not all of its days are in yet); the dotted "
                   f"line leads to it without counting it as a rise or fall. "
                   f"{whole_note}The vertical axis starts "
                   f"above $0 so changes are visible.")
        left_col, right_col = st.columns(2)
        with left_col:
            st.subheader("Spend by department")
            plan = O.department_plan(costs)
            buckets = O.department_over_time(
                rows, start, end, days, plan, partial if partial in daily.index else None)
            EC.stacked_bar(buckets, plan, mode, palette)
            unit = O.bucket_kind(days)
            note = " (Monday to Sunday)" if unit == "week" else ""
            st.caption(f"With respect to the selected filters. Each row is a {unit}{note}.")
        with right_col:
            st.subheader("Spend by workload type")
            types = O.spend_by(rows, "workload_type")
            chart(go.Figure(go.Pie(
                labels=types.index, values=types.values, hole=0.6, sort=False,
                marker=dict(colors=[T.TYPE_COLORS[t] for t in types.index]),
                textinfo="percent", textposition="inside",
                hovertemplate="%{label}: $%{value:,.0f} (%{percent})<extra></extra>")), 360)
            missing = [t for t in O.TYPE_ORDER if t not in set(costs.workload_type)]
            if missing:
                st.caption("No usage in the system tables for: " + ", ".join(missing) + ".")
        with st.expander("Table view"):
            html(T.table(rows.groupby(["department", "workload_type"], as_index=False).cost.sum()
                         .sort_values("cost", ascending=False)))
            st.caption("Spend by department, by " + unit + " (as in the chart):")
            html(T.table(buckets.reset_index(names="Period")))

# ---------------------------------------------------------------- Findings
elif page == "Findings":
    TRACKS = {"urgent": "Urgent", "savings": "Savings", "review": "Review",
              "governance": "Governance", "deferred": "On hold"}
    state = st.session_state
    if "fd_selected" not in state:
        state["fd_selected"] = st.query_params.get("finding")
    st.caption("Urgent: a job missing its deadline. Savings: a fix with an estimated saving. "
               "Review: a problem with no dollar saving claimed. Governance: untagged cost. "
               "On hold: waiting for another fix first.")
    named = sorted({r["department"] for r in results} - {"No team tag"}, key=str.lower)
    departments = ["All departments", *named,
                   *(["No team tag"] if any(r["department"] == "No team tag" for r in results)
                     else [])]
    tracks = ["All tracks", *[k for k in TRACKS if any(r["track"] == k for r in results)]]
    types = ["All types", *[k for k in O.TYPE_ORDER
                            if any(r["workload_type"] == k for r in results)]]
    f1, f2, f3 = st.columns(3)
    want_department = pick(f1, "Department", departments, "fd_department", "All departments")
    want_track = pick(f2, "Track", tracks, "fd_track", "All tracks",
                      format_func=lambda k: TRACKS.get(k, k))
    want_type = pick(f3, "Workload type", types, "fd_type", "All types")
    shown = [r for r in results
             if want_department in ("All departments", r["department"])
             and want_track in ("All tracks", r["track"])
             and want_type in ("All types", r["workload_type"])]
    st.caption(f"Showing {len(shown)} of {len(results)} findings.")
    if not shown:
        html(T.note("info", "No findings match these filters. Choose different filters."))
        st.stop()

    by_id = {r["finding_id"]: r for r in shown}
    selected = state.get("fd_selected") if state.get("fd_selected") in by_id else None
    clicked = FT.table(FT.make_rows(shown, TRACKS, money), selected, palette)
    if clicked and clicked.get("n") != state.get("fd_handled"):  # a new click on a row
        state["fd_handled"] = clicked["n"]
        state["fd_selected"] = selected = clicked["id"]
        state["fd_scroll"] = True
        st.query_params["finding"] = clicked["id"]

    def close_details():
        state["fd_selected"] = None
        st.query_params.pop("finding", None)

    def open_in_recommendations():
        state["rec_finding"] = state["fd_selected"]
        go_to("Recommendations")

    if selected:
        r = by_id[selected]
        st.subheader(f"{r['finding_id']} · {r['resource_name']} · {r['scenario_name']}",
                     anchor="finding-details")
        st.caption(f"{r['department']} · {r['workload_type']} · {TRACKS[r['track']]}")
        b1, b2, _ = st.columns([1, 2, 3])
        b1.button("Close", icon=":material/close:", on_click=close_details, width="stretch")
        b2.button("Open on the Recommendations page", icon=":material/lightbulb:",
                  on_click=open_in_recommendations, width="stretch")

        info = E.EXPLAIN[r["scenario"]]
        st.markdown(text(f"**What this finding means.** {info['what']} "
                         f"**How it is identified:** {info['rule']}"))
        st.header("Recommendation")
        show_recommendation(r)

        view, measures, sql, names = scenario_view(
            r["scenario"], [x for x in results if x["scenario"] == r["scenario"]])
        items = EV.describe(r, view)
        extra = EV.setup_comparison(r)
        if extra:
            items.append(extra)
        late = next((u for u in out["urgent"] if u["finding"] and u["finding"]["finding_id"] ==
                     r["finding_id"]), None)
        if late:
            items = EV.deadline_items(late) + items
        st.subheader("More detail")
        with st.expander("Evidence: what was measured and how to read it"):
            summary = EV.plain_summary(r)
            if summary:
                html(T.note("info", "**In plain words.** " + summary))
            st.caption("Click the (i) beside an item to see what it means, how it was measured "
                       "and the rule that flagged it.")
            html("".join(EV.row_html(item) for item in items))
        with st.expander("The query behind this evidence"):
            used = sorted(set(re.findall(r"\b(?:system|sim)\.[a-z_]+(?:\.[a-z_]+)?", sql)))
            html(T.note("info", "**What this query does.** It reads the usage records Databricks "
                                f"keeps ({', '.join(used)}) and works out the same measure for every "
                                f"resource. A resource is flagged when: {info['rule']}"))
            st.caption("The query exactly as it runs. Blue words are SQL commands, underlined names "
                       "are the tables it reads, green is text and orange is a number. It gives one "
                       "row per resource with its result in the column called value. Dates are "
                       "filled in from this data. Not tested on a real Databricks workspace.")
            html(T.sql(sql))
        if state.pop("fd_scroll", False):  # after a click, bring the details into view once
            components.html(
                "<script>(function(){var tries=0;function go(){var el=window.parent.document"
                ".getElementById('finding-details');if(el){el.scrollIntoView({behavior:'smooth',"
                "block:'start'});}else if(tries++<30){setTimeout(go,100);}}setTimeout(go,150);"
                f"}})();/* {clicked['n'] if clicked else ''} */</script>", height=0)

# ---------------------------------------------------------------- Recommendations
elif page == "Recommendations":
    chosen_id = st.session_state.get("rec_finding")
    start_at = next((i for i, x in enumerate(results) if x["finding_id"] == chosen_id), 0)
    r = st.selectbox("Finding", results, index=start_at, format_func=label)
    show_recommendation(r)

# ---------------------------------------------------------------- Priority
elif page == "Priority":
    st.subheader("1. Urgent: jobs missing their deadline")
    for u in out["urgent"]:
        name = u["finding"]["resource_name"] if u["finding"] else u["job_id"]
        html(T.note("bad", f"**{u['rank']}. {name}** (business impact {u['business_impact']}). "
                           f"{u['action']}"))
    if not out["urgent"]:
        st.write("No job is currently missing its deadline.")
    st.caption("Ordered by business impact, then by how far over. Not affected by the weights.")

    st.subheader("2. Savings ranking (TOPSIS)")
    columns = st.columns(len(CRITERIA))
    weights = {k: c.slider(k.replace("_", " "), 0.0, 1.0, S.WEIGHTS[k], 0.05)
               for k, c in zip(CRITERIA, columns)}
    if not sum(weights.values()):
        html(T.note("warn", "Set at least one weight above zero."))
    else:
        scores = topsis([r["criteria"] for r in ranked], weights)
        html(T.table(pd.DataFrame([{
            "Rank": n, "Finding": label(ranked[i]), "Fix": ranked[i]["chosen"]["name"],
            "Score": f"{float(scores[i]):.3f}",
            "Savings/month": round(ranked[i]["chosen"]["savings_expected"]),
            "Effort (h)": f"{ranked[i]['chosen']['effort_hours']:g}",
            "Rank by savings per effort hour": ranked[i]["simple_rank"],
            "Stays top 5 under ±20% weights": f"{ranked[i]['stability']:.0%}"
            if "stability" in ranked[i] else "Not in default top 5"}
            for n, i in enumerate(order(scores), 1)])))

    st.subheader("3. Governance: untagged cost (last 30 days)")
    html(T.table(pd.DataFrame([{
        "Rank": r["rank"], "Resource": r["resource_name"],
        "Untagged cost": round(r["untagged_cost"], 2)}
        for r in sorted((x for x in results if x["track"] == "governance"),
                        key=lambda x: x["rank"])])))
    st.subheader("4. Review: no dollar saving claimed, or waiting on another fix")
    for r in (x for x in results if x["track"] in ("review", "deferred")):
        st.markdown(text(f"- **{label(r)}** - {r['justification']}"))
    with st.expander("Deduplicated waste flags (one row per resource)"):
        html(T.table(flags))

# ---------------------------------------------------------------- Scenarios and assumptions
else:
    explore, everything, assumptions = st.tabs(["Explore a scenario", "All scenarios",
                                                "Assumptions"])
    with explore:
        explore_scenario()
    with everything:
        html(T.table(pd.DataFrame([{
            "#": n, "Scenario": name,
            "Detected with": "Needs extra data" if E.EXPLAIN[n]["supplementary"]
            else "System tables only",
            "Resources found": ", ".join(r["resource_name"] for r in results
                                         if r["scenario"] == n) or "None",
            "Outcome": ", ".join(sorted({r["track"] for r in results if r["scenario"] == n}))
            or "Not detected"} for n, name in S.SCENARIOS.items()])))
    with assumptions:
        html(T.note("warn", "The data and the detection rules were written together. Finding "
                            "the simulated problems does not show real-world accuracy. "
                            "Savings are estimates."))
        import json
        for title, values in (("Detection thresholds", S.DETECT), ("Fix assumptions", S.ASSUME),
                              ("TOPSIS weights (placeholders)", S.WEIGHTS)):
            st.subheader(title)
            html(T.code(json.dumps({k: list(v) if isinstance(v, tuple) else v
                                    for k, v in values.items()}, indent=1)))
