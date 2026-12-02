"""Column names, order and top-level types of the mimicked system tables.

Source: Databricks on AWS documentation under /aws/en/admin/system-tables/
(billing, pricing, compute, jobs, query-history, warehouses, warehouse-events),
read 2026-11-30.

Local choices where DuckDB differs or the docs give no type:
  * timestamps are UTC stored without a time zone
  * maps are MAP(VARCHAR, VARCHAR)
  * structs/arrays whose inner fields are not documented are JSON (left NULL),
    except aws_attributes.availability and the pricing values, which are assumed
"""


def struct(*fields, kind="VARCHAR"):
    parts = [f'"{f}" {kind}' if isinstance(f, str) else f'"{f[0]}" {f[1]}' for f in fields]
    return f"STRUCT({', '.join(parts)})"


def columns(text):
    """'name TYPE; name TYPE' -> [(name, type)]."""
    return [tuple(item.strip().split(" ", 1)) for item in text.split(";") if item.strip()]


MAP = "MAP(VARCHAR, VARCHAR)"
S, TS, B = "VARCHAR", "TIMESTAMP", "BIGINT"

USAGE_METADATA = struct(
    "cluster_id", "job_id", "warehouse_id", "instance_pool_id", "node_type", "job_run_id",
    "notebook_id", "dlt_pipeline_id", "endpoint_name", "endpoint_id", "dlt_update_id",
    "dlt_maintenance_id", "metastore_id", "run_name", "job_name", "notebook_path",
    "central_clean_room_id", "source_region", "destination_region", "recipient_id",
    "associated_product", "networking_client", "app_id", "app_name",
    "private_endpoint_name", "budget_policy_id", "storage_api_type",
    "ai_runtime_workload_id", "uc_table_catalog", "uc_table_schema", "uc_table_name",
    "database_instance_id", "sharing_materialization_id", "usage_policy_id",
    "agent_bricks_id", "base_environment_id", "schema_id", "table_id")
IDENTITY = struct("run_as", "owned_by", "created_by")
FEATURES = struct(
    "jobs_tier", "sql_tier", "dlt_tier", ("is_serverless", "BOOLEAN"),
    ("is_photon", "BOOLEAN"), "serving_type", "offering_type", "performance_target",
    ("ai_runtime", struct("compute_type")), ("model_serving", struct("offering_type")),
    ("ai_gateway", struct("feature_type")), ("serverless_gpu", struct("workload_type")),
    ("ai_functions", struct("ai_function")), ("networking", struct("connectivity_type")),
    ("agent_bricks", struct("problem_type", "workload_type")))
PRICING = ('STRUCT("default" DECIMAL(20,6), "promotional" STRUCT("default" DECIMAL(20,6)), '
           '"effective_list" STRUCT("default" DECIMAL(20,6)))')
QUERY_SOURCE = struct(
    "alert_id", "sql_query_id", "dashboard_id", "notebook_id",
    ("job_info", struct("job_id", "job_run_id", "job_task_run_id")),
    "legacy_dashboard_id", "genie_space_id")


def usual(*names, kind=S):
    return [(n, kind) for n in names]


TABLES = {
    "billing.usage": usual("record_id", "account_id", "workspace_id", "sku_name", "cloud")
    + usual("usage_start_time", "usage_end_time", kind=TS)
    + [("usage_date", "DATE"), ("custom_tags", MAP), ("usage_unit", S),
       ("usage_quantity", "DECIMAL(38,12)"), ("usage_metadata", USAGE_METADATA),
       ("identity_metadata", IDENTITY), ("record_type", S), ("ingestion_date", "DATE"),
       ("billing_origin_product", S), ("product_features", FEATURES), ("usage_type", S)],

    "billing.list_prices": usual("price_start_time", "price_end_time", kind=TS)
    + usual("account_id", "sku_name", "cloud", "currency_code", "usage_unit")
    + [("pricing", PRICING)],

    "compute.clusters": columns(
        "account_id VARCHAR; workspace_id VARCHAR; cluster_id VARCHAR; cluster_name VARCHAR;"
        "owned_by VARCHAR; create_time TIMESTAMP; delete_time TIMESTAMP;"
        "driver_node_type VARCHAR; worker_node_type VARCHAR; worker_count BIGINT;"
        "min_autoscale_workers BIGINT; max_autoscale_workers BIGINT;"
        "auto_termination_minutes BIGINT; enable_elastic_disk BOOLEAN")
    + [("tags", MAP), ("cluster_source", S), ("init_scripts", "VARCHAR[]"),
       ("aws_attributes", struct("availability")), ("azure_attributes", "JSON"),
       ("gcp_attributes", "JSON")]
    + usual("driver_instance_pool_id", "worker_instance_pool_id", "dbr_version")
    + [("change_time", TS), ("change_date", "DATE"), ("data_security_mode", S),
       ("policy_id", S)],

    "compute.node_types": columns(
        "account_id VARCHAR; node_type VARCHAR; core_count DOUBLE; memory_mb BIGINT;"
        "gpu_count BIGINT"),

    "compute.node_timeline": usual("account_id", "workspace_id", "cluster_id", "instance_id")
    + usual("start_time", "end_time", kind=TS) + [("driver", "BOOLEAN")]
    + usual("cpu_user_percent", "cpu_system_percent", "cpu_wait_percent",
            "mem_used_percent", "mem_swap_percent", kind="DOUBLE")
    + usual("network_sent_bytes", "network_received_bytes", kind=B)
    + [("disk_free_bytes_per_mount_point", "MAP(VARCHAR, BIGINT)"), ("node_type", S),
       ("private_ip", S)],

    "compute.instance_events": usual("account_id", "workspace_id", "instance_id")
    + [("event_time", TS)]
    + usual("event_type", "instance_pool_id", "cluster_id", "node_type", "state",
            "availability_type"),

    "compute.warehouses": usual("warehouse_id", "workspace_id", "account_id",
                                "warehouse_name", "warehouse_type", "warehouse_channel",
                                "warehouse_size")
    + usual("min_clusters", "max_clusters", "auto_stop_minutes", kind="INTEGER")
    + [("tags", MAP), ("change_time", TS), ("delete_time", TS)],

    "compute.warehouse_events": usual("account_id", "workspace_id", "warehouse_id",
                                      "event_type")
    + [("cluster_count", "INTEGER"), ("event_time", TS)],

    "lakeflow.jobs": usual("account_id", "workspace_id", "job_id", "name", "description",
                           "creator_id")
    + [("tags", MAP), ("change_time", TS), ("delete_time", TS), ("run_as", S),
       ("trigger", "JSON"), ("trigger_type", S), ("triggers", "JSON")]
    + usual("run_as_user_name", "creator_user_name")
    + [("paused", "BOOLEAN"), ("timeout_seconds", B), ("health_rules", "JSON"),
       ("deployment", "JSON"), ("create_time", TS)],

    "lakeflow.job_tasks": usual("account_id", "workspace_id", "job_id", "task_key")
    + [("depends_on_keys", "VARCHAR[]"), ("change_time", TS), ("delete_time", TS),
       ("timeout_seconds", B), ("health_rules", "JSON")],

    "lakeflow.job_run_timeline": usual("account_id", "workspace_id", "job_id", "run_id")
    + usual("period_start_time", "period_end_time", kind=TS)
    + usual("trigger_type", "run_type", "run_name")
    + [("compute_ids", "VARCHAR[]")] + usual("result_state", "termination_code")
    + [("job_parameters", MAP)] + usual("source_task_run_id", "root_task_run_id")
    + [("compute", "JSON"), ("termination_type", S)]
    + usual("setup_duration_seconds", "queue_duration_seconds", "run_duration_seconds",
            "cleanup_duration_seconds", "execution_duration_seconds", kind=B),

    "lakeflow.job_task_run_timeline": usual("account_id", "workspace_id", "job_id", "run_id",
                                            "job_run_id", "parent_run_id")
    + usual("period_start_time", "period_end_time", kind=TS)
    + [("task_key", S), ("compute_ids", "VARCHAR[]")]
    + usual("result_state", "termination_code")
    + [("compute", "JSON"), ("termination_type", S), ("task_parameters", MAP)]
    + usual("setup_duration_seconds", "cleanup_duration_seconds",
            "execution_duration_seconds", kind=B),

    "query.history": usual("account_id", "workspace_id", "statement_id", "session_id",
                           "execution_status")
    + [("compute", struct("type", "cluster_id", "warehouse_id"))]
    + usual("executed_by_user_id", "executed_by", "statement_text", "statement_type",
            "error_message", "client_application", "client_driver",
            "cache_origin_statement_id")
    + usual("total_duration_ms", "waiting_for_compute_duration_ms",
            "waiting_at_capacity_duration_ms", "execution_duration_ms",
            "compilation_duration_ms", "total_task_duration_ms",
            "result_fetch_duration_ms", kind=B)
    + usual("start_time", "end_time", "update_time", kind=TS)
    + usual("read_partitions", "pruned_files", "read_files", "read_rows", "produced_rows",
            "read_bytes", "pruned_files_bytes", "read_files_bytes", kind=B)
    + [("read_io_cache_percent", "INTEGER"), ("from_result_cache", "BOOLEAN")]
    + usual("spilled_local_bytes", "written_bytes", "written_rows", "written_files",
            "shuffle_read_bytes", kind=B)
    + [("query_source", QUERY_SOURCE), ("query_parameters", "JSON"), ("executed_as", S),
       ("executed_as_user_id", S), ("query_tags", MAP)],
}

# NOT Databricks system tables: inputs the system tables above do not provide.
SIM_TABLES = {
    "sim.spark_run_metrics": usual("job_id", "job_run_id", "task_run_id", "task_key")
    + [("input_bytes", B), ("files_read", B), ("median_task_seconds", "DOUBLE"),
       ("max_task_seconds", "DOUBLE"), ("spill_bytes", B), ("shuffle_read_bytes", B)],
    "sim.gpu_utilization": usual("cluster_id", "instance_id")
    + usual("start_time", "end_time", kind=TS)
    + usual("gpu_util_percent", "gpu_mem_percent", kind="DOUBLE"),
    "sim.table_details": [("snapshot_date", "DATE"), ("table_name", S),
                          ("size_bytes", B), ("num_files", B), ("num_partitions", B),
                          ("partition_columns", "VARCHAR[]"),
                          ("clustering_columns", "VARCHAR[]"),
                          ("common_filter_columns", "VARCHAR[]")],
    "sim.code_changes": usual("job_id", "commit_id", "description")
    + [("deployed_at", TS)],
    "sim.node_dbu_rates": [("node_type", S), ("dbu_per_hour", "DOUBLE")],
    "sim.workload_requirements": usual("resource_type", "resource_id")
    + [("deadline_minutes", "DOUBLE"), ("business_impact", "INTEGER")],
}
