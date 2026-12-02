"""Cost overview filter logic (no Streamlit)."""
import pandas as pd

from .data import NO_TEAM

ALL_DEPARTMENTS, ALL_TYPES = "All departments", "All types"
RANGES = {7: "Last 7 days", 30: "Last 30 days", 90: "Last 90 days", 180: "Last 180 days"}
TYPE_ORDER = ("Jobs", "All-purpose clusters", "Notebooks", "Pipelines", "SQL warehouses", "Other")


def departments(costs):
    found = set(costs.department)
    named = sorted(found - {NO_TEAM}, key=str.lower)
    return [ALL_DEPARTMENTS, *named, *([NO_TEAM] if NO_TEAM in found else [])]


def date_window(costs, days):
    """The last ``days`` calendar days ending on the latest usage date."""
    end = costs.usage_date.max()
    start = max(costs.usage_date.min(), end - pd.Timedelta(days=days - 1))
    return costs[costs.usage_date >= start], start, end


def select(frame, department=ALL_DEPARTMENTS, workload=ALL_TYPES):
    if department != ALL_DEPARTMENTS:
        frame = frame[frame.department == department]
    if workload != ALL_TYPES:
        frame = frame[frame.workload_type == workload]
    return frame


def workload_options(period_costs, department):
    """Only types with spend for this department in rows already cut to the date range."""
    spend = select(period_costs, department).groupby("workload_type").cost.sum()
    return [ALL_TYPES, *[t for t in TYPE_ORDER if spend.get(t, 0) > 1e-9]]


def daily_spend(rows, start, end):
    days = pd.date_range(start, end, freq="D")
    return rows.groupby("usage_date").cost.sum().reindex(days, fill_value=0.0)


def time_kind(days):
    """Spend over time is daily for 7 days and weekly (Monday to Sunday) for longer ranges."""
    return "day" if days <= 7 else "week"


def spend_over_time(rows, start, end, days, partial_day=None):
    """(series, incomplete, spans, kind): spend per bucket start, which buckets are not complete
    (cut off at the edge of the range, or including the partial day) and each bucket's first
    and last day."""
    daily = daily_spend(rows, start, end)
    kind = time_kind(days)
    if kind == "day":
        incomplete = {partial_day} if partial_day is not None and partial_day in daily.index \
            else set()
        return daily, incomplete, {d: (d, d) for d in daily.index}, kind
    weeks = {}
    for day, value in daily.items():
        monday = (day - pd.Timedelta(days=day.weekday())).normalize()
        weeks.setdefault(monday, []).append((day, value))
    index = pd.DatetimeIndex(sorted(weeks))
    series = pd.Series([sum(v for _, v in weeks[w]) for w in index], index=index)
    spans = {w: (weeks[w][0][0], weeks[w][-1][0]) for w in index}
    incomplete = {w for w in index if len(weeks[w]) < 7
                  or (partial_day is not None and weeks[w][-1][0] == partial_day)}
    return series, incomplete, spans, kind


OTHER = "Other departments"
MAX_NAMED = 7  # departments that get a colour of their own


def department_plan(costs):
    """The departments that keep their own colour: the biggest by spend over ALL the data (not
    the filtered rows), so a department's colour never changes with the filters. The rest are
    grouped as "Other departments"; "No team tag" always has its own grey."""
    totals = costs[costs.department != NO_TEAM].groupby("department").cost.sum()
    return list(totals.sort_values(ascending=False).index[:MAX_NAMED])


def bucket_kind(days):
    """Rows of the department chart follow the date range: days for 7 days, calendar weeks
    (Monday to Sunday) for 30 days, calendar months for 90 and 180 days."""
    return "day" if days <= 7 else "week" if days <= 30 else "month"


def week_start(day):
    return (day - pd.Timedelta(days=day.weekday())).normalize()


def department_over_time(rows, start, end, days, plan, partial_day=None):
    """Spend per day, calendar week or calendar month, one column per department series,
    largest first. Every day, week or month in the range gets a row. A week that is cut off at
    either end of the range, or includes the partial day, is labelled "(partial)"."""
    frame = rows.assign(series=rows.department.where(
        rows.department.isin(plan) | (rows.department == NO_TEAM), OTHER))
    kind = bucket_kind(days)
    if kind == "day":
        keys = pd.date_range(start, end, freq="D")
        pivot = frame.pivot_table(index="usage_date", columns="series", values="cost",
                                  aggfunc="sum", fill_value=0.0).reindex(keys, fill_value=0.0)
        labels = [f"{d:%d %b}" + (" (partial)" if partial_day is not None and d == partial_day
                                  else "") for d in keys]
    elif kind == "week":
        covered = pd.date_range(start, end, freq="D")
        keys = pd.DatetimeIndex(sorted({week_start(d) for d in covered}))
        frame = frame.assign(week=frame.usage_date.map(week_start))
        pivot = frame.pivot_table(index="week", columns="series", values="cost",
                                  aggfunc="sum", fill_value=0.0).reindex(keys, fill_value=0.0)
        labels = []
        for monday in keys:
            days_in = [d for d in covered if week_start(d) == monday]
            first, last = days_in[0], days_in[-1]
            label = f"{first:%d %b}" if first == last else f"{first:%d %b} – {last:%d %b}"
            if len(days_in) < 7 or (partial_day is not None and last == partial_day):
                label += " (partial)"
            labels.append(label)
    else:
        keys = pd.period_range(start, end, freq="M")
        frame = frame.assign(month=frame.usage_date.dt.to_period("M"))
        pivot = frame.pivot_table(index="month", columns="series", values="cost",
                                  aggfunc="sum", fill_value=0.0).reindex(keys, fill_value=0.0)
        labels = []
        for month in keys:
            label = f"{month:%b %Y}"
            if month == keys[0] and start > month.start_time.normalize():
                label += f" · from {start.day} {start:%b}"
            if month == keys[-1] and end < month.end_time.normalize():
                label += f" · to {end.day} {end:%b}"
            labels.append(label)
    pivot.index = labels
    pivot.columns.name = None
    return pivot[pivot.sum().sort_values(ascending=False).index]


def spend_by(rows, column):
    totals = rows.groupby(column).cost.sum()
    return totals[totals > 1e-9].sort_values(ascending=False)


def potential_savings(flags, department=ALL_DEPARTMENTS, workload=ALL_TYPES):
    """(monthly estimate, flagged resources without an estimate). No date filter: the waste
    flags are a snapshot with one row per resource."""
    rows = select(flags, department, workload)
    return (float(rows.estimated_monthly_savings.sum()),
            int(rows.estimated_monthly_savings.isna().sum()))
