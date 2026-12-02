"""Expected values come from direct SQL on the tables, not from the app's own helpers.
The ground truth file is read only here."""
import json
import sys
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP.parent / "sandbox")]

from datagen.build import build  # noqa: E402  (only to create a fixed test database)

from finops import overview as O  # noqa: E402
from finops.pipeline import run  # noqa: E402
from finops.prioritize import topsis  # noqa: E402

NOW = datetime(2026, 11, 30, 15, 20)
TYPES = {"JOBS": "Jobs", "ALL_PURPOSE": "All-purpose clusters", "SQL": "SQL warehouses"}


@pytest.fixture(scope="session")
def db(tmp_path_factory):
    return build(42, NOW, tmp_path_factory.mktemp("app") / "t.duckdb")


@pytest.fixture(scope="session")
def out(db):
    return run(db)


@pytest.fixture(scope="session")
def truth_costs(db):
    with duckdb.connect(str(db), read_only=True) as con:
        frame = con.execute("""
            SELECT u.usage_date AS day, coalesce(u.custom_tags['team'], 'No team tag') AS team,
                   u.billing_origin_product AS product,
                   CAST(sum(u.usage_quantity * p.pricing."default") AS DOUBLE) AS cost
            FROM billing.usage u JOIN billing.list_prices p USING (sku_name)
            GROUP BY ALL""").df()
    frame["day"] = pd.to_datetime(frame.day)
    frame["type"] = frame["product"].map(TYPES)
    return frame


def named_departments(costs):
    """The 7 biggest departments by spend over all the data (the rest are grouped)."""
    totals = costs[costs.team != "No team tag"].groupby("team").cost.sum()
    return list(totals.sort_values(ascending=False).index[:7])


def buckets(costs, days):
    """(bucket starts, kind) the spend-over-time chart should show: days for 7 days, calendar
    weeks (Monday to Sunday) for longer ranges. Worked out from the raw data."""
    end = costs.day.max()
    window = pd.date_range(max(costs.day.min(), end - pd.Timedelta(days=days - 1)), end)
    if days <= 7:
        return list(window), "day"
    return sorted({d - pd.Timedelta(days=d.weekday()) for d in window}), "week"


def expected(costs, days=30, department=O.ALL_DEPARTMENTS, workload=O.ALL_TYPES):
    rows = costs[costs.day > costs.day.max() - pd.Timedelta(days=days)]
    if department != O.ALL_DEPARTMENTS:
        rows = rows[rows.team == department]
    return rows if workload == O.ALL_TYPES else rows[rows["type"] == workload]


@pytest.fixture
def page(db, out, monkeypatch):
    monkeypatch.setenv("FINOPS_DB", str(db))

    def open_page(name="Cost overview", **params):
        at = AppTest.from_file(str(APP / "dashboard.py"), default_timeout=300)
        at.query_params["page"] = name
        for key, value in params.items():
            at.query_params[key] = value
        return ok(at.run())
    return open_page


def ok(at):
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error
    return at


def box(at, label):
    return next(s for s in at.selectbox if s.label == label)


def choose(at, label, value):
    return ok(box(at, label).set_value(value).run())


def figures(at):
    return [json.loads(c.proto.spec) for c in at.get("plotly_chart")]


def charts(at):
    """First trace of each chart, except the spend chart, which has several."""
    return [f["data"][0] for f in figures(at)]


def component_args(at):
    return json.loads(at.get("component_instance")[0].proto.json_args)


def by_series(args):
    return {s["name"]: s["values"] for s in args["series"]}


def trace(figure, name):
    return next(t for t in figure["data"] if t.get("name") == name)


def numbers(raw):
    if isinstance(raw, dict):
        import base64

        import numpy as np
        return np.frombuffer(base64.b64decode(raw["bdata"]), dtype=raw["dtype"]).tolist()
    return list(raw)


def page_html(at):
    return "".join(m.value for m in at.markdown)


def kpi(at, label):
    import re
    from html import unescape
    found = re.search(r'ck-kpi-label">' + re.escape(label) + r'[^<]*</div><div '
                      r'class="ck-kpi-value">([^<]*)</div>', page_html(at))
    return unescape(found.group(1))


# ---- engine -----------------------------------------------------------------
def test_all_21_scenarios_are_found_on_the_right_resources(db, out):
    answers = json.loads(db.with_name("t_ground_truth.json").read_text())
    want = {(a["scenario"], a["resource_id"]) for a in answers}
    got = {(r["scenario"], r["resource_id"]) for r in out["results"]
           if r["track"] != "deferred"}
    # the repeated statement is recorded against its warehouse in both
    assert got == want


def test_skewed_job_is_not_resized(out):
    assert [r["track"] for r in out["results"]
            if r["scenario"] == 3 and r["resource_id"] == "109"] == ["deferred"]


def test_urgent_jobs_are_late_and_outside_topsis(out):
    assert {u["job_id"] for u in out["urgent"]} == {"109", "112", "114"}
    assert all(u["missed_runs"] >= 3 for u in out["urgent"])
    ranked = {r["resource_id"] for r in out["results"] if r["track"] == "savings"}
    assert "score" not in out["urgent"][0]["finding"]
    assert "109" not in ranked


def test_rejected_options_are_never_chosen(out):
    for r in out["results"]:
        if r["chosen"]:
            assert r["chosen"]["eligible"], r["finding_id"]
        if r["track"] == "savings":
            assert r["chosen"]["savings_expected"] > 0 and r["chosen"]["net_benefit_12m"] > 0


def test_findings_without_evidence_for_savings_claim_none(out):
    for number in (7, 8, 12, 19, 21):
        assert all(r["chosen"] is None for r in out["results"] if r["scenario"] == number)


def test_waste_flags_count_each_resource_once(out):
    flags = out["flags"]
    assert not flags.duplicated(["resource_type", "resource_id"]).any()
    for row in flags.itertuples():
        found = [r["chosen"]["savings_expected"] for r in out["results"]
                 if r["resource_id"] == row.resource_id and r["chosen"]
                 and r["track"] in ("savings", "urgent")
                 and r["chosen"]["savings_expected"] > 0]
        if found:
            assert row.estimated_monthly_savings == pytest.approx(max(found))
        else:
            assert pd.isna(row.estimated_monthly_savings)


def test_topsis_adding_a_finding_does_not_reorder_others():
    a = dict(monthly_savings=600, effort_hours=8, risk=2, confidence=1,
             business_impact=5, waste_growth=1)
    b = dict(a, monthly_savings=300, effort_hours=1, confidence=2, waste_growth=0)
    assert topsis([a, b, dict(a, monthly_savings=15000)])[:2] == pytest.approx(topsis([a, b]))


# ---- cost overview ----------------------------------------------------------
def test_each_page_has_an_icon_in_the_sidebar(page):
    at = page()
    options = [o for radio in at.sidebar.radio for o in radio.options]
    assert len(options) == 5
    assert all(o.startswith(":material/") and o.count(":") == 2 for o in options)
    assert len({o.split(" ")[0] for o in options}) == 5  # a different icon for each page
    # the radio circle is hidden
    from finops import theme as T
    assert "stRadioOption" in T.css("light") and "display: none" in T.css("light")


def test_recommendations_is_a_secondary_page(page):
    at = page()
    main, more = at.sidebar.radio
    assert [o.split(" ", 1)[1] for o in main.options] == [
        "Cost overview", "Findings", "Priority", "Scenarios and assumptions"]
    assert [o.split(" ", 1)[1] for o in more.options] == ["Recommendations"]
    assert main.value == "Cost overview" and more.value is None
    at = ok(more.set_value("Recommendations").run())  # reachable when someone wants it
    assert at.title[0].value == "Recommendations"
    main, more = at.sidebar.radio
    assert more.value == "Recommendations" and main.value is None  # only one page is selected
    at = ok(main.set_value("Findings").run())
    assert at.title[0].value == "Findings" and at.sidebar.radio[1].value is None


def test_only_the_three_filters(page):
    at = page()
    assert [s.label for s in at.selectbox] == ["Date range", "Department", "Workload type"]
    assert not at.multiselect
    assert box(at, "Date range").options == list(O.RANGES.values())


def test_options_come_from_the_data_for_every_department_and_range(page, truth_costs):
    at = page()
    names = box(at, "Department").options
    assert set(names[1:]) == set(truth_costs.team)
    for days in (7, 180):
        at = choose(at, "Date range", days)
        for department in names:
            at = choose(at, "Department", department)
            spend = expected(truth_costs, days, department).groupby("type").cost.sum()
            assert box(at, "Workload type").options == [O.ALL_TYPES] + [
                t for t in O.TYPE_ORDER if spend.get(t, 0) > 0]


def test_options_follow_the_date_range():
    frame = pd.DataFrame(dict(
        usage_date=pd.to_datetime(["2026-01-01", "2026-01-30"]), cost=[5.0, 5.0],
        department=["a", "a"], workload_type=["SQL warehouses", "Jobs"]))
    assert O.workload_options(O.date_window(frame, 7)[0], "a") == [O.ALL_TYPES, "Jobs"]
    assert O.workload_options(O.date_window(frame, 90)[0], "a") == [
        O.ALL_TYPES, "Jobs", "SQL warehouses"]


def test_unavailable_choice_resets_and_stays_reset(page):
    at = choose(page(), "Workload type", "SQL warehouses")
    at = choose(at, "Department", "sales")
    assert box(at, "Workload type").value == O.ALL_TYPES
    at = choose(at, "Department", O.ALL_DEPARTMENTS)
    assert box(at, "Workload type").value == O.ALL_TYPES


def test_changed_options_create_a_new_dropdown(page):
    """The browser keeps a reused dropdown's old value and sends it back after a reset
    (seen in a real browser; this test host does not reproduce that)."""
    at = choose(page(), "Workload type", "SQL warehouses")
    before = box(at, "Workload type").id
    at = choose(at, "Department", "sales")  # different options
    assert box(at, "Workload type").id != before


def test_dropdown_default_matches_selected_value(page):
    at = choose(page(), "Date range", 90)
    for widget in at.selectbox:
        assert widget.proto.options[widget.proto.default] == widget.format_func(widget.value)


@pytest.mark.parametrize("days,department,workload", [
    (30, O.ALL_DEPARTMENTS, O.ALL_TYPES), (7, "analytics", O.ALL_TYPES),
    (180, O.ALL_DEPARTMENTS, "SQL warehouses"), (90, "No team tag", O.ALL_TYPES),
    (30, "analytics", "Jobs")])
def test_kpis_and_charts_follow_filters(page, out, truth_costs, days, department, workload):
    at = choose(page(), "Date range", days)
    at = choose(at, "Department", department)
    at = choose(at, "Workload type", workload)
    rows = expected(truth_costs, days, department, workload)
    assert kpi(at, "Total cost spent") == f"${rows.cost.sum():,.0f}"
    flags = out["flags"]
    if department != O.ALL_DEPARTMENTS:
        flags = flags[flags.department == department]
    if workload != O.ALL_TYPES:
        flags = flags[flags.workload_type == workload]
    assert kpi(at, "Potential savings (monthly estimate)") == \
        f"${flags.estimated_monthly_savings.sum():,.0f}/mo"
    spend, workload_chart = figures(at)
    hover = trace(spend, "Spend over time")
    assert len(hover["x"]) == len(buckets(truth_costs, days)[0])
    if days > 7:  # weekly points start on the Monday, which can be before the range
        monday = buckets(truth_costs, days)[0][0]
        whole = truth_costs[truth_costs.day >= max(truth_costs.day.min(), monday)]
        whole = whole if department == O.ALL_DEPARTMENTS else whole[whole.team == department]
        whole = whole if workload == O.ALL_TYPES else whole[whole["type"] == workload]
        assert sum(numbers(hover["y"])) == pytest.approx(whole.cost.sum())
    else:
        assert sum(numbers(hover["y"])) == pytest.approx(rows.cost.sum())
    donut = workload_chart["data"][0]
    stacked = by_series(component_args(at))
    plan = named_departments(truth_costs)
    shown = rows.assign(series=rows.team.where(rows.team.isin(plan) | (rows.team == "No team tag"),
                                               "Other departments"))
    assert {k: sum(v) for k, v in stacked.items()} == pytest.approx(
        shown.groupby("series").cost.sum().to_dict())
    assert donut["type"] == "pie" and donut["hole"] > 0
    assert dict(zip(donut["labels"], numbers(donut["values"]))) == pytest.approx(
        rows.groupby("type").cost.sum().to_dict())


def segments(spend):
    return [s for s in spend["data"] if s.get("fill") == "tozeroy" and s["x"][0] is not None]


def test_spend_over_time_is_weekly_for_30_days_and_red_when_up(page, truth_costs):
    at = page()
    spend = figures(at)[0]
    starts, kind = buckets(truth_costs, 30)
    assert kind == "week"
    # a week is complete if its 7 days exist in the data and it does not hold the partial day;
    # the first week is not cut short by the date filter
    end = truth_costs.day.max()
    full = [w for w in starts if w + pd.Timedelta(days=6) < end]
    per_day = truth_costs.groupby("day").cost.sum()
    weekly = {w: per_day[(per_day.index >= w) & (per_day.index <= w + pd.Timedelta(days=6))].sum()
              for w in full}
    ups = sum(1 for a, b in zip(full[:-1], full[1:]) if weekly[b] > weekly[a])
    downs = len(full) - 1 - ups
    drawn = segments(spend)
    assert (len([t for t in drawn if t["legendgroup"] == "up"]),
            len([t for t in drawn if t["legendgroup"] == "down"])) == (ups, downs)
    for t in drawn:  # each segment joins two consecutive full weeks, coloured by direction
        a, b = pd.Timestamp(t["x"][0][:10]), pd.Timestamp(t["x"][1][:10])
        assert b - a == pd.Timedelta(days=7)
        assert (t["legendgroup"] == "up") == (weekly[b] > weekly[a])
    key = [t["name"] for t in spend["data"] if t.get("legendgroup") and t["x"][0] is None]
    assert key == ["Spend rose from the previous week", "Spend fell or stayed the same"]
    assert not any(t.get("showlegend") for t in drawn)
    colours = {t["legendgroup"]: t["line"]["color"] for t in drawn}
    assert len(colours) == 2 and colours["up"] != colours["down"]  # red and green both appear
    low, high = spend["layout"]["yaxis"]["range"]
    assert 0 < low < min(weekly.values()) and high > max(weekly.values())
    assert spend["layout"]["xaxis"]["type"] == "date"  # otherwise the browser draws nothing
    shown = " ".join(c.value for c in at.caption)
    assert "calendar week" in shown and "Red: spend rose from the previous week" in shown


def test_seven_days_stay_daily(page, truth_costs):
    at = choose(page(), "Date range", 7)
    spend = figures(at)[0]
    starts, kind = buckets(truth_costs, 7)
    assert kind == "day" and len(trace(spend, "Spend over time")["x"]) == 7
    assert len(segments(spend)) == 5  # 6 full days, the newest is partial
    assert "Red: spend rose from the previous day" in " ".join(c.value for c in at.caption)


@pytest.mark.parametrize("days", [90, 180])
def test_long_ranges_are_weekly_too(page, truth_costs, days):
    spend = figures(choose(page(), "Date range", days))[0]
    starts, kind = buckets(truth_costs, days)
    assert kind == "week" and len(trace(spend, "Spend over time")["x"]) == len(starts)


def test_partial_weeks_are_hollow_markers_and_not_coloured(page, truth_costs):
    spend = figures(page())[0]
    starts, _ = buckets(truth_costs, 30)
    partial = trace(spend, "Partial week (not a full week)")
    end = truth_costs.day.max()
    clipped = [w for w in starts if w + pd.Timedelta(days=6) >= end]
    assert sorted(x[:10] for x in partial["x"]) == [str(w.date()) for w in clipped]
    used = {x[:10] for s in segments(spend) for x in s["x"]}
    assert used.isdisjoint(str(w.date()) for w in clipped)
    assert partial["marker"]["symbol"] == "diamond-open"
    assert "partial week" in " ".join(c.value for c in page().caption).lower()


def test_partial_day_is_marked_for_the_daily_view(page):
    spend = figures(choose(page(), "Date range", 7))[0]
    partial = trace(spend, "Partial day (not a full day)")
    assert partial["x"][0].startswith("2026-11-30")
    assert all(not x.startswith("2026-11-30") for s in segments(spend) for x in s["x"])


def test_segment_numbers_are_readable_on_every_colour():
    from finops.echart import COLORS, GREYS, contrast, label_colour
    for mode in ("light", "dark"):
        for fill in [*COLORS[mode], *GREYS[mode].values()]:
            assert contrast(fill, label_colour(fill)) >= 3.0, (mode, fill)


def test_department_colours_are_muted_and_distinct_in_both_modes():
    from finops.echart import COLORS, GREYS
    for mode in ("light", "dark"):
        everything = [*COLORS[mode], *GREYS[mode].values()]
        assert len(set(everything)) == len(everything) == 9


def test_department_rows_are_days_for_7_days(page, truth_costs):
    at = choose(page(), "Date range", 7)
    args = component_args(at)
    assert len(args["rows"]) == 7 and args["rows"][-1].endswith("(partial)")
    totals = [sum(v) for v in zip(*by_series(args).values())]
    per_day = expected(truth_costs, 7).groupby("day").cost.sum()
    assert totals == pytest.approx(per_day.tolist(), abs=0.05)


def test_department_rows_are_calendar_weeks_for_30_days(page, truth_costs):
    args = component_args(page())  # 30 days is the default
    starts, kind = buckets(truth_costs, 30)
    assert kind == "week" and len(args["rows"]) == len(starts) and len(args["rows"]) < 10
    # weekly totals, worked out from the raw data
    rows = expected(truth_costs, 30)
    weekly = rows.groupby(rows.day - pd.to_timedelta(rows.day.dt.day_of_week, unit="D")).cost.sum()
    totals = [sum(v) for v in zip(*by_series(args).values())]
    assert totals == pytest.approx(weekly.reindex(starts, fill_value=0).tolist(), abs=0.05)
    # weeks cut off at the range edge, or holding the partial day, say so
    end = truth_costs.day.max()
    first = end - pd.Timedelta(days=29)
    partial = [w for w in starts if w < first or w + pd.Timedelta(days=6) >= end]
    assert [r.endswith("(partial)") for r in args["rows"]] == [w in partial for w in starts]
    assert all(" – " in r or "(partial)" in r for r in args["rows"])


@pytest.mark.parametrize("days", [90, 180])
def test_department_rows_are_months_for_long_ranges(page, truth_costs, days):
    at = choose(page(), "Date range", days)
    args = component_args(at)
    rows = expected(truth_costs, days)
    months = rows.groupby(rows.day.dt.to_period("M")).cost.sum()
    assert len(args["rows"]) == len(months)
    assert args["rows"][0].startswith(f"{months.index[0]:%b %Y}")
    assert "from" in args["rows"][0] and args["rows"][-1].startswith(f"{months.index[-1]:%b %Y}")
    totals = [sum(v) for v in zip(*by_series(args).values())]
    assert totals == pytest.approx(months.tolist(), abs=0.05)


def test_each_department_has_its_own_colour_that_never_changes(page):
    at = page()
    colours = {s["name"]: s["color"] for s in component_args(at)["series"]}
    assert len(set(colours.values())) == len(colours)
    for change in (lambda a: choose(a, "Date range", 7), lambda a: choose(a, "Date range", 180),
                   lambda a: choose(a, "Workload type", "SQL warehouses")):
        again = {s["name"]: s["color"] for s in component_args(change(at))["series"]}
        assert all(colours[name] == colour for name, colour in again.items())


def test_a_selected_department_is_a_single_series(page):
    at = choose(page(), "Department", "analytics")
    assert [s["name"] for s in component_args(at)["series"]] == ["analytics"]


def test_more_than_seven_departments_are_grouped():
    from finops import overview as O
    names = [f"dept{i}" for i in range(9)]
    costs = pd.DataFrame(dict(department=names, cost=[90, 80, 70, 60, 50, 40, 30, 20, 10]))
    plan = O.department_plan(costs)
    assert plan == names[:7]
    rows = pd.DataFrame(dict(usage_date=pd.to_datetime(["2026-01-01"] * 9), department=names,
                             cost=[1.0] * 9))
    pivot = O.department_over_time(rows, pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-01"),
                                   7, plan)
    assert pivot["Other departments"].iloc[0] == 2.0 and pivot.shape[1] == 8


def test_chart_colours_follow_light_and_dark(page):
    dark = AppTest.from_file(str(APP / "dashboard.py"), default_timeout=300)
    dark.query_params["theme"] = "dark"
    dark.query_params["page"] = "Cost overview"
    dark.run()
    light = component_args(page())
    night = component_args(ok(dark))
    assert light["theme"] != night["theme"]
    assert [s["color"] for s in light["series"]] != [s["color"] for s in night["series"]]


def test_chart_component_is_local_and_unmodified():
    import hashlib
    folder = APP / "components" / "stacked_bar"
    recorded = (folder / "VERSION.txt").read_text()
    digest = hashlib.sha256((folder / "echarts.min.js").read_bytes()).hexdigest().upper()
    assert digest in recorded and "Apache-2.0" in recorded
    assert (folder / "LICENSE").exists() and (folder / "NOTICE").exists()
    page = (folder / "index.html").read_text(encoding="utf-8")
    assert 'focus: "series"' in page and "blur" in page  # hovering one department dims the rest
    assert "confine: true" in page  # the tooltip must not be cut off by the chart box
    assert 'src="echarts.min.js"' in page and "http" not in page.split("<script>")[0]


def test_department_chart_title_and_note(page):
    at = page()
    assert "Spend by department" in [s.value for s in at.subheader]
    assert "Spend by department/team" not in [s.value for s in at.subheader]
    assert "With respect to the selected filters. Each row is a week (Monday to Sunday)." in \
        [c.value for c in at.caption]
    at = choose(at, "Date range", 7)
    assert "With respect to the selected filters. Each row is a day." in \
        [c.value for c in at.caption]
    at = choose(at, "Date range", 90)
    assert "With respect to the selected filters. Each row is a month." in \
        [c.value for c in at.caption]


def test_source_is_shown_at_the_top_left(page, db):
    shown = page_html(page())
    assert 'class="ck-source"' in shown and "Reading" in shown and "simulated" in shown
    assert "through 30 Nov 2026 15:00 UTC" in shown


def test_light_and_dark_toggle(page):
    at = page()
    toggle = at.get("button_group")[0]
    assert toggle.proto.options and [o.content for o in toggle.proto.options] == ["Light", "Dark"]
    assert "--bg:#f6f7fb" in page_html(at) or "--bg:#13151a" in page_html(at)
    dark = AppTest.from_file(str(APP / "dashboard.py"), default_timeout=300)
    dark.query_params["theme"] = "dark"
    dark.query_params["page"] = "Cost overview"
    dark.run()
    assert "--bg:#13151a" in page_html(dark) and "color-scheme: dark" in page_html(dark)
    light = AppTest.from_file(str(APP / "dashboard.py"), default_timeout=300)
    light.query_params["theme"] = "light"
    light.query_params["page"] = "Cost overview"
    light.run()
    assert "--bg:#f6f7fb" in page_html(light)
    # chart colours follow the mode
    assert segments(figures(dark)[0])[0]["line"]["color"] != \
        segments(figures(light)[0])[0]["line"]["color"]


def test_reload_button_regenerates_data_and_refreshes(page, monkeypatch):
    from finops import reload as R
    calls = []
    monkeypatch.setattr(R, "refresh_data", lambda: calls.append(1) or (True, "Data refreshed."))
    at = page()
    next(b for b in at.button if b.label == "Reload data").click()
    at.run()
    assert calls == [1] and not at.exception
    assert "Data refreshed." in page_html(at) and "Cost data now runs through" in page_html(at)


def test_failed_reload_is_reported(page, monkeypatch):
    from finops import reload as R
    monkeypatch.setattr(R, "refresh_data", lambda: (False, "Refresh failed: no disk space"))
    at = page()
    next(b for b in at.button if b.label == "Reload data").click()
    at.run()
    assert "Refresh failed: no disk space" in page_html(at) and not at.exception


def test_refresh_runs_one_at_a_time(monkeypatch, tmp_path):
    from finops import reload as R
    monkeypatch.setattr(R, "LOCK", tmp_path / ".lock")
    assert R._take_lock() and not R._take_lock()
    R.LOCK.unlink()


def test_unknown_products_become_other():
    from finops.data import PRODUCT_TYPES
    assert pd.Series(["UNKNOWN", "MODEL_SERVING"]).map(PRODUCT_TYPES).fillna("Other").tolist() \
        == ["Other", "Other"]


@pytest.mark.parametrize("name", ["Findings", "Recommendations", "Priority",
                                  "Scenarios and assumptions"])
def test_other_pages_render_for_every_finding(page, name):
    at = page(name)
    if at.selectbox:
        for index in range(len(at.selectbox[0].options)):
            ok(at.selectbox[0].select_index(index).run())


TRACK_NAMES = {"urgent": "Urgent", "savings": "Savings", "review": "Review",
               "governance": "Governance", "deferred": "On hold"}


def table_rows(at):
    """The rows the clickable findings table was given."""
    return component_args(at)["rows"]


def table_ids(at):
    return [row["id"] for row in table_rows(at)]


def click_row(monkeypatch, finding_id, n=1):
    """Make the clickable table report a click (the test host cannot click inside it)."""
    from finops import findings_table as FT
    monkeypatch.setattr(FT, "table", lambda rows, selected, palette, key="x": dict(id=finding_id, n=n))


def findings_page(page, finding=None):
    return page("Findings", finding=finding) if finding else page("Findings")


def test_expander_headers_keep_readable_colours_when_hovered():
    from finops import theme as T
    for mode in ("light", "dark"):
        css = T.css(mode)
        assert 'summary:hover' in css and "var(--hover)" in css.split("summary:hover")[1][:300]
        # an open expander that has lost focus must not fall back to Streamlit's own colour
        assert 'details[open] > summary' in css


def test_findings_filters_are_built_from_the_findings(page, out):
    at = findings_page(page)
    results = out["results"]
    assert [s.label for s in at.selectbox] == ["Department", "Track", "Workload type"]
    assert set(box(at, "Department").options[1:]) == {r["department"] for r in results}
    assert box(at, "Department").options[-1] == "No team tag"
    assert set(box(at, "Track").options[1:]) == {TRACK_NAMES[r["track"]] for r in results}
    assert set(box(at, "Workload type").options[1:]) == {r["workload_type"] for r in results}
    assert table_ids(at) == [r["finding_id"] for r in results]
    assert f"Showing {len(results)} of {len(results)} findings." in \
        [c.value for c in at.caption]


@pytest.mark.parametrize("department,track,workload", [
    ("data-eng", "All tracks", "All types"), ("All departments", "urgent", "All types"),
    ("All departments", "All tracks", "SQL warehouses"), ("finance", "savings", "All types"),
    ("All departments", "governance", "All types"), ("data-eng", "urgent", "Jobs")])
def test_findings_table_follows_the_filters(page, out, department, track, workload):
    at = findings_page(page)
    at = choose(at, "Department", department)
    at = choose(at, "Track", track)
    at = choose(at, "Workload type", workload)
    expected_ids = [r["finding_id"] for r in out["results"]
                    if department in ("All departments", r["department"])
                    and track in ("All tracks", r["track"])
                    and workload in ("All types", r["workload_type"])]
    assert expected_ids, "this combination should have findings"
    assert table_ids(at) == expected_ids
    assert f"Showing {len(expected_ids)} of {len(out['results'])} findings." in \
        [c.value for c in at.caption]


def test_findings_with_no_match_say_so(page, out):
    at = findings_page(page)
    at = choose(at, "Department", "ml")
    at = choose(at, "Track", "urgent")  # no urgent finding belongs to ml
    assert not any(r for r in out["results"] if r["department"] == "ml" and r["track"] == "urgent")
    assert "No findings match these filters." in page_html(at) and not at.exception
    assert "Showing 0 of" in " ".join(c.value for c in at.caption)


def test_table_rows_carry_the_text_to_show_and_the_value_to_sort_by(out):
    from finops import findings_table as FT
    rows = FT.make_rows(out["results"], TRACK_NAMES, lambda v: f"${v:,.0f}")
    assert [r["id"] for r in rows] == [r["finding_id"] for r in out["results"]]
    by_id = {r["finding_id"]: r for r in out["results"]}
    for row in rows:
        r = by_id[row["id"]]
        assert row["cells"]["track"] == TRACK_NAMES[r["track"]] and row["tone"]
        has_saving = r["chosen"] and r["chosen"]["savings_expected"] is not None
        assert (row["cells"]["saving"] != "") == bool(has_saving)
        if has_saving:
            assert row["sort"]["saving"] == r["chosen"]["savings_expected"]
        else:
            assert row["sort"]["saving"] < -1e9  # findings without a saving sort last


def test_the_clickable_table_supports_mouse_keyboard_and_sorting():
    page = (APP / "components" / "findings_table" / "index.html").read_text(encoding="utf-8")
    assert '"click"' in page and '"keydown"' in page and '"Enter"' in page and "tabIndex" in page
    assert "streamlit:setComponentValue" in page and "Date.now()" in page  # a repeat click counts
    assert "sortedRows" in page and "aria-selected" in page
    assert "http" not in page.replace("http-equiv", "")  # nothing is loaded from the internet


def test_only_the_table_is_shown_until_a_row_is_clicked(page, out):
    at = findings_page(page)
    assert len(at.get("component_instance")) == 1 and len(table_rows(at)) == len(out["results"])
    assert not at.expander and not at.header
    assert "Recommended fix" not in page_html(at) and "Recommendation" not in \
        [s.value for s in at.subheader]


def test_clicking_a_row_shows_the_full_recommendation_with_evidence_hidden(page, out,
                                                                          monkeypatch):
    from html import escape
    target = next(r for r in out["results"] if r["scenario"] == 9)  # urgent, skewed job
    click_row(monkeypatch, target["finding_id"])
    at = findings_page(page)
    words = page_html(at)
    assert f"{target['finding_id']} · {target['resource_name']} · {target['scenario_name']}" in \
        [s.value for s in at.subheader]
    assert [h.value for h in at.header] == ["Recommendation"]
    assert escape(target["justification"]) in words  # the full reasoning, not a summary
    assert "Recommended fix:" in " ".join(m.value for m in at.markdown)
    for label in ("Expected saving", "Effort", "Confidence"):
        assert f'ck-kpi-label">{label}' in words
    for gone in ("Payback", "12-month net benefit", "Risk"):  # the cards are only these three
        assert f'ck-kpi-label">{gone}' not in words
    assert "Expected monthly savings, with low-to-high range" not in [s.value for s in at.subheader]
    assert not figures(at)  # the savings chart is gone
    assert "All options compared" in [s.value for s in at.subheader]
    for option in target["options"]:
        assert escape(option["name"]) in words  # every option, including rejected ones
    assert any(o["reject_reason"] for o in target["options"])
    # evidence and the charts are accordions, all closed
    assert [e.label for e in at.expander] == [
        "Evidence: what was measured and how to read it", "The query behind this evidence"]
    assert not any(e.proto.expanded for e in at.expander)
    assert "Click the (i) beside an item" in " ".join(c.value for c in at.caption)


def test_after_a_click_the_page_scrolls_to_the_details_once(page, out, monkeypatch):
    target = out["results"][10]["finding_id"]
    click_row(monkeypatch, target, n=7)
    at = findings_page(page)
    scripts = [el.proto.srcdoc for el in at.get("iframe")]
    assert any("finding-details" in s and "scrollIntoView" in s for s in scripts)
    at = ok(at.run())  # any later rerun (a filter, the theme) must not scroll again
    assert not any("finding-details" in el.proto.srcdoc for el in at.get("iframe"))
    assert [s.value for s in at.subheader][0].startswith(target)  # the details stay open


def test_clicking_another_row_replaces_the_details(page, out, monkeypatch):
    first, second = out["results"][0], out["results"][10]
    click_row(monkeypatch, first["finding_id"], n=1)
    at = findings_page(page)
    assert [s.value for s in at.subheader][0].startswith(first["finding_id"])
    click_row(monkeypatch, second["finding_id"], n=2)
    at = ok(at.run())
    assert [s.value for s in at.subheader][0].startswith(second["finding_id"])
    assert any("finding-details" in el.proto.srcdoc for el in at.get("iframe"))  # scrolls again


def test_a_finding_can_be_opened_from_the_page_address(page, out):
    target = out["results"][10]["finding_id"]
    at = findings_page(page, finding=target)
    assert [s.value for s in at.subheader][0].startswith(target)
    assert table_rows(at) and not at.get("iframe")  # opened from a link: no scrolling needed


def test_close_returns_to_just_the_table(page, out):
    at = findings_page(page, finding=out["results"][10]["finding_id"])
    next(b for b in at.button if b.label == "Close").click()
    at = ok(at.run())
    assert not at.expander and not at.header and "finding" not in at.query_params


def test_the_details_follow_the_filters(page, out):
    target = next(r for r in out["results"] if r["scenario"] == 9)
    at = findings_page(page, finding=target["finding_id"])
    assert at.header
    at = choose(at, "Department", "ml")  # the finding is not in this list
    assert not at.header and not at.expander


def test_open_the_finding_on_the_recommendations_page(page, out):
    target = next(r for r in out["results"] if r["scenario"] == 9)
    at = findings_page(page, finding=target["finding_id"])
    next(b for b in at.button if b.label == "Open on the Recommendations page").click()
    at = ok(at.run())
    assert at.title[0].value == "Recommendations"
    assert box(at, "Finding").value["finding_id"] == target["finding_id"]
    assert at.sidebar.radio[1].value == "Recommendations"


def test_the_recommendations_page_shows_the_same_full_recommendation(page, out):
    from html import escape
    target = next(r for r in out["results"] if r["scenario"] == 9)
    at = page("Recommendations")
    at = choose(at, "Finding", target)
    words = page_html(at)
    assert escape(target["justification"]) in words and "All options compared" in \
        [s.value for s in at.subheader]
    assert 'ck-kpi-label">Expected saving' in words


def test_every_evidence_item_of_every_finding_is_explained(out):
    from finops import evidence as EV
    for r in out["results"]:
        for item in EV.describe(r):
            assert item["what"] and item["how"] and item["label"], (r["finding_id"], item["key"])
    # the evidence keys the engine produces are all known, so nothing falls back to a bare label
    produced = {k for r in out["results"] for k in r["evidence"]}
    assert produced <= set(EV.KEYS), produced - set(EV.KEYS)


def test_the_flag_rule_shown_is_the_one_each_finding_actually_meets(out):
    """The explanation quotes the detector's own limits; each flagged finding must satisfy them."""
    from finops import evidence as EV
    checked = 0
    for r in out["results"]:
        for item in EV.describe(r):
            if item["verdict"]:
                assert item["verdict"].startswith("✔"), (r["finding_id"], item["key"], item["value"])
                checked += 1
    assert checked > 20


def test_peer_comparison_uses_resources_that_were_not_flagged(page, out):
    r = next(x for x in out["results"] if x["scenario"] == 9)
    words = page_html(findings_page(page, finding=r["finding_id"]))
    assert "Longest task ÷ typical task: 23" in words
    for heading in ("What it is:", "How it was measured:", "Flag rule:", "Compared with others:"):
        assert f"<b>{heading}</b>" in words
    assert "Flagged when over 5×." in words and "✔ Meets this condition." in words
    assert "typical (median)" in words


def test_evidence_items_are_collapsible_rows_inside_one_accordion(page, out):
    r = next(x for x in out["results"] if x["scenario"] == 9)
    at = findings_page(page, finding=r["finding_id"])
    words = page_html(at)
    assert words.count('<details class="ck-i">') >= len(r["evidence"])
    assert "<details class=\"ck-i\" open" not in words  # each explanation starts hidden
    assert [e.label for e in at.expander].count("Evidence: what was measured and how to read it") == 1


def test_a_late_job_shows_its_deadline_evidence(page, out):
    late = out["urgent"][0]["finding"]
    words = page_html(findings_page(page, finding=late["finding_id"]))
    assert "Deadline: " in words and "Recent runs over the deadline: " in words


def test_every_finding_opens_with_a_recommendation_and_evidence(page, out):
    for r in out["results"]:
        at = findings_page(page, finding=r["finding_id"])
        assert [h.value for h in at.header] == ["Recommendation"], r["finding_id"]
        assert any(e.label.startswith("Evidence: what was measured") for e in at.expander)
    one = next(r for r in out["results"] if r["scenario"] == 20)
    words = page_html(findings_page(page, finding=one["finding_id"]))
    assert "The repeated statement" in words and "SELECT" in words  # long text shown in full


def test_every_scenario_query_shows_what_the_engine_flagged(db, out):
    from finops.data import Source
    from finops.explain import EXPLAIN, signal, sql_for

    source = Source(db)
    assert set(EXPLAIN) == set(range(1, 22))
    for number, info in EXPLAIN.items():
        frame = signal(source, number)
        flagged = {r["resource_id"] for r in out["results"] if r["scenario"] == number}
        assert flagged <= set(frame.resource.astype(str)), number
        # a query uses a supplementary table exactly when the explanation says it does
        assert ("sim." in sql_for(source, number)) == bool(info["supplementary"]), number


@pytest.mark.parametrize("number", range(1, 22))
def test_each_scenario_explains_itself_with_a_chart(page, number):
    at = page("Scenarios and assumptions")
    at = ok(at.selectbox[0].select_index(number - 1).run())
    words = " ".join(m.value for m in at.markdown)
    for heading in ("What it is", "Where to look", "How it is identified",
                    "Possible recommendations", "In your data"):
        assert heading in words
    assert len(at.get("plotly_chart")) >= 1


def test_app_does_not_use_the_previous_application():
    source = "".join(p.read_text(encoding="utf-8") for p in
                     [APP / "dashboard.py", *(APP / "finops").glob("*.py")])
    for forbidden in ("finops-cost-cockpit", "demo_data", "cockpit", "ground_truth.json",
                      "import datagen", "from datagen"):
        assert forbidden not in source


@pytest.mark.parametrize("days", [30, 90])
def test_the_first_week_is_a_whole_week_not_cut_by_the_date_filter(page, truth_costs, days):
    spend = figures(choose(page(), "Date range", days))[0]
    starts, _ = buckets(truth_costs, days)
    monday = starts[0]
    assert monday >= truth_costs.day.min()  # the data for the whole week exists
    line = trace(spend, "Spend over time")
    assert line["x"][0][:10] == str(monday.date())
    per_day = truth_costs.groupby("day").cost.sum()
    whole = per_day[(per_day.index >= monday) & (per_day.index <= monday + pd.Timedelta(days=6))]
    assert float(line["y"][0]) == pytest.approx(float(whole.sum()))  # all 7 days
    partial = trace(spend, "Partial week (not a full week)")
    assert str(monday.date()) not in [x[:10] for x in partial["x"]]  # so no hollow marker


def test_untagged_spend_is_shown_beside_potential_savings(page, truth_costs):
    at = page()
    rows = expected(truth_costs, 30)
    untagged = rows[rows.team == "No team tag"].cost.sum()
    shown = kpi(at, "Untagged spend")
    assert shown == f"${untagged:,.0f}" or shown == f"${untagged:,.2f}"
    assert [m for m in at.markdown if "Untagged spend" in m.value]
    at = choose(at, "Department", "finance")
    assert kpi(at, "Untagged spend") in ("$0", "$0.00")  # a named team has no untagged spend

def test_comparison_and_daily_cost_sections_are_gone(page, out):
    at = findings_page(page, finding=out["results"][10]["finding_id"])
    labels = [e.label for e in at.expander]
    assert "Compare with other resources" not in labels
    assert "Daily cost billed to this resource" not in labels


def test_every_finding_has_an_in_plain_words_paragraph(page, out):
    from finops import evidence as EV
    jargon = ("percentile", "median", "DBU", "TOPSIS", "p95", "p90", "skew ratio")
    for r in out["results"]:
        text = EV.plain_summary(r)
        assert 150 < len(text) < 600 and 2 <= text.count(". ") + 1 <= 3, (r["finding_id"], text)
        assert r["resource_name"] in text and not any(j in text for j in jargon), text
        assert "{" not in text and " nan" not in text.lower() and "None" not in text
    one = out["results"][10]
    words = page_html(findings_page(page, finding=one["finding_id"]))
    assert "In plain words." in words and "In plain words" in words.split("Evidence")[0] + words

def test_evidence_explanations_hide_behind_a_small_info_icon(page, out):
    r = next(x for x in out["results"] if x["scenario"] == 9)
    words = page_html(findings_page(page, finding=r["finding_id"]))
    assert words.count('class="ck-i-icon"') >= len(r["evidence"])
    assert 'class="ck-details"' not in words  # the old boxed rows are gone
    # the line itself shows only label and value; the explanation sits inside the closed element
    line, rest = words.split('<span class="ck-i-text">Longest task', 1)[1].split("</summary>", 1)
    assert "What it is" not in line and "What it is" in rest.split("</details>")[0]


def test_the_query_is_readable_and_explained(page, out):
    from finops import theme as T
    r = next(x for x in out["results"] if x["scenario"] == 9)
    words = page_html(findings_page(page, finding=r["finding_id"]))
    assert "What this query does." in words and '<span class="kw">SELECT</span>' in words
    assert 'class="tbl">system.lakeflow.job_task_run_timeline' in words
    assert '<span class="str">' in words and '<span class="num">' in words
    shown = T.sql("SELECT median(x) FROM system.a.b WHERE y < 5 AND z = 'q' <script>")
    assert "&lt;script&gt;" in shown and "<script>" not in shown  # text is escaped, not run

def test_confidence_card_opens_to_explain_the_rating(page, out):
    from finops import evidence as EV
    for r in out["results"]:
        if not r["chosen"]:
            continue
        level = {1: "Low", 2: "Medium", 3: "High"}[r["confidence"]]
        parts = EV.confidence_explanation(r)
        joined = " ".join(text for _, text in parts)
        assert f"Why {level}." in joined and "How wide the estimate is." in joined, r["finding_id"]
        assert "Where it is used." in joined and "How the rating works." in joined
        assert "None" not in joined and "nan" not in joined.lower().split()
    r = next(x for x in out["results"] if x["scenario"] == 9)
    words = page_html(findings_page(page, finding=r["finding_id"]))
    card = words.split('<details class="ck-card-open">')[1].split("</details>")[0]
    assert 'ck-kpi-label">Confidence' in card and "Why Low." in card
    assert "<details class=\"ck-card-open\" open" not in words  # closed until clicked
    spread = (r["chosen"]["savings_high"] - r["chosen"]["savings_low"]) / 2 / r["chosen"]["savings_expected"]
    assert f"{spread:.0%}" in card


def test_only_the_confidence_card_is_clickable(page, out):
    r = next(x for x in out["results"] if x["scenario"] == 9)
    words = page_html(findings_page(page, finding=r["finding_id"]))
    assert words.count('class="ck-card-open"') == 1