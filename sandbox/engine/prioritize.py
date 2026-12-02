"""TOPSIS with fixed reference points, so adding a finding never reorders others."""
import numpy as np

from . import config as C

CRITERIA = list(C.WEIGHTS)


def criteria_of(result):
    c = result["chosen"]
    return dict(monthly_savings=c["savings_expected"], effort_hours=c["effort_hours"],
                risk=c["risk"], confidence=result["confidence"],
                business_impact=result["business_impact"], waste_growth=result["waste_growth"])


def scale(name, value):
    """Map a raw value to 0 (worst reference) .. 1 (best reference)."""
    worst, best = C.SCALES[name]
    if name == "monthly_savings":
        value, worst, best = (np.log1p(max(value, 0)), np.log1p(worst), np.log1p(best))
    return float(np.clip((value - worst) / (best - worst), 0, 1))


def topsis(rows, weights=None):
    """rows: list of {criterion: raw value}. Returns one closeness score per row."""
    weights = weights or C.WEIGHTS
    total = sum(weights.values())
    if total <= 0 or min(weights.values()) < 0:
        raise ValueError("weights must be non-negative and not all zero")
    w = np.array([weights[k] / total for k in CRITERIA])
    if not rows:
        return []
    v = np.array([[scale(k, row[k]) for k in CRITERIA] for row in rows]) * w
    to_best = np.linalg.norm(v - w, axis=1)
    to_worst = np.linalg.norm(v, axis=1)
    return list(to_worst / (to_best + to_worst))


def order(scores):
    return list(np.argsort(-np.array(scores), kind="stable"))


def sensitivity(rows, top_n=3, change=0.2):
    """Share of +/-20% weight changes in which each baseline top-N item stays in the top N."""
    base = order(topsis(rows))[:top_n]
    hits, trials = {int(i): 0 for i in base}, 0
    for key in CRITERIA:
        for factor in (1 - change, 1 + change):
            weights = dict(C.WEIGHTS)
            weights[key] *= factor
            top = set(order(topsis(rows, weights))[:top_n])
            trials += 1
            for i in hits:
                hits[i] += i in top
    return {i: n / trials for i, n in hits.items()}


def prioritize(results, top_n=3):
    """Add score, rank, simple baseline rank and stability to the savings track."""
    ranked = [r for r in results if r["track"] == "savings"]
    rows = [criteria_of(r) for r in ranked]
    scores = topsis(rows)
    for rank, i in enumerate(order(scores), 1):
        ranked[i].update(score=float(scores[i]), rank=rank, criteria=rows[i])
    per_hour = [r["chosen"]["savings_expected"] / max(r["chosen"]["effort_hours"], 0.25)
                for r in ranked]
    for rank, i in enumerate(order(per_hour), 1):
        ranked[i]["simple_rank"] = rank
    for i, share in sensitivity(rows, top_n).items():
        ranked[i]["top_n_stability"] = share

    governance = sorted((r for r in results if r["track"] == "governance"),
                        key=lambda r: -r["untagged_cost"])
    for rank, r in enumerate(governance, 1):
        r["rank"] = rank
    return results
