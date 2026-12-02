from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from engine.detect import idle_stretches
from engine.evaluate import evaluate
from engine.generate import generate
from engine.pipeline import run
from engine.prioritize import topsis
from engine.recommend import choose, option
from engine.urgent import apply_urgency


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("sandbox")
    db, truth = generate(42, tmp / "s.duckdb", tmp / "t.json")
    return run(db), truth


def test_billing_matches_billed_time(built):
    """DBUs for each job cluster equal run hours times its DBU rate."""
    data = built[0]["data"]
    for cid in data.clusters[data.clusters.cluster_source == "JOB"].index:
        hours = data.runs[data.runs.cluster_id == cid].minutes.sum() / 60
        billed = data.usage[data.usage.cluster_id == cid].dbu.sum()
        assert billed == pytest.approx(hours * data.dbu_per_hour(cid), rel=1e-4)


def test_injected_scenarios_are_found(built):
    score = evaluate(built[0]["results"], built[1])
    assert score["missed"] == [] and score["false_alarms"] == []
    assert score["root_cause_accuracy"] == 1.0


def test_skewed_cluster_is_not_resized(built):
    out = built[0]
    assert "C-J01" in {d["cluster_id"] for d in out["deferred"]}
    assert not any(r["type"] == "oversized_cluster" and r["cluster_id"] == "C-J01"
                   for r in out["results"])


def test_deadline_breach_is_urgent_and_outside_topsis(built):
    results = built[0]["results"]
    urgent = [r for r in results if r["track"] == "urgent"]
    assert [r["resource_id"] for r in urgent] == ["J01"]
    assert "score" not in urgent[0]
    assert urgent[0]["chosen"]["name"].startswith("Fix skew")
    assert all(r["resource_id"] != "J01" for r in results if r["track"] == "savings")


def test_breach_without_a_slowdown_finding_is_still_urgent():
    breach = dict(cluster_id="C-X", deadline_minutes=30.0, missed_runs=4, recent_runs=14,
                  median_missed_minutes=40.0)
    results = apply_urgency([], {"JX": breach}, {"C-X": 4})
    assert results[0]["track"] == "urgent" and results[0]["chosen"] is None
    assert "Escalate" in results[0]["justification"]


def test_urgent_job_gets_a_fix_even_if_it_costs_more():
    costly = option("Add capacity", dict(low=-90, expected=-50, high=-20), 1, 1, runtime=25)
    slowdown = dict(type="slowdown", resource_id="JX", root_cause="data_skew", evidence={},
                    options=[costly], chosen=None, business_impact=3)
    breach = dict(cluster_id="C-X", deadline_minutes=30.0, missed_runs=4, recent_runs=14,
                  median_missed_minutes=40.0)
    result = apply_urgency([slowdown], {"JX": breach}, {})[0]
    assert result["chosen"] is costly
    assert "adds $50/month" in result["justification"]


def test_rejected_options_are_never_chosen(built):
    for r in built[0]["results"]:
        if r["chosen"]:
            assert r["chosen"]["eligible"] and r["chosen"]["savings_expected"] > 0


def test_near_tie_prefers_lower_risk():
    def make(name, monthly, risk):
        return option(name, dict(low=monthly, expected=monthly, high=monthly), 0, risk)
    assert choose([make("risky", 100, 3), make("safe", 95, 1)])[0]["name"] == "safe"
    assert choose([make("risky", 100, 3), make("safe", 50, 1)])[0]["name"] == "risky"


def test_topsis_has_no_rank_reversal():
    a = dict(monthly_savings=600, effort_hours=8, risk=2, confidence=1,
             business_impact=5, waste_growth=1)
    b = dict(a, monthly_savings=300, effort_hours=1, confidence=2, waste_growth=0)
    outlier = dict(a, monthly_savings=9000, effort_hours=40, risk=5)
    assert topsis([a, b, outlier])[:2] == pytest.approx(topsis([a, b]))


def test_better_on_every_criterion_scores_higher():
    worse = dict(monthly_savings=100, effort_hours=8, risk=3, confidence=1,
                 business_impact=2, waste_growth=0)
    better = dict(monthly_savings=500, effort_hours=2, risk=1, confidence=3,
                  business_impact=5, waste_growth=1)
    low, high = topsis([worse, better])
    assert high > low


def test_idle_stretches():
    start = pd.date_range("2026-01-01", periods=5, freq="5min")
    frame = pd.DataFrame(dict(start_time=start, end_time=start + pd.Timedelta("5min"),
                              cpu_user_percent=[50, 1, 1, 50, 1], cpu_system_percent=0,
                              minutes=5.0))
    s = idle_stretches(frame)
    assert list(s.minutes) == [10.0, 5.0]
    assert list(s.followed_by_use) == [True, False]


def test_every_dashboard_page_renders():
    app = AppTest.from_file(str(Path(__file__).parents[1] / "app.py"), default_timeout=300)
    app.run()
    for name in app.sidebar.radio[0].options:
        app.sidebar.radio[0].set_value(name).run()
        assert not app.exception, f"{name}: {app.exception}"
    # every finding on the two finding pages
    for name in ("Findings", "Recommendation comparison"):
        app.sidebar.radio[0].set_value(name).run()
        for i in range(len(app.selectbox[0].options)):
            app.selectbox[0].select_index(i).run()
            assert not app.exception, f"{name} #{i}: {app.exception}"
