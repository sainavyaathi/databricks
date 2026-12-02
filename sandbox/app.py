"""Interactive dashboard: streamlit run app.py"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from engine import config as C
from engine.evaluate import evaluate
from engine.generate import generate
from engine.pipeline import run
from engine.prioritize import CRITERIA, order, topsis

# first two slots of a documented colorblind-safe categorical palette
BLUE, ORANGE = "#257de0", "#f47230"

st.set_page_config(page_title="Databricks cost sandbox", layout="wide")


@st.cache_resource(show_spinner="Running the engine on the sandbox data...")
def load():
    db, truth = C.DATA_DIR / "sandbox.duckdb", C.DATA_DIR / "ground_truth.json"
    if not db.exists() or not truth.exists():
        generate()
    out = run(db)
    out["accuracy"] = evaluate(out["results"], truth)
    return out


def chart(fig, y_title=None, x_title=None):
    fig.update_layout(margin=dict(l=10, r=10, t=10, b=10), height=360,
                      yaxis_title=y_title, xaxis_title=x_title,
                      legend=dict(orientation="h", y=1.1))
    st.plotly_chart(fig)


def money(x):
    return f"${x:,.0f}"


def label(r):
    return f"{r['finding_id']} · {r['resource_id']} · {r['type'].replace('_', ' ')}"


out = load()
data, results, summary = out["data"], out["results"], out["summary"]
usage = data.usage
window = usage[data.in_window(usage.usage_date)]
savings = sorted((r for r in results if r["track"] == "savings"), key=lambda r: r["rank"])

urgent = sorted((r for r in results if r["track"] == "urgent"), key=lambda r: r["rank"])
PAGES = ["Overview", "Cost explorer", "Findings", "Recommendation comparison", "Priority",
         "Assumptions and accuracy"]
# a page can be linked directly, for example ?page=Priority
requested = st.query_params.get("page")
page = st.sidebar.radio("Page", PAGES,
                        index=PAGES.index(requested) if requested in PAGES else 0)
st.sidebar.caption("Synthetic data. All prices, savings and assumptions are invented. "
                   f"Databricks cost only. Data as of {summary['as_of']}.")
st.title(page)

if page == "Overview":
    for r in urgent:
        st.error(f"**{r['resource_id']}**: {r['justification']}")
    a, b, c, d = st.columns(4)
    a.metric("Databricks cost, last 30 days", money(summary["window_cost"]))
    b.metric("Potential monthly savings", money(summary["potential_savings"]))
    c.metric("Share of cost with a team tag", f"{summary['tagged_share']:.0%}")
    d.metric("Findings", len(results))
    st.caption("Potential savings are estimates. Only the largest saving per cluster is "
               "counted, so overlapping fixes are not added together.")
    st.subheader("Daily Databricks cost")
    daily = usage.groupby("usage_date").cost.sum()
    chart(go.Figure(go.Scatter(x=daily.index, y=daily.values, mode="lines",
                               line=dict(color=BLUE, width=2),
                               hovertemplate="%{x|%d %b}: $%{y:,.0f}<extra></extra>")), "USD")

elif page == "Cost explorer":
    names = data.clusters.cluster_name
    view = window.assign(
        Workspace="ws-sim-1", Cluster=window.cluster_id.map(names),
        Team=window.team.fillna("(untagged)"), SKU=window.sku_name,
        Job=window.job_id.map(data.jobs["name"]).fillna("(not attributed)"))
    by = st.selectbox("Group by", ["Cluster", "Team", "SKU", "Job", "Workspace"])
    grouped = view.groupby(by).cost.sum().sort_values()
    chart(go.Figure(go.Bar(x=grouped.values, y=grouped.index, orientation="h",
                           marker_color=BLUE,
                           hovertemplate="%{y}: $%{x:,.0f}<extra></extra>")),
          x_title="USD, last 30 days")
    if by == "Job":
        st.caption("All-purpose usage has no job ID in billing, as in real system tables.")
    st.dataframe(grouped.sort_values(ascending=False).round(2).rename("Cost (USD)"))

elif page == "Findings":
    r = st.selectbox("Finding", results, format_func=label)
    st.write(f"**Root cause:** {str(r['root_cause']).replace('_', ' ')}  |  "
             f"**Track:** {r['track']}")
    st.table(pd.DataFrame({"Evidence": [k.replace("_", " ") for k in r["evidence"]],
                           "Value": [str(v) for v in r["evidence"].values()]}))
    if r["dependencies"]:
        st.info("Other findings on this cluster: " + ", ".join(r["dependencies"]))
    if r["type"] == "slowdown":
        h = out["histories"][r["resource_id"]]
        st.subheader("Runtime per run")
        fig = go.Figure()
        for flag, name, color, symbol in ((False, "Normal", BLUE, "circle"),
                                          (True, "Flagged slow", ORANGE, "diamond")):
            part = h[h.slow == flag]
            fig.add_scatter(x=part.start, y=part.minutes, mode="markers", name=name,
                            marker=dict(color=color, symbol=symbol, size=8))
        chart(fig, "Minutes")
    st.subheader("Daily cost of this cluster")
    daily = usage[usage.cluster_id == r["cluster_id"]].groupby("usage_date").cost.sum()
    chart(go.Figure(go.Scatter(x=daily.index, y=daily.values, mode="lines",
                               line=dict(color=BLUE, width=2))), "USD")
    for d in out["deferred"]:
        st.warning(f"{d['cluster_id']}: {d['reason']}")

elif page == "Recommendation comparison":
    r = st.selectbox("Finding", results, format_func=label)
    box = {"urgent": st.error, "savings": st.success}.get(r["track"], st.info)
    box(r["justification"])
    if r["options"]:
        table = pd.DataFrame([{
            "Option": o["name"], "Eligible": "Yes" if o["eligible"] else "No",
            "Rejection reason": o["reject_reason"] or "",
            "Runtime (min)": o["runtime_minutes"], "Cost per run": o["cost_per_run"],
            "Savings/month (low)": o["savings_low"],
            "Savings/month (expected)": o["savings_expected"],
            "Savings/month (high)": o["savings_high"], "One-time cost": o["one_time_cost"],
            "Payback (months)": o["payback_months"], "12-month net": o["net_benefit_12m"],
            "Risk (1-5)": o["risk"], "Note": o["note"] or ""} for o in r["options"]])
        # drop columns that do not apply (for example runtime for idle clusters)
        st.dataframe(table.dropna(axis=1, how="all").round(2), hide_index=True)
        st.subheader("Expected monthly savings, with low-to-high range")
        names = [o["name"] + ("" if o["eligible"] else " (rejected)") for o in r["options"]]
        expected = [o["savings_expected"] for o in r["options"]]
        chart(go.Figure(go.Bar(
            x=expected, y=names, orientation="h", marker_color=BLUE,
            error_x=dict(type="data", symmetric=False,
                         array=[o["savings_high"] - o["savings_expected"] for o in r["options"]],
                         arrayminus=[o["savings_expected"] - o["savings_low"]
                                     for o in r["options"]]))), x_title="USD per month")
        st.caption("Serverless is not evaluated: its price includes infrastructure, so it "
                   "is not like for like with classic DBU cost.")

elif page == "Priority":
    st.subheader("1. Urgent: missing a deadline (handle first)")
    if urgent:
        st.dataframe(pd.DataFrame([{
            "Order": r["rank"], "Finding": label(r),
            "Missed runs": f"{r['breach']['missed_runs']} of {r['breach']['recent_runs']}",
            "Typical late runtime (min)": r["breach"]["median_missed_minutes"],
            "Deadline (min)": r["breach"]["deadline_minutes"],
            "Business impact (1-5)": r["business_impact"],
            "Fix": r["chosen"]["name"] if r["chosen"] else "Escalate and investigate"}
            for r in urgent]), hide_index=True)
        st.caption("Ordered by business impact, then by how far over the deadline. "
                   "Weight sliders do not affect this list.")
    else:
        st.write("No job is currently missing its deadline.")
    st.subheader("2. Savings ranking (TOPSIS)")
    st.caption("TOPSIS with fixed reference points. Sliders are rescaled to total 100%.")
    columns = st.columns(len(CRITERIA))
    weights = {k: col.slider(k.replace("_", " "), 0.0, 1.0, C.WEIGHTS[k], 0.05)
               for k, col in zip(CRITERIA, columns)}
    if sum(weights.values()) == 0:
        st.error("Set at least one weight above zero.")
        st.stop()
    scores = topsis([r["criteria"] for r in savings], weights)
    st.dataframe(pd.DataFrame([{
        "Rank": n, "Finding": label(savings[i]), "Fix": savings[i]["chosen"]["name"],
        "TOPSIS score": round(scores[i], 3),
        "Savings/month": round(savings[i]["chosen"]["savings_expected"]),
        "Effort (h)": savings[i]["chosen"]["effort_hours"],
        "Rank by savings per effort hour": savings[i]["simple_rank"],
        "Top-3 stability (default weights)": f"{savings[i]['top_n_stability']:.0%}"
        if "top_n_stability" in savings[i] else "Not in default top 3"}
        for n, i in enumerate(order(scores), 1)]), hide_index=True)
    st.subheader("Savings versus effort")
    # points too close to label separately share one label
    points = [(r["chosen"]["effort_hours"], r["chosen"]["savings_expected"]) for r in savings]
    top = max((y for _, y in points), default=0)
    labels, named = [], []
    for i, (x, y) in enumerate(points):
        near = [j for j, (x2, y2) in enumerate(points)
                if x2 == x and abs(y2 - y) <= 0.04 * top]
        if i in named:
            labels.append("")
        else:
            named.extend(near)
            labels.append(", ".join(sorted(savings[j]["finding_id"] for j in near)))
    fig = go.Figure(go.Scatter(
        x=[x for x, _ in points], y=[y for _, y in points], mode="markers+text",
        text=labels, textposition="top center", cliponaxis=False,
        hovertext=[label(r) for r in savings], hoverinfo="text+x+y",
        marker=dict(color=BLUE, size=11)))
    chart(fig, "Savings per month (USD)", "Effort (hours)")
    st.subheader("Governance track: untagged cost")
    st.dataframe(pd.DataFrame([{
        "Rank": r["rank"], "Cluster": r["resource_id"],
        "Untagged cost, 30 days": round(r["untagged_cost"], 2)}
        for r in sorted((x for x in results if x["track"] == "governance"),
                        key=lambda x: x["rank"])]), hide_index=True)

else:
    acc = out["accuracy"]
    a, b, c = st.columns(3)
    a.metric("Precision", f"{acc['precision']:.0%}")
    b.metric("Recall", f"{acc['recall']:.0%}")
    c.metric("Root-cause accuracy", f"{acc['root_cause_accuracy']:.0%}")
    st.warning("The same author wrote the data generator and the detection rules, and the "
               "injected problems are clear-cut. These scores show the code works on these "
               "scenarios. They do not show real-world accuracy.")
    for title, values in (("Savings assumptions", C.ASSUMPTIONS),
                          ("Detection thresholds", C.DETECTION),
                          ("Illustrative list prices (USD per DBU)", C.LIST_PRICES)):
        st.subheader(title)
        st.json(values, expanded=False)
    st.caption("Edit engine/config.py, then restart the dashboard.")
