"""Generate synthetic system tables in DuckDB.

Schemas billing / compute / lakeflow mimic a SUBSET of Databricks system tables
(DuckDB reserves the catalog name "system"). Schema sim holds data that is NOT in
system tables. Ground truth goes to a separate JSON file.

Simplifications: node_timeline is one cluster-level row per 5 minutes (not per
node per minute); each job keeps one cluster_id instead of a new one per run.
"""
import json
import math
from datetime import datetime, time, timedelta

import duckdb
import numpy as np
import pandas as pd

from . import config as C

WORKSPACE = "ws-sim-1"


def _job(job_id, name, scenario, minutes, workers, cpu, mem, **kw):
    base = dict(job_id=job_id, name=name, scenario=scenario, minutes=minutes,
                workers=workers, node="sim.xlarge", cpu=cpu, mem=mem, hours=[2],
                source="JOB", team="data-eng", auto_term=None, deadline=240,
                impact=3)
    base.update(kw)
    return base


def _jobs(rng):
    u = rng.uniform
    return [
        _job("J01", "daily_orders_skew", "skew", 10, 19, 62, 60, deadline=45, impact=5),
        _job("J02", "clickstream_growth", "growth", 10, 8, 60, 62, deadline=180),
        _job("J03", "finance_rollup", "oversized", 30, 16, u(12, 20), u(20, 30),
             hours=[1, 7, 13, 19], deadline=90, impact=4, team="finance"),
        _job("J04", "marketing_features", "oversized", 40, 12, u(14, 22), u(22, 32),
             hours=[3, 15], deadline=120, impact=2, team="marketing"),
        _job("J05", "ml_join_memory_heavy", "decoy_memory", 25, 8, u(15, 22), u(72, 82),
             hours=[4, 16]),
        _job("J06", "hourly_burst", "decoy_burst", 20, 8, u(14, 20), u(25, 35),
             hours=[0, 6, 12, 18]),
        _job("J07", "inventory_sync", "healthy", 18, 6, 62, 58, hours=[5, 17]),
        _job("J08", "customer_360", "healthy", 35, 8, 66, 65, team=None),
        _job("J09", "crm_export", "on_all_purpose", 25, 7, 58, 55, source="UI",
             hours=[2, 8, 14, 20], auto_term=10, team="sales"),
        _job("J10", "quality_checks", "on_all_purpose", 20, 5, 55, 52, source="UI",
             hours=[3, 9, 15, 21], auto_term=10),
    ]


def _interactive(rng):
    timeout = int(rng.choice([120, 180]))
    return [
        dict(cluster_id="C-AP-IDLE1", scenario="idle", auto_term=timeout, workers=4,
             node="sim.large", team="analytics", sessions=3, active=(25, 60), cpu=(30, 70)),
        dict(cluster_id="C-AP-IDLE2", scenario="idle", auto_term=120, workers=3,
             node="sim.large", team=None, sessions=3, active=(20, 50), cpu=(30, 65)),
        dict(cluster_id="C-AP-BUSY", scenario="healthy", auto_term=15, workers=4,
             node="sim.large", team="science", sessions=1, active=(420, 540), cpu=(40, 75)),
        # low but real activity with a long timeout: must not be called idle
        dict(cluster_id="C-AP-LIGHT", scenario="decoy_light", auto_term=120, workers=2,
             node="sim.large", team="analytics", sessions=1, active=(400, 520), cpu=(9, 18)),
    ]


def generate(seed=C.DEFAULT_SEED, db_path=None, truth_path=None):
    rng = np.random.default_rng(seed)
    db_path = db_path or C.DATA_DIR / "sandbox.duckdb"
    truth_path = truth_path or C.DATA_DIR / "ground_truth.json"
    db_path.parent.mkdir(parents=True, exist_ok=True)

    jobs, inter = _jobs(rng), _interactive(rng)
    start_day = C.END_DATE - timedelta(days=C.DAYS - 1)
    onset = {"skew": int(rng.integers(125, 144)), "growth": int(rng.integers(125, 144))}
    multiplier = {"skew": rng.uniform(9, 13), "growth": rng.uniform(8, 11)}

    timeline, runs, tasks, stages, inputs, samples = [], [], [], [], [], []

    def add_samples(cid, begin, minutes, cpu_fn, mem_fn, run_id=None, job_id=None):
        """One row per interval; billed_minutes is kept only for billing."""
        for i in range(max(1, math.ceil(minutes / C.SAMPLE_MINUTES))):
            s = begin + timedelta(minutes=i * C.SAMPLE_MINUTES)
            dur = min(C.SAMPLE_MINUTES, minutes - i * C.SAMPLE_MINUTES)
            e = s + timedelta(minutes=float(dur))
            cpu = float(np.clip(cpu_fn(), 0.5, 99))
            timeline.append((WORKSPACE, cid, s, e, cpu * 0.9, cpu * 0.1,
                             float(np.clip(mem_fn(), 1, 99))))
            samples.append((cid, s, e, float(dur), run_id, job_id))

    for j in jobs:
        cid = f"C-{j['job_id']}"
        j["cluster_id"] = cid
        for d in range(C.DAYS):
            day = start_day + timedelta(days=d)
            for h in j["hours"]:
                run_id = f"{j['job_id']}-{d:03d}-{h:02d}"
                factor = 1 + 0.0008 * d                      # gradual growth
                factor *= 0.9 if day.weekday() >= 5 else 1.0  # weekends
                factor *= 1.15 if day.day >= 28 else 1.0      # month end
                size = factor * rng.lognormal(0, 0.04)
                runtime = j["minutes"] * factor * rng.lognormal(0, 0.07)
                ratio = rng.uniform(1.2, 2.2)
                spill, cpu, mem = 0.0, j["cpu"], j["mem"]
                if j["scenario"] in onset and d >= onset[j["scenario"]]:
                    m = multiplier[j["scenario"]] * rng.lognormal(0, 0.05)
                    runtime *= m
                    if j["scenario"] == "skew":
                        size *= 1.05
                        ratio = rng.uniform(18, 35)
                        spill = rng.uniform(20, 60) * 1e9
                        # one busy task makes the cluster look "oversized"
                        cpu, mem = rng.uniform(7, 12), 35
                    else:
                        size *= m * 1.1
                begin = datetime.combine(day, time(h)) + timedelta(minutes=float(rng.uniform(0, 5)))
                end = begin + timedelta(minutes=float(runtime))
                runs.append((WORKSPACE, j["job_id"], run_id, begin, end, "PERIODIC", "SUCCEEDED"))
                tasks.append((WORKSPACE, j["job_id"], run_id, f"{run_id}-t1", "main",
                              begin, end, [cid]))
                median_task = rng.uniform(8, 12) * (size if j["scenario"] == "growth" else 1) ** 0.2
                stages.append((run_id, 1, float(median_task), float(median_task * ratio), spill))
                inputs.append((run_id, float(size * j["minutes"] * 2e9)))
                if j["scenario"] == "decoy_burst":
                    cpu_fn = lambda c=cpu: rng.normal(88, 4) if rng.random() < 0.15 else rng.normal(c, 3)
                else:
                    cpu_fn = lambda c=cpu: rng.normal(c, 3)
                add_samples(cid, begin, runtime, cpu_fn, lambda m_=mem: rng.normal(m_, 3),
                            run_id, j["job_id"])
                if j["source"] == "UI":  # idle tail until auto-termination
                    add_samples(cid, end, j["auto_term"], lambda: rng.uniform(1, 3),
                                lambda: rng.normal(15, 2))

    for c in inter:
        for d in range(C.DAYS):
            day = start_day + timedelta(days=d)
            if day.weekday() >= 5:
                continue
            cursor = datetime.combine(day, time(9)) + timedelta(minutes=float(rng.uniform(0, 30)))
            n = c["sessions"]
            for i in range(n):
                active = float(round(rng.uniform(*c["active"]) / 5) * 5)
                add_samples(c["cluster_id"], cursor, active,
                            lambda: rng.uniform(*c["cpu"]), lambda: rng.normal(45, 6))
                cursor += timedelta(minutes=active)
                gap = float(round(rng.uniform(40, 150) / 5) * 5) if i < n - 1 else None
                idle = c["auto_term"] if gap is None else min(gap, c["auto_term"])
                add_samples(c["cluster_id"], cursor, idle,
                            lambda: rng.uniform(1, 3.5), lambda: rng.normal(15, 2))
                if gap is not None:
                    cursor += timedelta(minutes=gap)

    # clusters and their DBU rate
    clusters, info = [], {}
    for j in jobs:
        info[j["cluster_id"]] = (j["name"], j["source"], j["node"], j["workers"],
                                 j["auto_term"], j["team"], j["impact"])
    for c in inter:
        info[c["cluster_id"]] = (c["cluster_id"].lower(), "UI", c["node"], c["workers"],
                                 c["auto_term"], c["team"], 2)
    for cid, (name, source, node, workers, auto_term, team, _imp) in info.items():
        clusters.append((WORKSPACE, cid, name, source, node, node, workers, auto_term, team,
                         datetime.combine(start_day, time(0))))

    # hourly billing rows; all-purpose usage carries no job_id, as in real billing
    s = pd.DataFrame(samples, columns=["cluster_id", "start", "end", "minutes", "run_id", "job_id"])
    source_of = {cid: v[1] for cid, v in info.items()}
    dbu_hour = {cid: (v[3] + 1) * C.NODE_TYPES[v[2]][2] for cid, v in info.items()}
    on_jobs = s.cluster_id.map(source_of) == "JOB"
    s.loc[~on_jobs, ["run_id", "job_id"]] = None
    s["hour"] = s.start.dt.floor("h")
    s["dbu"] = s.cluster_id.map(dbu_hour) * s.minutes / 60
    usage = s.groupby(["cluster_id", "hour", "run_id", "job_id"], dropna=False, as_index=False).dbu.sum()
    usage["record_id"] = [f"u{i}" for i in range(len(usage))]
    usage["sku_name"] = np.where(usage.cluster_id.map(source_of) == "JOB",
                                 "SIM_JOBS_COMPUTE", "SIM_ALL_PURPOSE_COMPUTE")
    usage["product"] = np.where(usage.sku_name == "SIM_JOBS_COMPUTE", "JOBS", "ALL_PURPOSE")
    usage["team"] = usage.cluster_id.map({cid: v[5] for cid, v in info.items()})
    usage["node_type"] = usage.cluster_id.map({cid: v[2] for cid, v in info.items()})

    if db_path.exists():
        db_path.unlink()
    con = duckdb.connect(str(db_path))
    for schema in ("billing", "compute", "lakeflow", "sim"):
        con.execute(f"CREATE SCHEMA {schema}")

    def load(table, rows, columns):
        frame = rows if isinstance(rows, pd.DataFrame) else pd.DataFrame(rows, columns=columns)
        con.register("frame", frame)
        con.execute(f"CREATE TABLE {table} AS SELECT * FROM frame")
        con.unregister("frame")

    con.register("u", usage)
    con.execute(f"""
        CREATE TABLE billing.usage AS SELECT
          record_id, '{WORKSPACE}' AS workspace_id, sku_name,
          CAST(hour AS TIMESTAMP) AS usage_start_time,
          CAST(hour AS TIMESTAMP) + INTERVAL 1 HOUR AS usage_end_time,
          CAST(hour AS DATE) AS usage_date, 'DBU' AS usage_unit, dbu AS usage_quantity,
          {{'cluster_id': cluster_id, 'job_id': CAST(job_id AS VARCHAR),
            'job_run_id': CAST(run_id AS VARCHAR), 'node_type': node_type}} AS usage_metadata,
          CASE WHEN team IS NULL THEN MAP {{}}::MAP(VARCHAR, VARCHAR)
               ELSE MAP {{'team': CAST(team AS VARCHAR)}} END AS custom_tags,
          product AS billing_origin_product
        FROM u""")
    con.unregister("u")

    first = datetime.combine(start_day, time(0))
    con.execute("""CREATE TABLE billing.list_prices (sku_name VARCHAR, price_start_time TIMESTAMP,
        price_end_time TIMESTAMP, currency_code VARCHAR, usage_unit VARCHAR,
        pricing STRUCT("default" DOUBLE))""")
    for sku, price in C.LIST_PRICES.items():
        con.execute("INSERT INTO billing.list_prices VALUES (?, ?, NULL, 'USD', 'DBU', {'default': ?})",
                    [sku, first, price])

    load("compute.clusters", clusters,
         ["workspace_id", "cluster_id", "cluster_name", "cluster_source", "driver_node_type",
          "worker_node_type", "worker_count", "auto_termination_minutes", "owner_team", "change_time"])
    con.execute("ALTER TABLE compute.clusters DROP COLUMN owner_team")
    load("compute.node_types", [(k, v[0], v[1] * 1024) for k, v in C.NODE_TYPES.items()],
         ["node_type", "core_count", "memory_mb"])
    load("compute.node_timeline", timeline,
         ["workspace_id", "cluster_id", "start_time", "end_time", "cpu_user_percent",
          "cpu_system_percent", "mem_used_percent"])
    load("lakeflow.jobs", [(WORKSPACE, j["job_id"], j["name"]) for j in jobs],
         ["workspace_id", "job_id", "name"])
    load("lakeflow.job_run_timeline", runs,
         ["workspace_id", "job_id", "run_id", "period_start_time", "period_end_time",
          "trigger_type", "result_state"])
    load("lakeflow.job_task_run_timeline", tasks,
         ["workspace_id", "job_id", "job_run_id", "run_id", "task_key", "period_start_time",
          "period_end_time", "compute_ids"])
    load("sim.spark_stage_metrics", stages,
         ["job_run_id", "stage_id", "median_task_seconds", "max_task_seconds", "spill_bytes"])
    load("sim.run_inputs", inputs, ["job_run_id", "input_bytes"])
    load("sim.node_dbu_rates", [(k, v[2]) for k, v in C.NODE_TYPES.items()],
         ["node_type", "dbu_per_hour"])
    requirements = [(j["cluster_id"], float(j["deadline"]), j["impact"]) for j in jobs]
    requirements += [(c["cluster_id"], None, 2) for c in inter]
    load("sim.resource_requirements", requirements,
         ["cluster_id", "deadline_minutes", "business_impact"])
    con.close()

    truth = []
    for j in jobs:
        kind = {"skew": ("slowdown", "data_skew"), "oversized": ("oversized_cluster", None),
                "on_all_purpose": ("job_on_all_purpose", None)}.get(j["scenario"])
        if kind:
            rid = j["job_id"] if kind[0] != "oversized_cluster" else j["cluster_id"]
            truth.append(dict(type=kind[0], resource_id=rid, root_cause=kind[1], is_waste=True))
        if j["scenario"] == "growth":
            truth.append(dict(type="slowdown", resource_id=j["job_id"],
                              root_cause="data_growth", is_waste=False))
    truth += [dict(type="idle_cluster", resource_id=c["cluster_id"], root_cause=None, is_waste=True)
              for c in inter if c["scenario"] == "idle"]
    truth += [dict(type="untagged_usage", resource_id=cid, root_cause=None, is_waste=True)
              for cid, v in info.items() if v[5] is None]
    truth_path.write_text(json.dumps(dict(seed=seed, findings=truth), indent=2))
    return db_path, truth_path
