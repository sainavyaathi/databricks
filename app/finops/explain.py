"""Plain-language explanation of each scenario, with the query behind its chart.

Each query returns one row per candidate resource (healthy ones included), so the chart
shows how the flagged ones differ. Queries use real system table names ("system." prefix);
"sim." tables are supplementary inputs, not Databricks system tables.
"""
from . import settings as S

D = S.DETECT

JOB_COMPUTE = """jc AS (
  SELECT DISTINCT job_id, job_run_id, unnest(compute_ids) AS cluster_id
  FROM system.lakeflow.job_task_run_timeline)"""

JOB_USE = """
WITH {job_compute}
SELECT j.job_id AS resource,
       quantile_cont(n.cpu_user_percent + n.cpu_system_percent, 0.95) AS x,
       quantile_cont(n.mem_used_percent, 0.95) AS y,
       avg(n.mem_swap_percent) AS average_swap_percent
FROM system.compute.node_timeline n
JOIN (SELECT DISTINCT job_id, cluster_id FROM jc) j USING (cluster_id)
JOIN (SELECT DISTINCT cluster_id FROM system.compute.clusters
      WHERE cluster_source = 'JOB') USING (cluster_id)
WHERE n.start_time >= {month}
GROUP BY 1"""

# one row per finished job run; "recent" is the last 14 days, "base" is older than 70 days
RUNS = """
WITH attempts AS (
  SELECT job_id, job_run_id, run_id, min(period_start_time) AS started,
         max(result_state) AS state, max(setup_duration_seconds) AS setup_s,
         max(execution_duration_seconds) AS exec_s
  FROM system.lakeflow.job_task_run_timeline GROUP BY 1, 2, 3),
runs AS (
  SELECT job_id, job_run_id, min(started) AS started, sum(exec_s) AS exec_s,
         max(setup_s) AS setup_s
  FROM attempts GROUP BY 1, 2
  HAVING count(*) FILTER (state IS NULL) = 0)"""
PERIOD = """CASE WHEN started >= {recent} THEN 'recent'
              WHEN started < {base} THEN 'base' END AS period"""
# system tables only
CHANGE_SYSTEM = RUNS + """,
j AS (SELECT r.*, """ + PERIOD + """ FROM runs r)
"""
# adds Spark metrics, which are NOT a system table
CHANGE = RUNS + """,
metrics AS (
  SELECT job_run_id, sum(input_bytes) AS input_b, sum(files_read) AS files,
         max(max_task_seconds / median_task_seconds) AS skew_ratio,
         sum(spill_bytes) AS spill_b
  FROM sim.spark_run_metrics GROUP BY 1),
j AS (
  SELECT r.*, m.input_b, m.files, m.skew_ratio, m.spill_b,
         """ + PERIOD + """
  FROM runs r LEFT JOIN metrics m USING (job_run_id))
"""


def ratio(column):
    return (f"median({column}) FILTER (period = 'recent') / "
            f"nullif(median({column}) FILTER (period = 'base'), 0)")


def change(select, query=CHANGE):
    return query + f"SELECT job_id AS resource, {select} FROM j GROUP BY 1"


def item(what, tables, rule, fixes, sql, chart, supplementary=None, note=None):
    return dict(what=what, tables=tables, rule=rule, fixes=fixes, sql=sql, chart=chart,
                supplementary=supplementary, note=note)


def bar(title, limit=None):
    return dict(kind="bar", title=title, limit=limit)


def scatter(x_title, y_title, x_limit=None, y_limit=None, log=False):
    return dict(kind="scatter", x_title=x_title, y_title=y_title, x_limit=x_limit,
                y_limit=y_limit, log=log)


EXPLAIN = {
    1: item(
        "An interactive cluster stays on while nobody is using it.",
        "system.compute.node_timeline (CPU per minute), system.compute.clusters (auto-termination)",
        f"CPU under {D['idle_cpu']:.0f}% (5-minute middle value) for over "
        f"{D['idle_share']:.0%} of billed time, with auto-termination over "
        f"{D['idle_timeout_ignore']} min.",
        "Shorten auto-termination; choose the timeout by replaying past idle gaps and limiting "
        "restarts.",
        """
WITH c AS (
  SELECT * FROM system.compute.clusters
  QUALIFY row_number() OVER (PARTITION BY cluster_id ORDER BY change_time DESC) = 1),
minutes AS (
  SELECT n.cluster_id,
         median(n.cpu_user_percent + n.cpu_system_percent) OVER (
           PARTITION BY n.cluster_id ORDER BY n.start_time
           RANGE BETWEEN INTERVAL 2 MINUTE PRECEDING AND INTERVAL 2 MINUTE FOLLOWING) AS cpu
  FROM system.compute.node_timeline n JOIN c USING (cluster_id)
  WHERE c.cluster_source = 'UI' AND n.driver AND n.start_time >= {month})
SELECT m.cluster_id AS resource,
       avg(CASE WHEN m.cpu < {idle_cpu} THEN 1.0 ELSE 0 END) AS value,
       any_value(c.auto_termination_minutes) AS auto_termination_minutes
FROM minutes m JOIN c USING (cluster_id) GROUP BY 1""",
        bar("Share of billed time that is idle", D["idle_share"]),
        note="CPU is a stand-in: real auto-termination follows user activity."),
    2: item(
        "A scheduled job runs on all-purpose compute, which has a higher rate than jobs compute.",
        "system.lakeflow.job_task_run_timeline (compute_ids), system.compute.clusters "
        "(cluster_source)",
        "A job with at least 10 runs in 30 days on a cluster created from the UI or API.",
        "Move to jobs compute. Serverless is not compared, because it is not like for like.",
        """
WITH {job_compute}, c AS (
  SELECT DISTINCT cluster_id, cluster_source FROM system.compute.clusters),
recent AS (
  SELECT DISTINCT job_id, job_run_id FROM system.lakeflow.job_task_run_timeline
  WHERE period_start_time >= {month})
SELECT jc.job_id AS resource,
       count(DISTINCT jc.job_run_id) FILTER (c.cluster_source IN ('UI', 'API')) AS value
FROM jc JOIN recent USING (job_id, job_run_id) JOIN c USING (cluster_id)
GROUP BY 1""",
        bar("Runs on all-purpose compute in 30 days", 10)),
    3: item(
        "A job cluster has much more CPU and memory than the job uses.",
        "system.compute.node_timeline, system.compute.clusters, "
        "system.lakeflow.job_task_run_timeline",
        f"95th percentile CPU under {D['oversize_cpu']:.0f}% and memory under "
        f"{D['oversize_mem']:.0f}% for 30 days.",
        "Fewer workers or smaller nodes, only if projected use and the deadline stay safe. A "
        "skewed job is not resized until the skew is fixed.",
        JOB_USE, scatter("95th percentile CPU %", "95th percentile memory %",
                         D["oversize_cpu"], D["oversize_mem"]),
        note="A job inside the lower-left box can be on hold: a skewed job leaves most of the "
             "cluster idle, so fix the skew first."),
    4: item(
        "A job cluster is short of memory: it runs full and swaps to disk.",
        "system.compute.node_timeline (CPU, memory, swap)",
        f"95th percentile CPU over {D['under_cpu']:.0f}%, memory over {D['under_mem']:.0f}% "
        f"and average swap over {D['under_swap']:.0f}%.",
        "Memory-optimized nodes or more workers. Claim a saving only if total DBU cost falls.",
        JOB_USE, scatter("95th percentile CPU %", "95th percentile memory %",
                         D["under_cpu"], D["under_mem"])),
    5: item(
        "A job runs on GPU machines but barely uses the GPUs.",
        "system.compute.node_types (gpu_count). System tables do not record GPU use.",
        f"Average GPU use under {D['gpu_util']:.0f}%.",
        "Test CPU nodes or a smaller GPU. With the invented rates, no DBU saving is claimed.",
        """
WITH {job_compute}
SELECT j.job_id AS resource, avg(g.gpu_util_percent) AS value
FROM sim.gpu_utilization g
JOIN (SELECT DISTINCT job_id, cluster_id FROM jc) j USING (cluster_id)
GROUP BY 1""",
        bar("Average GPU use %", D["gpu_util"]), supplementary="sim.gpu_utilization"),
    6: item(
        "Photon is on, but the job is not faster enough to pay its higher DBU use.",
        "system.billing.usage (product_features.is_photon, DBUs per run)",
        f"With at least 10 runs each way, DBUs per TB with Photon are over "
        f"{D['photon_dbu_ratio']} times those without.",
        "Turn Photon off for this job, then confirm with a test run.",
        """
WITH per_run AS (
  SELECT usage_metadata.job_id AS job_id, usage_metadata.job_run_id AS job_run_id,
         product_features.is_photon AS photon, sum(usage_quantity) AS dbus
  FROM system.billing.usage
  WHERE billing_origin_product = 'JOBS' AND usage_metadata.job_run_id IS NOT NULL
  GROUP BY 1, 2, 3),
sized AS (
  SELECT p.*, p.dbus / nullif(m.input_b / 1e12, 0) AS dbu_per_tb
  FROM per_run p JOIN (SELECT job_run_id, sum(input_bytes) AS input_b
                       FROM sim.spark_run_metrics GROUP BY 1) m USING (job_run_id))
SELECT job_id AS resource,
       median(dbu_per_tb) FILTER (photon) / median(dbu_per_tb) FILTER (NOT photon) AS value
FROM sized GROUP BY 1
HAVING count(*) FILTER (photon) >= 10 AND count(*) FILTER (NOT photon) >= 10""",
        bar("DBUs per TB: Photon divided by no Photon", D["photon_dbu_ratio"]),
        supplementary="sim.spark_run_metrics (input size, for a fair comparison)",
        note="Only jobs that have run both ways can be compared."),
    7: item(
        "A job still uses an old Databricks Runtime version.",
        "system.compute.clusters (dbr_version), system.lakeflow.job_task_run_timeline",
        f"Major runtime version below {D['old_dbr_major']} (a threshold chosen for this project).",
        "Upgrade after compatibility testing. No saving is claimed without test evidence.",
        """
WITH {job_compute}
SELECT jc.job_id AS resource,
       min(try_cast(split_part(c.dbr_version, '.', 1) AS INTEGER)) AS value
FROM jc JOIN system.compute.clusters c USING (cluster_id)
GROUP BY 1""",
        bar("Oldest major runtime version used", D["old_dbr_major"])),
    8: item(
        "A job is slower because it now processes much more data. This is not automatically waste.",
        "system.lakeflow.job_task_run_timeline (run time)",
        f"Run time and input both over {D['growth_runtime_x']:.0f} times the earlier baseline.",
        "Confirm the growth is expected; review incremental processing or capacity.",
        change(f"{ratio('exec_s')} AS x, {ratio('input_b')} AS y"),
        scatter("Run time: recent divided by baseline", "Input: recent divided by baseline",
                D["growth_runtime_x"], D["growth_input_x"]),
        supplementary="sim.spark_run_metrics (input size)"),
    9: item(
        "A few tasks get most of the data, so the whole job waits for them.",
        "system.lakeflow.job_task_run_timeline shows the slowdown, not the cause.",
        f"Longest task over {D['skew_ratio']:.0f} times the typical (median) task.",
        "Tune adaptive query execution skew handling or salt keys. More workers do not split "
        "one large partition.",
        change("median(skew_ratio) FILTER (period = 'recent') AS value"),
        bar("Longest task divided by typical task", D["skew_ratio"]),
        supplementary="sim.spark_run_metrics (task times)"),
    10: item(
        "Memory is too small for shuffles and joins, so data spills to disk.",
        "system.lakeflow.job_task_run_timeline shows the slowdown, not the spill.",
        f"Typical spill over {D['spill_gb']:.0f} GB, with no strong skew.",
        "Fix joins and shuffle partitions, or use memory-optimized nodes.",
        change("median(spill_b) FILTER (period = 'recent') / pow(1024, 3) AS value"),
        bar("Typical spill per run, GB", D["spill_gb"]),
        supplementary="sim.spark_run_metrics (spill)",
        note="A skewed job can also spill; the rule excludes it using the skew ratio."),
    11: item(
        "A job opens far more files for about the same amount of data.",
        "system.query.history has file counts for SQL, but not for classic job runs.",
        f"Files read over {D['files_x']:.0f} times baseline while input is under "
        f"{D['files_input_x']:.0f} times.",
        "OPTIMIZE and optimized writes; subtract the compaction cost from savings.",
        change(f"{ratio('files')} AS x, {ratio('input_b')} AS y"),
        scatter("Files read: recent divided by baseline", "Input: recent divided by baseline",
                D["files_x"], D["files_input_x"]),
        supplementary="sim.spark_run_metrics (files read)"),
    12: item(
        "The job loses time before it starts working: cluster setup or queueing.",
        "system.lakeflow.job_task_run_timeline (setup_duration_seconds), job_run_timeline",
        f"Typical setup time over {D['setup_x']:.0f} times the baseline.",
        "Test instance pools, serverless or rescheduling. No DBU saving is claimed.",
        change(f"{ratio('setup_s')} AS value", CHANGE_SYSTEM),
        bar("Setup time: recent divided by baseline", D["setup_x"])),
    13: item(
        "Spot machines are taken away during runs, and work has to be repeated.",
        "system.compute.instance_events (availability_type), system.compute.clusters",
        "A cluster used more spot machines than its worker count, meaning replacements.",
        "Use on-demand or a more reliable mix. Only the DBUs spent repeating work count.",
        """
WITH {job_compute},
replaced AS (
  SELECT e.cluster_id
  FROM system.compute.instance_events e
  JOIN system.compute.clusters c USING (cluster_id)
  WHERE e.availability_type = 'SPOT'
  GROUP BY 1
  HAVING count(DISTINCT e.instance_id) > any_value(c.worker_count) + 1),
recent AS (
  SELECT DISTINCT job_id, job_run_id FROM system.lakeflow.job_task_run_timeline
  WHERE period_start_time >= {month})
SELECT jc.job_id AS resource,
       count(DISTINCT jc.job_run_id) FILTER (r.cluster_id IS NOT NULL) AS value
FROM jc JOIN recent USING (job_id, job_run_id) LEFT JOIN replaced r USING (cluster_id)
GROUP BY 1""",
        bar("Runs with replaced spot machines, 30 days", 0)),
    14: item(
        "A job became slower right after its code changed.",
        "system.lakeflow.job_task_run_timeline. System tables do not record code changes.",
        f"Typical run time after a change is over {D['code_runtime_x']} times the time before it.",
        "Roll back or fix the commit, and compare runs again.",
        """
WITH runs AS (
  SELECT job_id, job_run_id, min(period_start_time) AS started,
         sum(execution_duration_seconds) AS exec_s
  FROM system.lakeflow.job_task_run_timeline GROUP BY 1, 2)
SELECT r.job_id AS resource,
       median(exec_s) FILTER (started >= deployed_at) /
       median(exec_s) FILTER (started < deployed_at) AS value
FROM runs r JOIN sim.code_changes c USING (job_id)
GROUP BY 1""",
        bar("Run time after the change divided by before", D["code_runtime_x"]),
        supplementary="sim.code_changes",
        note="Timing suggests the cause; it does not prove it."),
    15: item(
        "A job often fails and retries, so you pay for attempts that produce nothing.",
        "system.lakeflow.job_task_run_timeline (result_state)",
        f"Over {D['failure_share']:.0%} of runs in 30 days had a failed attempt.",
        "Fix the error, limit retries and add timeouts.",
        """
SELECT job_id AS resource,
       count(DISTINCT job_run_id) FILTER (result_state = 'FAILED') * 1.0
       / count(DISTINCT job_run_id) AS value
FROM system.lakeflow.job_task_run_timeline
WHERE period_start_time >= {month}
GROUP BY 1""",
        bar("Share of runs with a failed attempt", D["failure_share"])),
    16: item(
        "Queries that need a few rows still read most of a table's files.",
        "system.query.history (read_files, pruned_files, statement_text)",
        f"Over {D['scan_share']:.0%} of files read by filtered queries on a table with no "
        "clustering.",
        "Liquid clustering or Z-order on the filter column. Avoid partitioning on a column with "
        "many values.",
        """
SELECT t.table_name AS resource,
       avg(q.read_files * 1.0 / nullif(q.read_files + q.pruned_files, 0)) AS value,
       count(*) AS queries
FROM system.query.history q
JOIN (SELECT DISTINCT table_name FROM sim.table_details) t
  ON contains(q.statement_text, t.table_name)
WHERE q.start_time >= {month} AND q.statement_text LIKE 'SELECT * FROM % WHERE %'
GROUP BY 1""",
        bar("Average share of files read", D["scan_share"]),
        supplementary="sim.table_details (clustering columns)",
        note="Real query text can be hidden unless you have the right access."),
    17: item(
        "A table has so many partitions that its files are tiny.",
        "system.query.history shows who queries it, not the table's partitions or files.",
        f"Over {D['partitions']:,} partitions and average file size under "
        f"{D['small_file_mb']:.0f} MB.",
        "Replace partitioning with liquid clustering, or compact the files.",
        """
SELECT table_name AS resource, greatest(num_partitions, 1) AS x,
       size_bytes / num_files / 1e6 AS y
FROM sim.table_details
QUALIFY row_number() OVER (PARTITION BY table_name ORDER BY snapshot_date DESC) = 1""",
        scatter("Partitions (log scale; 1 means none)", "Average file size, MB (log scale)",
                D["partitions"], D["small_file_mb"], log=True),
        supplementary="sim.table_details"),
    18: item(
        "A SQL warehouse stays running with very little query work.",
        "system.compute.warehouse_events, system.query.history, system.compute.warehouses",
        f"Query time under {D['warehouse_busy_share']:.0%} of running time, with auto-stop of "
        f"{D['warehouse_auto_stop']} min or more.",
        "Shorten auto-stop or downsize; check extra cold starts and slower queries.",
        """
WITH e AS (
  SELECT warehouse_id, event_type, event_time,
         lead(event_time) OVER (PARTITION BY warehouse_id ORDER BY event_time) AS next_time
  FROM system.compute.warehouse_events WHERE event_type IN ('STARTING', 'STOPPED')),
up AS (
  SELECT warehouse_id, sum(date_diff('second', event_time, next_time)) AS up_s FROM e
  WHERE event_type = 'STARTING' AND event_time >= {month} GROUP BY 1),
busy AS (
  SELECT q.compute.warehouse_id AS warehouse_id, sum(execution_duration_ms) / 1000 AS busy_s
  FROM system.query.history q WHERE start_time >= {month} GROUP BY 1)
SELECT warehouse_id AS resource, busy_s / up_s AS value, w.auto_stop_minutes
FROM up JOIN busy USING (warehouse_id)
JOIN system.compute.warehouses w USING (warehouse_id)""",
        bar("Query time divided by running time", D["warehouse_busy_share"]),
        note="A warehouse below the line is flagged only if its auto-stop is also long enough "
             "(hover to see it). Overlapping queries add up, so a busy one can exceed 1."),
    19: item(
        "Queries wait in a queue because the warehouse has too little capacity.",
        "system.query.history (waiting_at_capacity_duration_ms)",
        f"90th percentile queue time over {D['queue_p90_seconds']} seconds in 30 days.",
        "Allow more clusters. This is a performance fix and may raise cost.",
        """
SELECT q.compute.warehouse_id AS resource,
       quantile_cont(waiting_at_capacity_duration_ms, 0.9) / 1000 AS value
FROM system.query.history q WHERE start_time >= {month}
GROUP BY 1""",
        bar("90th percentile queue time, seconds", D["queue_p90_seconds"])),
    20: item(
        "The same heavy query runs again and again.",
        "system.query.history (statement_text, execution_duration_ms)",
        f"One statement run over {D['repeat_count']} times and over "
        f"{D['repeat_hours']:.0f} execution hours in 30 days.",
        "Refresh less often, if the data owner agrees. Rewrites or materialized views need "
        "their own test.",
        """
WITH s AS (
  SELECT q.compute.warehouse_id AS warehouse_id, statement_text, count(*) AS times_run,
         sum(execution_duration_ms) / 3.6e6 AS hours
  FROM system.query.history q WHERE start_time >= {month}
  GROUP BY 1, 2)
SELECT warehouse_id AS resource, max(times_run) AS value,
       max(hours) AS most_hours_for_one_statement
FROM s GROUP BY 1""",
        bar("Most runs of a single statement in 30 days", D["repeat_count"]),
        note="Real query text can be hidden unless you have the right access."),
    21: item(
        "Cost has no team tag, so nobody clearly owns it.",
        "system.billing.usage (custom_tags), system.billing.list_prices",
        "A resource with usage in 30 days that has no team tag.",
        "Add the tag, enforce it with a cluster or budget policy, and record an owner. No "
        "direct saving is claimed.",
        """
SELECT coalesce(u.usage_metadata.job_id, u.usage_metadata.warehouse_id,
                u.usage_metadata.cluster_id) AS resource,
       coalesce(sum(u.usage_quantity * p.pricing.effective_list."default")
                FILTER (u.custom_tags['team'] IS NULL), 0) AS value
FROM system.billing.usage u
JOIN system.billing.list_prices p
  ON p.sku_name = u.sku_name AND p.cloud = u.cloud AND p.usage_unit = u.usage_unit
 AND u.usage_start_time >= p.price_start_time
 AND (p.price_end_time IS NULL OR u.usage_start_time < p.price_end_time)
WHERE u.usage_date >= CAST({month} AS DATE)
GROUP BY 1 HAVING value > 0 ORDER BY value DESC LIMIT 15""",
        bar("Untagged cost in 30 days, USD (top 15 resources)", 0)),
}


def sql_for(source, number):
    """The query as shown to the user, with the data's own dates filled in."""
    return EXPLAIN[number]["sql"].format(
        job_compute=JOB_COMPUTE, month=source.ago(S.WINDOW_DAYS),
        recent=source.ago(S.RECENT_DAYS), base=source.ago(S.BASELINE_BEFORE_DAYS),
        idle_cpu=D["idle_cpu"]).strip()


def signal(source, number):
    """Run the shown query. "system." is dropped locally, where DuckDB reserves that name."""
    return source.query(sql_for(source, number).replace("system.", ""))
