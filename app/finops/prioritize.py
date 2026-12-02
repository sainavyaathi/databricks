"""Urgent jobs first (outside TOPSIS), then TOPSIS for savings; governance and review
are listed separately."""
import numpy as np

from . import settings as S

CRITERIA = list(S.WEIGHTS)
# when several findings explain one late job, the one that restores speed leads
SLOWDOWN_SCENARIOS = {9, 10, 11, 12, 13, 14, 4, 8, 15}


def deadline_breaches(ctx):
    """Jobs with enough recent runs whose end-to-end time is over the deadline."""
    out = {}
    for job_id, row in ctx.requirements[ctx.requirements.resource_type == "job"].iterrows():
        if row.deadline_minutes != row.deadline_minutes or row.deadline_minutes is None:
            continue
        recent = ctx.runs[ctx.runs.job_id == job_id].tail(S.DETECT["deadline_recent_runs"])
        missed = recent[recent.total_s / 60 > row.deadline_minutes]
        if len(missed) >= S.DETECT["deadline_min_misses"]:
            out[job_id] = dict(deadline_minutes=float(row.deadline_minutes),
                               missed_runs=len(missed), recent_runs=len(recent),
                               typical_late_minutes=round(float(missed.total_s.median() / 60), 1),
                               business_impact=int(row.business_impact))
    return out


def apply_urgency(results, breaches):
    """One urgent item per late job, led by the finding that explains the slowness."""
    urgent = []
    for job_id, b in breaches.items():
        mine = [r for r in results if r["resource_type"] == "job" and r["resource_id"] == job_id
                and r["scenario"] in SLOWDOWN_SCENARIOS]
        lead = mine[0] if mine else None
        prefix = (f"URGENT: {b['missed_runs']} of the last {b['recent_runs']} runs took longer "
                  f"than the {b['deadline_minutes']:.0f} min deadline. ")
        if lead is None:
            urgent.append(dict(job_id=job_id, finding=None, **b,
                               action=prefix + "Cause not identified: escalate and investigate."))
            continue
        fixes = [o for o in lead["options"] if o["eligible"] and o["name"] != "Do nothing"]
        if lead["chosen"] is None and fixes:
            # nothing saves money: take the one that adds the least cost
            lead["chosen"] = max(fixes, key=lambda o: o["savings_expected"] or 0)
        chosen = lead["chosen"]
        if chosen is None or chosen["runtime_minutes"] is None:
            text = ("No evaluated fix is shown to restore the deadline: escalate. "
                    + lead["justification"])
        else:
            money = chosen["savings_expected"]
            effect = (f"saves ${money:,.0f}/month" if money >= 0
                      else f"adds ${-money:,.0f}/month")
            worst = chosen["runtime_worst_minutes"]
            verdict = "meets" if worst <= b["deadline_minutes"] else "MISSES"
            text = (f"Recommended: {chosen['name']}. Expected {chosen['runtime_minutes']:.0f} "
                    f"min end to end; {effect}. The worst case ({worst:.0f} min) {verdict} "
                    f"the deadline.")
        lead.update(track="urgent", justification=prefix + text)
        urgent.append(dict(job_id=job_id, finding=lead, action=lead["justification"], **b))
    urgent.sort(key=lambda u: (-u["business_impact"],
                               -u["typical_late_minutes"] / u["deadline_minutes"]))
    for rank, item in enumerate(urgent, 1):
        item["rank"] = rank
    return urgent


def defer_dependent(results):
    """Do not resize a cluster whose job is skewed: low CPU there is a symptom."""
    skewed = {r["resource_id"] for r in results if r["scenario"] == 9}
    for r in results:
        if r["scenario"] == 3 and r["resource_id"] in skewed:
            r.update(track="deferred", chosen=None, justification=(
                "Looks oversized, but the job's data is skewed (one task does most of the work). "
                "Fix the skew, then measure again before resizing."))


def scale(name, value):
    worst, best = S.SCALES[name]
    if name == "monthly_savings":
        value, worst, best = np.log1p(max(value, 0)), np.log1p(worst), np.log1p(best)
    return float(np.clip((value - worst) / (best - worst), 0, 1))


def criteria_of(r):
    c = r["chosen"]
    return dict(monthly_savings=c["savings_expected"], effort_hours=c["effort_hours"],
                risk=c["risk"], confidence=r["confidence"],
                business_impact=r["business_impact"], waste_growth=r["waste_growth"])


def topsis(rows, weights=None):
    weights = weights or S.WEIGHTS
    total = sum(weights.values())
    if total <= 0 or min(weights.values()) < 0:
        raise ValueError("Weights must be non-negative and not all zero.")
    if not rows:
        return []
    w = np.array([weights[k] / total for k in CRITERIA])
    v = np.array([[scale(k, row[k]) for k in CRITERIA] for row in rows]) * w
    best, worst = np.linalg.norm(v - w, axis=1), np.linalg.norm(v, axis=1)
    return list(worst / (best + worst))


def order(scores):
    return [int(i) for i in np.argsort(-np.array(scores), kind="stable")]


def rank_savings(results, top_n=5):
    ranked = [r for r in results if r["track"] == "savings"]
    rows = [criteria_of(r) for r in ranked]
    for rank, i in enumerate(order(topsis(rows)), 1):
        ranked[i].update(rank=rank, score=float(topsis(rows)[i]), criteria=rows[i])
    per_hour = [r["chosen"]["savings_expected"] / max(r["chosen"]["effort_hours"], 0.25)
                for r in ranked]
    for rank, i in enumerate(order(per_hour), 1):
        ranked[i]["simple_rank"] = rank
    # how often each default top-N item stays there when one weight moves by 20%
    base = order(topsis(rows))[:top_n]
    trials = [dict(S.WEIGHTS, **{k: S.WEIGHTS[k] * f}) for k in CRITERIA for f in (0.8, 1.2)]
    tops = [set(order(topsis(rows, w))[:top_n]) for w in trials]
    for i in base:
        ranked[i]["stability"] = sum(i in t for t in tops) / len(tops)
