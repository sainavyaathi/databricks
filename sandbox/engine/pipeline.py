"""Detect -> diagnose -> compare fixes -> escalate urgent jobs -> prioritize."""
from .detect import Data, detect_all
from .prioritize import prioritize
from .recommend import recommend
from .urgent import apply_urgency, deadline_breaches, rank_urgent


def run(db_path):
    data = Data(db_path)
    findings, deferred = detect_all(data)
    results = apply_urgency([recommend(f, data) for f in findings],
                            deadline_breaches(data), data.requirements.business_impact)
    # urgent items leave the savings track before TOPSIS runs
    results = prioritize(results)
    rank_urgent(results)
    for n, r in enumerate(results, 1):
        r["finding_id"] = f"F{n:02d}"
    # overlapping savings: never add them; keep only the largest per cluster
    best = {}
    for r in results:
        if (r["track"] in ("savings", "urgent") and r["chosen"]
                and r["chosen"]["savings_expected"] > 0):
            key = r["cluster_id"]
            best[key] = max(best.get(key, 0.0), r["chosen"]["savings_expected"])
    for r in results:
        r["dependencies"] = [o["finding_id"] for o in results
                             if o is not r and o["cluster_id"] == r["cluster_id"]]
    window = data.usage[data.in_window(data.usage.usage_date)]
    summary = dict(as_of=str(data.as_of.date()), window_cost=float(window.cost.sum()),
                   potential_savings=float(sum(best.values())),
                   tagged_share=float(window[window.team.notna()].cost.sum() / window.cost.sum()))
    histories = {f["resource_id"]: f["history"] for f in findings if f["type"] == "slowdown"}
    return dict(data=data, results=results, deferred=deferred, summary=summary,
                histories=histories)
