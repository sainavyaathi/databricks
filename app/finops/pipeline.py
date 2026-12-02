"""Detect -> compare fixes -> urgent -> rank -> deduplicated waste flags."""
import pandas as pd

from .data import Source
from .detect import Context, detect_all
from .prioritize import apply_urgency, deadline_breaches, defer_dependent, rank_savings
from .recommend import recommend

FLAG_COLUMNS = ["resource_type", "resource_id", "resource_name", "department", "workload_type",
                "scenarios", "primary_fix", "estimated_monthly_savings"]


def waste_flags(results):
    """One row per resource. Overlapping fixes are never added: the largest saving counts.
    Untagged usage is governance, not waste. A resource without an estimate keeps NaN."""
    groups = {}
    for r in results:
        if r["track"] in ("governance", "deferred") or r["scenario"] == 8:
            continue
        groups.setdefault((r["resource_type"], r["resource_id"]), []).append(r)
    rows = []
    for (kind, resource), items in sorted(groups.items()):
        priced = [r for r in items if r["chosen"] and (r["chosen"]["savings_expected"] or 0) > 0]
        best = max(priced, key=lambda r: r["chosen"]["savings_expected"], default=None)
        lead = best or items[0]
        rows.append(dict(
            resource_type=kind, resource_id=resource, resource_name=lead["resource_name"],
            department=lead["department"], workload_type=lead["workload_type"],
            scenarios=", ".join(r["scenario_name"] for r in items),
            primary_fix=best["chosen"]["name"] if best else "Review",
            estimated_monthly_savings=best["chosen"]["savings_expected"] if best else float("nan")))
    return pd.DataFrame(rows, columns=FLAG_COLUMNS)


def run(path=None):
    source = Source(path)
    ctx = Context(source)
    results = [recommend(f, ctx) for f in detect_all(ctx)]
    results.sort(key=lambda r: (r["scenario"], r["resource_id"]))
    for n, r in enumerate(results, 1):
        r["finding_id"] = f"F{n:02d}"
    defer_dependent(results)
    urgent = apply_urgency(results, deadline_breaches(ctx))
    rank_savings(results)
    governance = sorted((r for r in results if r["track"] == "governance"),
                        key=lambda r: -r["untagged_cost"])
    for rank, r in enumerate(governance, 1):
        r["rank"] = rank
    return dict(as_of=source.as_of, through=source.last_billed(), source_path=source.shown_path(),
                costs=ctx.costs, results=results, urgent=urgent,
                flags=waste_flags(results))
