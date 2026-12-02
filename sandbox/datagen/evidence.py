"""One retrieval query per scenario: the signal that makes the problem visible.

These are data checks, not the recommendation engine: thresholds are simple and
tuned to this synthetic data. Each query returns a column named resource_id.
Run:  python -m datagen.evidence
"""
AS_OF = "(SELECT built_as_of FROM sim.build_info)"
RECENT = f"{AS_OF} - INTERVAL 14 DAY"
MONTH = f"{AS_OF} - INTERVAL 30 DAY"

# which job used which compute
JOB_COMPUTE = """
job_compute AS (
  SELECT DISTINCT job_id, job_run_id, UNNEST(compute_ids) AS cluster_id
  FROM system.lakeflow.job_task_run_timeline)"""
LATEST_CLUSTER = """
latest_cluster AS (
  SELECT * FROM system.compute.clusters
  QUALIFY row_number() OVER (PARTITION BY cluster_id ORDER BY change_time DESC) = 1)"""

# per-job resource use over the last 30 days
JOB_USE = f"""
WITH {JOB_COMPUTE},
use AS (
  SELECT j.job_id,
         quantile_cont(n.cpu_user_percent + n.cpu_system_percent, 0.95) AS p95_cpu,
         quantile_cont(n.mem_used_percent, 0.95) AS p95_mem,
         avg(n.mem_swap_percent) AS swap
  FROM system.compute.node_timeline n
  JOIN (SELECT DISTINCT job_id, cluster_id FROM job_compute) j USING (cluster_id)
  WHERE n.start_time >= {MONTH} AND j.cluster_id NOT IN
        (SELECT cluster_id FROM system.compute.clusters WHERE cluster_source = 'UI')
  GROUP BY j.job_id)"""

# each job: last 14 days against its own history from more than 70 days ago
CHANGE = f"""
WITH runs AS (
  SELECT job_id, job_run_id, min(period_start_time) AS started,
         sum(execution_duration_seconds) AS run_s, max(setup_duration_seconds) AS setup_s
  FROM system.lakeflow.job_task_run_timeline
  WHERE result_state = 'SUCCEEDED' OR result_state IS NULL
  GROUP BY job_id, job_run_id),
metrics AS (
  SELECT job_run_id, sum(input_bytes) AS input_b, sum(files_read) AS files,
         max(max_task_seconds / median_task_seconds) AS skew, sum(spill_bytes) AS spill
  FROM sim.spark_run_metrics GROUP BY job_run_id),
j AS (
  SELECT r.*, m.*  EXCLUDE (job_run_id),
         CASE WHEN started >= {RECENT} THEN 'recent'
              WHEN started < {AS_OF} - INTERVAL 70 DAY THEN 'base' END AS period
  FROM runs r JOIN metrics m USING (job_run_id)),
change AS (
  SELECT job_id,
    median(run_s) FILTER (period='recent') / median(run_s) FILTER (period='base') AS runtime_x,
    median(setup_s) FILTER (period='recent') / median(setup_s) FILTER (period='base') AS setup_x,
    median(input_b) FILTER (period='recent') / median(input_b) FILTER (period='base') AS input_x,
    median(files) FILTER (period='recent') / median(files) FILTER (period='base') AS files_x,
    median(skew) FILTER (period='recent') AS skew,
    median(spill) FILTER (period='recent') / pow(1024, 3) AS spill_gb
  FROM j GROUP BY job_id)"""

QUERIES = {
    1: f"""
WITH {LATEST_CLUSTER}
SELECT n.cluster_id AS resource_id,
       avg(CASE WHEN cpu_user_percent + cpu_system_percent < 5 THEN 1 ELSE 0 END) AS idle_share
FROM system.compute.node_timeline n JOIN latest_cluster c USING (cluster_id)
WHERE c.cluster_source = 'UI' AND c.auto_termination_minutes > 15 AND n.driver
  AND n.start_time >= {MONTH}
GROUP BY n.cluster_id HAVING idle_share > 0.3""",
    2: f"""
WITH {JOB_COMPUTE}, {LATEST_CLUSTER}
SELECT job_id AS resource_id, count(DISTINCT job_run_id) AS runs
FROM job_compute JOIN latest_cluster USING (cluster_id)
WHERE cluster_source = 'UI' GROUP BY job_id""",
    # job 109 also matches while its data is skewed: fix the skew before resizing
    3: JOB_USE + " SELECT job_id AS resource_id, * FROM use WHERE p95_cpu < 40 AND p95_mem < 50",
    4: JOB_USE + " SELECT job_id AS resource_id, * FROM use "
                 "WHERE p95_cpu > 85 AND p95_mem > 90 AND swap > 5",
    5: f"""
WITH {JOB_COMPUTE}
SELECT job_id AS resource_id, avg(gpu_util_percent) AS avg_gpu_util
FROM sim.gpu_utilization JOIN (SELECT DISTINCT job_id, cluster_id FROM job_compute)
USING (cluster_id) GROUP BY job_id HAVING avg_gpu_util < 10""",
    6: """
WITH per_run AS (
  SELECT usage_metadata.job_id AS job_id, usage_metadata.job_run_id AS run_id,
         product_features.is_photon AS photon, sum(usage_quantity) AS dbus
  FROM system.billing.usage
  WHERE billing_origin_product = 'JOBS' AND usage_metadata.job_run_id IS NOT NULL
  GROUP BY ALL)
SELECT job_id AS resource_id,
       median(dbus) FILTER (photon) / median(dbus) FILTER (NOT photon) AS dbu_ratio
FROM per_run GROUP BY job_id HAVING dbu_ratio > 1.5""",
    7: f"""
WITH {JOB_COMPUTE}
SELECT DISTINCT job_id AS resource_id, dbr_version
FROM job_compute JOIN system.compute.clusters USING (cluster_id)
WHERE CAST(split_part(dbr_version, '.', 1) AS INTEGER) < 13""",
    8: CHANGE + " SELECT job_id AS resource_id, * FROM change WHERE runtime_x > 3 AND input_x > 3",
    9: CHANGE + " SELECT job_id AS resource_id, * FROM change WHERE skew > 5",
    10: CHANGE + " SELECT job_id AS resource_id, * FROM change WHERE spill_gb > 100 AND skew < 5",
    11: CHANGE + " SELECT job_id AS resource_id, * FROM change WHERE files_x > 5 AND input_x < 2",
    12: CHANGE + " SELECT job_id AS resource_id, * FROM change WHERE setup_x > 3",
    13: f"""
WITH {JOB_COMPUTE},
replaced AS (
  SELECT e.cluster_id, count(DISTINCT e.instance_id) - any_value(c.worker_count) - 1 AS extra
  FROM system.compute.instance_events e JOIN system.compute.clusters c USING (cluster_id)
  WHERE e.availability_type = 'SPOT' GROUP BY e.cluster_id HAVING extra >= 0)
SELECT job_id AS resource_id, count(*) AS interrupted_runs
FROM replaced JOIN (SELECT DISTINCT job_id, cluster_id FROM job_compute) USING (cluster_id)
GROUP BY job_id""",
    14: """
WITH runs AS (
  SELECT job_id, job_run_id, min(period_start_time) AS started,
         sum(execution_duration_seconds) AS run_s
  FROM system.lakeflow.job_task_run_timeline GROUP BY ALL)
SELECT job_id AS resource_id, commit_id,
  median(run_s) FILTER (started >= deployed_at) /
  median(run_s) FILTER (started < deployed_at) AS runtime_x
FROM runs JOIN sim.code_changes USING (job_id)
GROUP BY job_id, commit_id HAVING runtime_x > 1.5""",
    15: f"""
SELECT job_id AS resource_id,
       count(DISTINCT job_run_id) FILTER (result_state = 'FAILED') * 1.0 /
       count(DISTINCT job_run_id) AS share_of_runs_with_a_failure
FROM system.lakeflow.job_task_run_timeline
WHERE period_start_time >= {MONTH}
GROUP BY job_id HAVING share_of_runs_with_a_failure > 0.3""",
    16: f"""
WITH tables AS (
  SELECT * FROM sim.table_details
  QUALIFY row_number() OVER (PARTITION BY table_name ORDER BY snapshot_date DESC) = 1)
SELECT table_name AS resource_id,
       avg(read_files * 1.0 / (read_files + pruned_files)) AS share_of_files_read,
       median(produced_rows) AS median_rows_returned
FROM system.query.history q
JOIN tables t ON contains(q.statement_text, t.table_name)
WHERE q.start_time >= {MONTH} AND len(t.clustering_columns) = 0
  AND q.statement_text LIKE '% WHERE %' AND read_files + pruned_files > 0
GROUP BY table_name HAVING share_of_files_read > 0.8""",
    17: """
SELECT table_name AS resource_id, num_partitions, size_bytes / num_files / 1e6 AS avg_file_mb
FROM sim.table_details
QUALIFY row_number() OVER (PARTITION BY table_name ORDER BY snapshot_date DESC) = 1
    AND num_partitions > 10000 AND avg_file_mb < 1""",
    18: f"""
WITH events AS (
  SELECT warehouse_id, event_type, event_time,
         lead(event_time) OVER (PARTITION BY warehouse_id ORDER BY event_time) AS next_time
  FROM system.compute.warehouse_events WHERE event_type IN ('STARTING', 'STOPPED')),
running AS (
  SELECT warehouse_id, sum(date_diff('second', event_time, next_time)) AS up_s
  FROM events WHERE event_type = 'STARTING' AND event_time >= {MONTH}
  GROUP BY warehouse_id),
busy AS (
  SELECT compute.warehouse_id AS warehouse_id, sum(execution_duration_ms) / 1000 AS busy_s
  FROM system.query.history WHERE start_time >= {MONTH} GROUP BY ALL)
SELECT warehouse_id AS resource_id, busy_s / up_s AS busy_share, auto_stop_minutes
FROM running JOIN busy USING (warehouse_id)
JOIN system.compute.warehouses USING (warehouse_id)
WHERE busy_s / up_s < 0.05 AND auto_stop_minutes >= 60""",
    19: f"""
SELECT compute.warehouse_id AS resource_id,
       quantile_cont(waiting_at_capacity_duration_ms, 0.9) / 1000 AS p90_queue_seconds
FROM system.query.history WHERE start_time >= {MONTH}
GROUP BY ALL HAVING p90_queue_seconds > 60""",
    20: f"""
SELECT compute.warehouse_id AS resource_id, statement_text, count(*) AS times_run,
       sum(execution_duration_ms) / 3.6e6 AS execution_hours,
       sum(read_bytes) / 1e12 AS read_tb
FROM system.query.history WHERE start_time >= {MONTH}
GROUP BY ALL HAVING times_run > 500 AND execution_hours > 10""",
    21: f"""
SELECT DISTINCT coalesce(usage_metadata.job_id, usage_metadata.warehouse_id,
                         usage_metadata.cluster_id) AS resource_id
FROM system.billing.usage
WHERE cardinality(custom_tags) = 0 AND usage_start_time >= {MONTH}""",
}


if __name__ == "__main__":
    from datagen.catalog import SCENARIOS
    from get_data import query

    for number, sql in QUERIES.items():
        frame = query(sql)
        found = ", ".join(sorted(set(frame.resource_id.astype(str)))) or "NOTHING"
        print(f"{number:>2}. {SCENARIOS[number]:<36} {found}")
