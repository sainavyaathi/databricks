"""Detect the 21 scenarios from the tables. Reads no ground truth and does not import
the data generator."""
import numpy as np
import pandas as pd

from . import settings as S

D = S.DETECT


class Context:
    """Shared lookups, computed once."""

    def __init__(self, source):
        self.src = source
        self.costs = source.costs()
        end = self.costs.usage_date.max()
        self.window_start = end - pd.Timedelta(days=S.WINDOW_DAYS - 1)
        self.month = self.costs[self.costs.usage_date >= self.window_start]
        prior = self.window_start - pd.Timedelta(days=S.WINDOW_DAYS)
        self.prior = self.costs[(self.costs.usage_date >= prior)
                                & (self.costs.usage_date < self.window_start)]
        q = source.query
        self.node_types = q("""SELECT n.node_type, n.core_count, n.memory_mb, n.gpu_count,
            r.dbu_per_hour FROM compute.node_types n JOIN sim.node_dbu_rates r USING (node_type)
            """).set_index("node_type")
        self.clusters = q("""SELECT * FROM compute.clusters QUALIFY row_number() OVER
            (PARTITION BY cluster_id ORDER BY change_time DESC) = 1""").set_index("cluster_id")
        self.warehouses = q("""SELECT * FROM compute.warehouses QUALIFY row_number() OVER
            (PARTITION BY warehouse_id ORDER BY change_time DESC) = 1""").set_index("warehouse_id")
        self.job_names = q("""SELECT job_id, name FROM lakeflow.jobs QUALIFY row_number() OVER
            (PARTITION BY job_id ORDER BY change_time DESC) = 1""").set_index("job_id")["name"]
        self.requirements = q("SELECT * FROM sim.workload_requirements").set_index("resource_id")
        self.job_compute = q("""SELECT DISTINCT job_id, job_run_id, UNNEST(compute_ids) AS
            cluster_id FROM lakeflow.job_task_run_timeline""")
        self.runs = self._runs()

    def _runs(self):
        """One row per finished job run, with its timing, attempts and Spark metrics."""
        return self.src.query("""
            WITH attempts AS (
              SELECT job_id, job_run_id, run_id, task_key,
                     min(period_start_time) AS started, max(period_end_time) AS ended,
                     max(result_state) AS state, max(setup_duration_seconds) AS setup_s,
                     max(execution_duration_seconds) AS exec_s
              FROM lakeflow.job_task_run_timeline GROUP BY ALL),
            tasks AS (
              SELECT job_id, job_run_id, min(started) AS started,
                     sum(exec_s) AS exec_s, max(setup_s) AS setup_s,
                     sum(exec_s) FILTER (state = 'FAILED') AS failed_exec_s,
                     count(*) FILTER (state = 'FAILED') AS failed_attempts,
                     count(*) FILTER (state IS NULL) AS unfinished
              FROM attempts GROUP BY ALL),
            whole AS (
              SELECT job_id, run_id AS job_run_id, max(result_state) AS result,
                     date_diff('second', min(period_start_time), max(period_end_time)) AS total_s
              FROM lakeflow.job_run_timeline GROUP BY ALL),
            metrics AS (
              SELECT job_run_id, sum(input_bytes) AS input_b, sum(files_read) AS files,
                     max(max_task_seconds / median_task_seconds) AS skew_ratio,
                     sum(spill_bytes) AS spill_b
              FROM sim.spark_run_metrics GROUP BY job_run_id)
            SELECT t.*, w.result, w.total_s, m.input_b, m.files, m.skew_ratio, m.spill_b
            FROM tasks t JOIN whole w USING (job_id, job_run_id)
            LEFT JOIN metrics m USING (job_run_id)
            WHERE w.result IS NOT NULL AND t.unfinished = 0 ORDER BY job_id, started""")

    # ---- helpers ---------------------------------------------------------
    def periods(self, job_id):
        """(recent runs, baseline runs) of a job."""
        g = self.runs[self.runs.job_id == job_id]
        recent = g[g.started >= self.src.as_of - pd.Timedelta(days=S.RECENT_DAYS)]
        base = g[g.started < self.src.as_of - pd.Timedelta(days=S.BASELINE_BEFORE_DAYS)]
        return recent, base

    def month_runs(self, job_id):
        g = self.runs[self.runs.job_id == job_id]
        return g[g.started >= self.src.as_of - pd.Timedelta(days=S.WINDOW_DAYS)]

    def cost_of(self, column, value, frame=None):
        frame = self.month if frame is None else frame
        return float(frame[frame[column] == value].cost.sum())

    def growth(self, column, value):
        now, before = self.cost_of(column, value), self.cost_of(column, value, self.prior)
        top = max(now, before)
        return 0.0 if top <= 0 else (now - before) / top

    def run_costs(self, job_id):
        """Billed cost per job run (job and serverless compute only)."""
        rows = self.costs[(self.costs.job_id == job_id) & self.costs.job_run_id.notna()]
        return rows.groupby("job_run_id").cost.sum()

    def latest_cluster_of(self, job_id):
        ids = self.job_compute[self.job_compute.job_id == job_id].merge(
            self.runs[["job_run_id", "started"]], on="job_run_id").sort_values("started")
        return None if ids.empty else self.clusters.loc[ids.cluster_id.iloc[-1]]

    def owner(self, column, value):
        """(department, main workload type) from the resource's billing."""
        rows = self.month[self.month[column] == value]
        if rows.empty:
            rows = self.costs[self.costs[column] == value]
        if rows.empty:
            return "No team tag", "Other"
        top = rows.groupby(["department", "workload_type"]).cost.sum().idxmax()
        return top


def finding(ctx, scenario, resource_type, resource_id, evidence, owner_column=None,
            owner_value=None, **extra):
    column = owner_column or {"job": "job_id", "cluster": "cluster_id",
                             "warehouse": "warehouse_id"}[resource_type]
    value = owner_value or resource_id
    department, workload = ctx.owner(column, value)
    if resource_type == "job":
        name = ctx.job_names.get(resource_id, resource_id)
    elif resource_type == "warehouse":
        name = ctx.warehouses.warehouse_name.get(resource_id, resource_id)
    else:
        name = resource_id
    evidence = {k: (v.item() if isinstance(v, np.generic) else v) for k, v in evidence.items()}
    return dict(scenario=scenario, scenario_name=S.SCENARIOS[scenario],
                resource_type=resource_type, resource_id=resource_id, resource_name=name,
                department=department, workload_type=workload, evidence=evidence,
                waste_growth=ctx.growth(column, value), **extra)


def job_on_all_purpose_ids(ctx):
    ui = ctx.clusters[ctx.clusters.cluster_source.isin(["UI", "API"])].index
    return ctx.job_compute[ctx.job_compute.cluster_id.isin(ui)]


def clusters_and_jobs(ctx):
    """Scenarios 1 to 7."""
    out = []
    month = ctx.src.ago(S.WINDOW_DAYS)

    # 1 idle all-purpose clusters (driver minutes)
    for cid, c in ctx.clusters[ctx.clusters.cluster_source == "UI"].iterrows():
        timeout = c.auto_termination_minutes
        if pd.notna(timeout) and 0 < timeout <= D["idle_timeout_ignore"]:
            continue
        # idle is judged on a 5-minute rolling median, so a one-minute CPU blip does not
        # split an idle stretch (CPU is only a proxy: termination really follows activity)
        minutes = ctx.src.query(f"""SELECT start_time,
            median(cpu_user_percent + cpu_system_percent) OVER (ORDER BY start_time
              RANGE BETWEEN INTERVAL 2 MINUTE PRECEDING AND INTERVAL 2 MINUTE FOLLOWING)
              < {D['idle_cpu']} AS idle
            FROM compute.node_timeline WHERE cluster_id = '{cid}' AND driver
            AND start_time >= {month} ORDER BY start_time""")
        if minutes.empty or minutes.idle.mean() <= D["idle_share"]:
            continue
        out.append(finding(ctx, 1, "cluster", cid, dict(
            idle_share=round(float(minutes.idle.mean()), 3),
            auto_termination_minutes=int(timeout)), minutes=minutes, timeout=int(timeout)))

    # 2 scheduled jobs on all-purpose compute
    on_ap = job_on_all_purpose_ids(ctx)
    for job_id, g in on_ap.groupby("job_id"):
        runs = ctx.month_runs(job_id)
        if len(runs) < 10:
            continue
        cid = g.cluster_id.iloc[-1]
        out.append(finding(ctx, 2, "job", job_id, dict(
            runs_30d=len(runs), cluster=cid,
            median_run_minutes=round(float(runs.exec_s.median() / 60), 1)),
            owner_column="cluster_id", owner_value=cid, cluster_id=cid, runs=runs))

    # per-job utilisation on job compute
    use = ctx.src.query(f"""
        WITH jc AS (SELECT DISTINCT job_id, UNNEST(compute_ids) AS cluster_id
                    FROM lakeflow.job_task_run_timeline)
        SELECT j.job_id,
               quantile_cont(n.cpu_user_percent + n.cpu_system_percent, 0.95) AS cpu,
               quantile_cont(n.mem_used_percent, 0.95) AS mem,
               avg(n.mem_swap_percent) AS swap
        FROM compute.node_timeline n JOIN jc j USING (cluster_id)
        JOIN (SELECT DISTINCT cluster_id FROM compute.clusters WHERE cluster_source = 'JOB')
             USING (cluster_id)
        WHERE n.start_time >= {month} GROUP BY j.job_id""")
    for r in use.itertuples():
        evidence = dict(p95_cpu_percent=round(r.cpu, 1), p95_memory_percent=round(r.mem, 1),
                        average_swap_percent=round(r.swap, 1))
        # 3 oversized / 4 undersized
        if r.cpu < D["oversize_cpu"] and r.mem < D["oversize_mem"]:
            out.append(finding(ctx, 3, "job", r.job_id, evidence, p95_cpu=r.cpu, p95_mem=r.mem))
        if r.cpu > D["under_cpu"] and r.mem > D["under_mem"] and r.swap > D["under_swap"]:
            out.append(finding(ctx, 4, "job", r.job_id, evidence))

    # 5 unneeded GPU
    gpu = ctx.src.query("""
        WITH jc AS (SELECT DISTINCT job_id, UNNEST(compute_ids) AS cluster_id
                    FROM lakeflow.job_task_run_timeline)
        SELECT job_id, avg(gpu_util_percent) AS util
        FROM sim.gpu_utilization JOIN jc USING (cluster_id) GROUP BY job_id""")
    for r in gpu[gpu.util < D["gpu_util"]].itertuples():
        cluster = ctx.latest_cluster_of(r.job_id)
        out.append(finding(ctx, 5, "job", r.job_id, dict(
            average_gpu_percent=round(r.util, 1), node_type=cluster.worker_node_type),
            cluster=cluster))

    # 6 Photon that does not pay for itself, judged on the job's own history
    photon = ctx.src.query("""
        SELECT usage_metadata.job_id AS job_id, usage_metadata.job_run_id AS job_run_id,
               product_features.is_photon AS photon,
               CAST(sum(usage_quantity) AS DOUBLE) AS dbus
        FROM billing.usage WHERE billing_origin_product = 'JOBS'
          AND usage_metadata.job_run_id IS NOT NULL GROUP BY ALL""")
    photon = photon.merge(ctx.runs[["job_run_id", "input_b"]], on="job_run_id")
    photon["dbu_per_tb"] = photon.dbus / (photon.input_b / 1e12)
    for job_id, g in photon.groupby("job_id"):
        on, off = g[g.photon], g[~g.photon]
        if len(on) < 10 or len(off) < 10:
            continue
        ratio = on.dbu_per_tb.median() / off.dbu_per_tb.median()
        if ratio > D["photon_dbu_ratio"]:
            out.append(finding(ctx, 6, "job", job_id, dict(
                dbus_per_tb_with_photon_vs_without=round(float(ratio), 2),
                photon_runs=len(on), non_photon_runs=len(off)), dbu_ratio=float(ratio)))

    # 7 old runtime
    runtimes = ctx.job_compute.merge(ctx.clusters[["dbr_version"]], left_on="cluster_id",
                                     right_index=True)
    major = pd.to_numeric(runtimes.dbr_version.str.split(".").str[0], errors="coerce")
    for job_id, g in runtimes[major < D["old_dbr_major"]].groupby("job_id"):
        out.append(finding(ctx, 7, "job", job_id,
                           dict(runtime_version=g.dbr_version.iloc[-1])))
    return out


def slowdowns(ctx):
    """Scenarios 8 to 15."""
    out = []
    changes = ctx.src.query("SELECT * FROM sim.code_changes")
    on_spot = ctx.src.query("""
        SELECT e.cluster_id, count(DISTINCT e.instance_id) - any_value(c.worker_count) - 1 AS extra
        FROM compute.instance_events e JOIN compute.clusters c USING (cluster_id)
        WHERE e.availability_type = 'SPOT' GROUP BY e.cluster_id HAVING extra >= 0""")
    for job_id in sorted(ctx.runs.job_id.unique()):
        recent, base = ctx.periods(job_id)
        month = ctx.month_runs(job_id)

        # 15 repeated failures
        if len(month) and (month.failed_attempts > 0).mean() > D["failure_share"]:
            out.append(finding(ctx, 15, "job", job_id, dict(
                runs_with_a_failed_attempt=round(float((month.failed_attempts > 0).mean()), 2),
                runs_that_ended_failed=int((month.result == "FAILED").sum()))))

        # 13 spot interruptions
        ids = ctx.job_compute[ctx.job_compute.job_id == job_id]
        hit = ids.merge(on_spot, on="cluster_id").merge(
            month[["job_run_id", "exec_s"]], on="job_run_id")
        if len(hit):
            clean = month[~month.job_run_id.isin(hit.job_run_id)]
            normal = clean.exec_s.median() if len(clean) else base.exec_s.median()
            out.append(finding(ctx, 13, "job", job_id, dict(
                interrupted_runs_30d=len(hit),
                minutes_interrupted=round(float(hit.exec_s.median() / 60), 1),
                minutes_uninterrupted=round(float(normal / 60), 1)),
                hit=hit, normal_s=float(normal)))

        if recent.empty or len(base) < 5:
            continue
        ratio = lambda c: float(recent[c].median() / base[c].median()) if base[c].median() else 1.0
        runtime_x, input_x = ratio("exec_s"), ratio("input_b")
        files_x, setup_x = ratio("files"), ratio("setup_s")
        skew = float(recent.skew_ratio.median())
        spill_gb = float(recent.spill_b.median() / 1024 ** 3)
        common = dict(baseline_minutes=round(float(base.exec_s.median() / 60), 1),
                      recent_minutes=round(float(recent.exec_s.median() / 60), 1),
                      runtime_ratio=round(runtime_x, 1), input_ratio=round(input_x, 1))
        extra = dict(base_s=float(base.exec_s.median()), now_s=float(recent.exec_s.median()))
        add = lambda n, more: out.append(finding(ctx, n, "job", job_id,
                                                 {**common, **more}, **extra))
        if runtime_x > D["growth_runtime_x"] and input_x > D["growth_input_x"]:
            add(8, {})
        if skew > D["skew_ratio"]:
            add(9, dict(task_skew_ratio=round(skew, 1)))
        if spill_gb > D["spill_gb"] and skew < D["skew_ratio"]:
            add(10, dict(median_spill_gb=round(spill_gb)))
        if files_x > D["files_x"] and input_x < D["files_input_x"]:
            add(11, dict(files_read_ratio=round(files_x, 1)))
        if setup_x > D["setup_x"]:
            add(12, dict(recent_setup_minutes=round(float(recent.setup_s.median() / 60), 1),
                         baseline_setup_minutes=round(float(base.setup_s.median() / 60), 1)))

        # 14 slowdown that starts at a recorded code change
        for change in changes[changes.job_id == job_id].itertuples():
            runs = ctx.runs[ctx.runs.job_id == job_id]
            before = runs[runs.started < change.deployed_at].exec_s.median()
            after = runs[runs.started >= change.deployed_at].exec_s.median()
            if before and after / before > D["code_runtime_x"]:
                out.append(finding(ctx, 14, "job", job_id, dict(
                    commit=change.commit_id, change=change.description,
                    deployed=str(change.deployed_at.date()),
                    runtime_ratio=round(float(after / before), 1)),
                    base_s=float(before), now_s=float(recent.exec_s.median())))
    return out


def tables_and_warehouses(ctx):
    """Scenarios 16 to 20."""
    out = []
    month = ctx.src.ago(S.WINDOW_DAYS)
    details = ctx.src.query("""SELECT * FROM sim.table_details QUALIFY row_number() OVER
        (PARTITION BY table_name ORDER BY snapshot_date DESC) = 1""")
    scans = ctx.src.query(f"""
        SELECT t.table_name, q.compute.warehouse_id AS warehouse_id, count(*) AS queries,
               sum(q.execution_duration_ms) / 1000.0 AS exec_s,
               avg(q.read_files * 1.0 / nullif(q.read_files + q.pruned_files, 0)) AS read_share,
               median(q.produced_rows) AS rows_returned
        FROM query.history q
        JOIN (SELECT DISTINCT table_name FROM sim.table_details) t
          ON contains(q.statement_text, t.table_name)
        WHERE q.start_time >= {month} AND q.statement_text LIKE 'SELECT * FROM % WHERE %'
        GROUP BY ALL""")
    for t in details.itertuples():
        used = scans[scans.table_name == t.table_name]
        if used.empty:
            continue
        top = used.sort_values("exec_s", ascending=False).iloc[0]
        file_mb = t.size_bytes / max(t.num_files, 1) / 1e6
        evidence = dict(queries_30d=int(used.queries.sum()), files=int(t.num_files),
                        average_file_mb=round(file_mb, 2), partitions=int(t.num_partitions),
                        average_share_of_files_read=round(float(top.read_share), 2))
        args = dict(owner_column="warehouse_id", owner_value=top.warehouse_id, usage=used)
        if t.num_partitions > D["partitions"] and file_mb < D["small_file_mb"]:
            out.append(finding(ctx, 17, "table", t.table_name, evidence, **args))
        elif len(t.clustering_columns) == 0 and top.read_share > D["scan_share"]:
            out.append(finding(ctx, 16, "table", t.table_name, evidence, **args))

    queries = ctx.src.query(f"""SELECT compute.warehouse_id AS warehouse_id, start_time,
        end_time, statement_text, execution_duration_ms / 1000.0 AS exec_s,
        waiting_at_capacity_duration_ms / 1000.0 AS queue_s, read_bytes
        FROM query.history WHERE start_time >= {month} ORDER BY start_time""")
    for wid, g in queries.groupby("warehouse_id"):
        w = ctx.warehouses.loc[wid]
        up = ctx.src.query(f"""
            WITH e AS (SELECT event_type, event_time, lead(event_time) OVER
                       (ORDER BY event_time) AS next_time FROM compute.warehouse_events
                       WHERE warehouse_id = '{wid}' AND event_type IN ('STARTING','STOPPED'))
            SELECT sum(date_diff('second', event_time, next_time)) FROM e
            WHERE event_type = 'STARTING' AND event_time >= {month}""").iloc[0, 0]
        busy = float(g.exec_s.sum() / up) if up and up == up else 1.0
        # 18 idle warehouse
        if busy < D["warehouse_busy_share"] and w.auto_stop_minutes >= D["warehouse_auto_stop"]:
            out.append(finding(ctx, 18, "warehouse", wid, dict(
                busy_share=round(busy, 3), auto_stop_minutes=int(w.auto_stop_minutes),
                size=w.warehouse_size, queries_30d=len(g)), queries=g))
        # 19 overloaded warehouse
        p90 = float(g.queue_s.quantile(0.9))
        if p90 > D["queue_p90_seconds"]:
            out.append(finding(ctx, 19, "warehouse", wid, dict(
                p90_queue_seconds=round(p90), max_clusters=int(w.max_clusters),
                size=w.warehouse_size, queries_30d=len(g))))
        # 20 expensive repeated statement
        repeats = g.groupby("statement_text").agg(times=("exec_s", "size"),
                                                  hours=("exec_s", "sum"))
        repeats["hours"] /= 3600
        heavy = repeats[(repeats.times > D["repeat_count"]) & (repeats.hours > D["repeat_hours"])]
        for text, row in heavy.iterrows():
            out.append(finding(ctx, 20, "warehouse", wid, dict(
                times_run_30d=int(row.times), execution_hours=round(float(row.hours), 1),
                statement=text), queries=g, statement=text))
    return out


def untagged(ctx):
    """Scenario 21: one finding per resource whose billing has no team tag."""
    rows = ctx.month[ctx.month.team.isna()].copy()
    rows["resource"] = rows.job_id.fillna(rows.warehouse_id).fillna(rows.cluster_id)
    kind = np.where(rows.job_id.notna(), "job",
                    np.where(rows.warehouse_id.notna(), "warehouse", "cluster"))
    rows["kind"] = kind
    out = []
    for (kind, resource), g in rows.groupby(["kind", "resource"]):
        out.append(finding(ctx, 21, kind, resource, dict(
            missing_tag="team", untagged_cost_30d=round(float(g.cost.sum()), 2)),
            untagged_cost=float(g.cost.sum())))
    return out


def detect_all(ctx):
    return (clusters_and_jobs(ctx) + slowdowns(ctx) + tables_and_warehouses(ctx)
            + untagged(ctx))
