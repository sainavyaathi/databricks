"""Detect and diagnose problems. Reads only the DuckDB tables, never ground truth."""
from datetime import timedelta

import duckdb
import numpy as np
import pandas as pd

from . import config as C

D = C.DETECTION


class Data:
    def __init__(self, db_path):
        con = duckdb.connect(str(db_path), read_only=True)
        q = lambda sql: con.execute(sql).df()
        # every usage row priced with the list price valid at that time
        self.usage = q("""
            SELECT u.usage_date, u.usage_start_time, u.sku_name, u.usage_quantity AS dbu,
                   u.usage_metadata.cluster_id AS cluster_id,
                   u.usage_metadata.job_id AS job_id,
                   u.usage_metadata.job_run_id AS job_run_id,
                   u.custom_tags['team'] AS team, u.billing_origin_product AS product,
                   u.usage_quantity * p.pricing."default" AS cost,
                   p.pricing."default" AS price
            FROM billing.usage u JOIN billing.list_prices p
              ON u.sku_name = p.sku_name AND u.usage_unit = p.usage_unit
             AND u.usage_start_time >= p.price_start_time
             AND (p.price_end_time IS NULL OR u.usage_start_time < p.price_end_time)
            WHERE u.usage_unit = 'DBU'""")
        self.clusters = q("SELECT * FROM compute.clusters").set_index("cluster_id")
        self.node_types = q("""SELECT n.*, r.dbu_per_hour FROM compute.node_types n
                               JOIN sim.node_dbu_rates r USING (node_type)""").set_index("node_type")
        self.timeline = q("SELECT * FROM compute.node_timeline ORDER BY cluster_id, start_time")
        self.jobs = q("SELECT * FROM lakeflow.jobs").set_index("job_id")
        self.runs = q("""
            SELECT r.job_id, r.run_id, r.trigger_type, t.compute_ids[1] AS cluster_id,
                   r.period_start_time AS start, r.period_end_time AS "end",
                   date_diff('millisecond', r.period_start_time, r.period_end_time)/60000.0 AS minutes,
                   s.median_task_seconds, s.max_task_seconds, s.spill_bytes, i.input_bytes
            FROM lakeflow.job_run_timeline r
            JOIN lakeflow.job_task_run_timeline t
              ON t.job_id = r.job_id AND t.job_run_id = r.run_id
            JOIN sim.spark_stage_metrics s ON s.job_run_id = r.run_id
            JOIN sim.run_inputs i ON i.job_run_id = r.run_id
            ORDER BY r.job_id, r.period_start_time""")
        self.requirements = q("SELECT * FROM sim.resource_requirements").set_index("cluster_id")
        con.close()

        self.as_of = pd.Timestamp(self.usage.usage_date.max())
        self.window_start = self.as_of - timedelta(days=C.WINDOW_DAYS - 1)
        self.prior_start = self.window_start - timedelta(days=C.WINDOW_DAYS)
        self.timeline["minutes"] = (
            (self.timeline.end_time - self.timeline.start_time).dt.total_seconds() / 60)

    def in_window(self, series):
        return series >= self.window_start

    def in_prior(self, series):
        return (series >= self.prior_start) & (series < self.window_start)

    def dbu_per_hour(self, cid):
        c = self.clusters.loc[cid]
        return (self.node_types.dbu_per_hour[c.driver_node_type]
                + c.worker_count * self.node_types.dbu_per_hour[c.worker_node_type])

    def price(self, sku):
        """Latest observed list price for a SKU."""
        rows = self.usage[self.usage.sku_name == sku]
        return float(rows.sort_values("usage_start_time").price.iloc[-1])

    def cluster_price(self, cid):
        rows = self.usage[self.usage.cluster_id == cid]
        return self.price(rows.sort_values("usage_start_time").sku_name.iloc[-1])


def growth(current, prior):
    top = max(abs(current), abs(prior))
    return 0.0 if top == 0 else float((current - prior) / top)


def finding(kind, resource_id, cluster_id, evidence, current_waste, prior_waste,
            root_cause=None, **extra):
    evidence = {k: v.item() if isinstance(v, np.generic) else v for k, v in evidence.items()}
    return dict(type=kind, resource_id=resource_id, cluster_id=cluster_id,
                root_cause=root_cause, evidence=evidence,
                waste_growth=growth(current_waste, prior_waste), **extra)


def idle_stretches(tl):
    """Contiguous idle periods; followed_by_use means work resumed without a stop."""
    idle = ((tl.cpu_user_percent + tl.cpu_system_percent) < D["idle_cpu_percent"]).to_numpy()
    starts, ends, mins = tl.start_time.to_numpy(), tl.end_time.to_numpy(), tl.minutes.to_numpy()
    out, i, n = [], 0, len(tl)
    while i < n:
        if not idle[i]:
            i += 1
            continue
        j, total = i, mins[i]
        while j + 1 < n and idle[j + 1] and starts[j + 1] == ends[j]:
            j += 1
            total += mins[j]
        followed = j + 1 < n and starts[j + 1] == ends[j]
        out.append((pd.Timestamp(starts[i]), float(total), bool(followed)))
        i = j + 1
    return pd.DataFrame(out, columns=["start", "minutes", "followed_by_use"])


def detect_idle(data):
    out = []
    for cid, c in data.clusters[data.clusters.cluster_source != "JOB"].iterrows():
        if 0 < c.auto_termination_minutes <= D["idle_timeout_ignore_at_or_below"]:
            continue
        tl = data.timeline[data.timeline.cluster_id == cid]
        stretches = idle_stretches(tl)
        if stretches.empty:
            continue
        current = stretches[data.in_window(stretches.start)]
        billed = tl[data.in_window(tl.start_time)].minutes.sum()
        if billed == 0:
            continue
        rate = data.dbu_per_hour(cid) * data.cluster_price(cid)
        share = current.minutes.sum() / billed
        cost = current.minutes.sum() / 60 * rate
        if share <= D["idle_share_min"] or cost < D["idle_monthly_cost_min"]:
            continue
        prior = stretches[data.in_prior(stretches.start)].minutes.sum() / 60 * rate
        out.append(finding(
            "idle_cluster", cid, cid,
            dict(idle_share=round(share, 3), idle_cost_30d=round(cost, 2),
                 auto_termination_minutes=int(c.auto_termination_minutes)),
            cost, prior, "long_auto_termination",
            stretches=current, cost_per_hour=rate))
    return out


def detect_jobs_on_all_purpose(data):
    out = []
    ui = data.clusters[data.clusters.cluster_source != "JOB"].index
    runs = data.runs[data.runs.cluster_id.isin(ui) & (data.runs.trigger_type == "PERIODIC")]
    for job_id, g in runs.groupby("job_id"):
        current = g[data.in_window(g.start)]
        if len(current) < D["ap_job_min_runs"]:
            continue
        cid = current.cluster_id.iloc[-1]
        dbu_h = data.dbu_per_hour(cid)
        premium = data.cluster_price(cid) - data.price("SIM_JOBS_COMPUTE")
        waste = lambda x: x.minutes.sum() / 60 * dbu_h * premium
        if waste(current) < D["ap_job_min_monthly_savings"]:
            continue
        out.append(finding(
            "job_on_all_purpose", job_id, cid,
            dict(runs_30d=len(current), median_minutes=round(current.minutes.median(), 1),
                 price_premium_30d=round(waste(current), 2)),
            waste(current), waste(g[data.in_prior(g.start)]), "wrong_compute_type",
            runs=current, dbu_per_hour=dbu_h))
    return out


def label_slow_runs(g, cost_per_minute):
    """Compare each run with earlier runs that were not themselves flagged."""
    history, rows = [], []
    for r in g.itertuples():
        base = history[-D["slow_baseline_runs"]:]
        slow, med = False, np.nan
        if len(base) >= D["slow_min_baseline_runs"]:
            minutes = np.array([b.minutes for b in base])
            med = float(np.median(minutes))
            mad = float(np.median(np.abs(minutes - med)))
            slow = bool(r.minutes > med + D["slow_mad_multiplier"] * mad
                        and r.minutes >= D["slow_ratio_min"] * med
                        and (r.minutes - med) * cost_per_minute >= D["slow_min_extra_cost_per_run"])
        if not slow:
            history.append(r)
        rows.append(dict(
            run_id=r.run_id, start=r.start, minutes=r.minutes, slow=slow, baseline_minutes=med,
            baseline_input=float(np.median([b.input_bytes for b in base])) if base else np.nan,
            input_bytes=r.input_bytes, skew_ratio=r.max_task_seconds / r.median_task_seconds,
            spill_bytes=r.spill_bytes))
    return pd.DataFrame(rows)


def detect_slowdowns(data):
    out = []
    for job_id, g in data.runs.groupby("job_id"):
        cid = g.cluster_id.iloc[-1]
        per_minute = data.dbu_per_hour(cid) * data.cluster_price(cid) / 60
        h = label_slow_runs(g, per_minute)
        recent = h.tail(D["slow_recent_runs"])
        if recent.slow.sum() < 3 or recent.slow.mean() < D["slow_recent_share_min"]:
            continue
        bad = recent[recent.slow]
        # the baseline just before the slowdown started
        first = h[h.slow & (h.start >= bad.start.iloc[0] - timedelta(days=60))].iloc[0]
        base_min, base_input = first.baseline_minutes, first.baseline_input
        runtime_ratio = bad.minutes.median() / base_min
        input_ratio = bad.input_bytes.median() / base_input
        skew = bad.skew_ratio.median()
        if input_ratio >= D["growth_input_share_of_runtime"] * runtime_ratio:
            cause = "data_growth"
        elif skew >= D["skew_task_ratio_min"] and input_ratio < D["skew_max_input_ratio"]:
            cause = "data_skew"
        else:
            cause = "unknown"
        excess = lambda x: ((x[x.slow].minutes - x[x.slow].baseline_minutes) * per_minute).sum()
        current = h[data.in_window(h.start)]
        out.append(finding(
            "slowdown", job_id, cid,
            dict(baseline_minutes=round(base_min, 1), current_minutes=round(bad.minutes.median(), 1),
                 runtime_ratio=round(runtime_ratio, 1), input_ratio=round(input_ratio, 1),
                 task_skew_ratio=round(skew, 1),
                 median_spill_gb=round(bad.spill_bytes.median() / 1e9, 1),
                 excess_cost_30d=round(excess(current), 2),
                 first_slow_run=str(first.start.date())),
            excess(current), excess(h[data.in_prior(h.start)]), cause,
            history=h, baseline_minutes=float(base_min),
            current_minutes=float(bad.minutes.median()),
            current_cost_per_run=float(bad.minutes.median() * per_minute),
            runs_30d=len(current)))
    return out


def detect_oversized(data, blocked_clusters):
    """Returns (findings, deferred). Clusters with an open slowdown are deferred."""
    out, deferred = [], []
    for cid, _ in data.clusters[data.clusters.cluster_source == "JOB"].iterrows():
        tl = data.timeline[data.timeline.cluster_id == cid]
        current = tl[data.in_window(tl.start_time)]
        runs = data.runs[(data.runs.cluster_id == cid) & data.in_window(data.runs.start)]
        if len(runs) < D["oversize_min_runs"]:
            continue
        cpu = np.percentile(current.cpu_user_percent + current.cpu_system_percent, 95)
        mem = np.percentile(current.mem_used_percent, 95)
        if cpu >= D["oversize_p95_cpu_max"] or mem >= D["oversize_p95_mem_max"]:
            continue
        if cid in blocked_clusters:
            deferred.append(dict(cluster_id=cid, reason="Looks oversized, but has an open "
                                 "slowdown. Resolve that first, then re-measure."))
            continue
        rate = data.dbu_per_hour(cid) * data.cluster_price(cid)
        cost = lambda x: x.minutes.sum() / 60 * rate
        out.append(finding(
            "oversized_cluster", cid, cid,
            dict(p95_cpu_percent=round(cpu, 1), p95_mem_percent=round(mem, 1),
                 runs_30d=len(runs), cost_30d=round(cost(current), 2)),
            cost(current), cost(tl[data.in_prior(tl.start_time)]), "excess_capacity",
            p95_cpu=float(cpu), p95_mem=float(mem), runs=runs, cost_30d=float(cost(current))))
    return out, deferred


def detect_untagged(data):
    tag = D["required_tag"]
    u = data.usage
    out = []
    for cid, g in u[u.team.isna()].groupby("cluster_id"):
        current = g[data.in_window(g.usage_date)].cost.sum()
        if current < D["untagged_monthly_cost_min"]:
            continue
        prior = g[data.in_prior(g.usage_date)].cost.sum()
        out.append(finding(
            "untagged_usage", cid, cid,
            dict(missing_tag=tag, untagged_cost_30d=round(current, 2)),
            current, prior, "missing_tag", untagged_cost=float(current)))
    return out


def detect_all(data):
    slow = detect_slowdowns(data)
    oversized, deferred = detect_oversized(data, {f["cluster_id"] for f in slow})
    found = (detect_idle(data) + detect_jobs_on_all_purpose(data) + slow
             + oversized + detect_untagged(data))
    return found, deferred
