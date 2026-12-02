"""Jobs that are currently missing a deadline are handled first, outside TOPSIS."""
from . import config as C

D = C.DETECTION


def deadline_breaches(data):
    """{job_id: breach} for jobs with enough recent runs over their deadline.
    Uses recorded run duration; the sandbox has no separate queue-time data."""
    out = {}
    for job_id, g in data.runs.groupby("job_id"):
        cid = g.cluster_id.iloc[-1]
        deadline = float(data.requirements.deadline_minutes[cid])
        recent = g.tail(D["deadline_recent_runs"])
        missed = recent[recent.minutes > deadline]  # a missing deadline never matches
        if len(missed) < D["deadline_min_misses"]:
            continue
        out[job_id] = dict(
            cluster_id=cid, deadline_minutes=deadline, missed_runs=len(missed),
            recent_runs=len(recent),
            median_missed_minutes=round(float(missed.minutes.median()), 1))
    return out


def _fix_text(result, breach):
    """Pick the fix for an urgent job and explain it."""
    # eligible options other than "Do nothing" are expected to meet the deadline
    restoring = [o for o in result["options"] if o["eligible"] and o["name"] != "Do nothing"]
    if result["chosen"] is None and restoring:
        # nothing saves money: take the one that adds the least cost
        result["chosen"] = max(restoring, key=lambda o: o["savings_expected"])
    chosen = result["chosen"]
    if chosen is None:
        if result["root_cause"] == "data_growth":
            return ("The slowdown follows data growth. Escalate: evaluate incremental "
                    "processing or more capacity.")
        return ("No evaluated fix is expected to restore the deadline. Escalate and "
                "investigate.")
    deadline = breach["deadline_minutes"]
    worst = chosen["runtime_worst_minutes"]
    money = chosen["savings_expected"]
    effect = (f"saves ${money:,.0f}/month" if money >= 0
              else f"adds ${-money:,.0f}/month in Databricks cost")
    text = (f"Recommended: {chosen['name']}.Expected runtime {chosen['runtime_minutes']:.0f} min "
            f"against a {deadline:.0f} min deadline; {effect}. ")
    if worst is not None:
        verdict = "meets" if worst <= deadline else "MISSES"
        text += f"The worst case ({worst:.0f} min) {verdict} the deadline. "
    rejected = [f"{o['name']} ({o['reject_reason']})" for o in result["options"]
                if not o["eligible"]]
    if rejected:
        text += "Rejected: " + "; ".join(rejected) + "."
    return text


def apply_urgency(results, breaches, impact_by_cluster):
    """Move findings that explain a breach to the urgent track and rank them by
    business impact, then by how far the job is over its deadline."""
    for job_id, breach in breaches.items():
        result = next((r for r in results
                       if r["type"] == "slowdown" and r["resource_id"] == job_id), None)
        if result is None:  # misses its deadline without a detected slowdown
            result = dict(
                type="deadline_breach", resource_id=job_id, cluster_id=breach["cluster_id"],
                root_cause="unknown", evidence={}, waste_growth=0.0, options=[],
                chosen=None, confidence=None, break_even=None,
                business_impact=int(impact_by_cluster[breach["cluster_id"]]))
            results.append(result)
        result.update(track="urgent", breach=breach, break_even=None)
        result["evidence"] = {**result["evidence"], **{
            k: v for k, v in breach.items() if k != "cluster_id"}}
        result["justification"] = (
            f"URGENT: {breach['missed_runs']} of the last {breach['recent_runs']} runs "
            f"missed the deadline. " + _fix_text(result, breach))
    return results


def rank_urgent(results):
    urgent = sorted(
        (r for r in results if r["track"] == "urgent"),
        key=lambda r: (-r["business_impact"],
                       -r["breach"]["median_missed_minutes"] / r["breach"]["deadline_minutes"]))
    for rank, r in enumerate(urgent, 1):
        r["rank"] = rank
    return urgent
