"""What exists in the simulated account and which problem each item carries.
Every price, DBU rate and behaviour here is invented."""
from datetime import date, timedelta

DEFAULT_SEED = 42
WINDOW_DAYS = 180
# Problems that "start" on a date are placed relative to this fixed anchor, so
# refreshing later never rewrites history. Move it forward when the onsets have
# aged past the point where a normal baseline is still inside the window.
ANCHOR = date(2026, 11, 30)
ACCOUNT_ID = "sim-account"
WORKSPACE_ID = "1000000000000001"
CLOUD = "AWS"  # undecided by the team; only labels and node names depend on it

SCENARIOS = {
    1: "Idle all-purpose cluster", 2: "Scheduled job on all-purpose compute",
    3: "Oversized cluster", 4: "Undersized cluster", 5: "Unneeded GPU",
    6: "Photon mismatch", 7: "Old Databricks runtime", 8: "Data growth", 9: "Data skew",
    10: "Spill or shuffle pressure", 11: "Too many small files",
    12: "Startup or queueing delay", 13: "Spot interruptions", 14: "Code or config change",
    15: "Repeated job failures", 16: "Poor data layout", 17: "Over-partitioned table",
    18: "Oversized or idle SQL warehouse", 19: "Overloaded SQL warehouse",
    20: "Expensive repeated query", 21: "Untagged usage",
}

# vCPUs, memory GB, GPUs (hardware specs), invented DBU per hour
NODE_TYPES = {
    "m5.xlarge": (4, 16, 0, 0.7), "m5.2xlarge": (8, 32, 0, 1.4),
    "m5.4xlarge": (16, 64, 0, 2.8), "r5.xlarge": (4, 32, 0, 0.9),
    "r5.2xlarge": (8, 64, 0, 1.8), "g4dn.xlarge": (4, 16, 1, 0.7),
    "g4dn.4xlarge": (16, 64, 1, 2.5),
}
PHOTON_DBU_MULTIPLIER = 2.0

# SKU names are illustrative; prices are invented (USD per DBU)
PRICES = {
    "PREMIUM_JOBS_COMPUTE": 0.15, "PREMIUM_JOBS_COMPUTE_(PHOTON)": 0.15,
    "PREMIUM_ALL_PURPOSE_COMPUTE": 0.55, "PREMIUM_ALL_PURPOSE_COMPUTE_(PHOTON)": 0.55,
    "PREMIUM_SQL_COMPUTE": 0.22, "PREMIUM_SERVERLESS_SQL_COMPUTE_SIM": 0.70,
    "PREMIUM_JOBS_SERVERLESS_COMPUTE_SIM": 0.35,
}
WAREHOUSE_DBU_PER_HOUR = {"X_SMALL": 6, "SMALL": 12, "MEDIUM": 24, "LARGE": 40}

CURRENT_DBR = "16.4.x-scala2.12"
OLD_DBR = "10.4.x-scala2.12"


def days_before_anchor(n):
    return ANCHOR - timedelta(days=n)


ONSET = {
    "growth": days_before_anchor(40), "skew": days_before_anchor(38),
    "spill": days_before_anchor(36), "small_files": days_before_anchor(55),
    "startup": days_before_anchor(33), "spot": days_before_anchor(35),
    "code_change": days_before_anchor(30), "photon": days_before_anchor(60),
}


def job(job_id, name, minutes, scenarios=(), behaviour="normal", team="data-eng", **kw):
    spec = dict(
        job_id=str(job_id), name=name, minutes=minutes, scenarios=list(scenarios),
        behaviour=behaviour, team=team, hours=[2], node="m5.2xlarge", workers=6,
        cpu=60, mem=58, dbr=CURRENT_DBR, compute="job_cluster", ap_cluster=None,
        spot=False, tasks=["main"], deadline=None, impact=3, input_gb=80, gpu_util=None)
    spec.update(kw)
    return spec


JOBS = [
    job(101, "crm_export", 25, [2], compute="all_purpose", ap_cluster="0101-etl-shared",
        team="sales", hours=[2, 8, 14, 20], workers=5),
    job(102, "finance_rollup", 30, [3], team="finance", hours=[1, 7, 13, 19],
        node="m5.4xlarge", workers=12, cpu=15, mem=24, deadline=90, impact=4),
    job(103, "sessionize_events", 45, [4], hours=[3, 15], node="m5.xlarge", workers=3,
        cpu=93, mem=94, behaviour="undersized", deadline=90, impact=4),
    job(104, "tabular_scoring", 35, [5], team="ml", hours=[4, 16], node="g4dn.4xlarge",
        workers=4, cpu=65, mem=55, gpu_util=2),
    job(105, "image_embedding", 40, team="ml", hours=[5], node="g4dn.4xlarge",
        workers=3, cpu=45, mem=60, gpu_util=86),
    job(106, "json_flatten_udf", 28, [6], behaviour="photon", hours=[6, 18]),
    job(107, "legacy_billing_feed", 22, [7], team="finance", dbr=OLD_DBR, hours=[3]),
    job(108, "clickstream_growth", 12, [8], behaviour="growth", team="marketing",
        deadline=240),
    job(109, "daily_orders", 10, [9], behaviour="skew", workers=15, node="m5.4xlarge",
        hours=[2], deadline=45, impact=5),
    job(110, "customer_join", 24, [10], behaviour="spill", hours=[1, 13]),
    job(111, "sensor_compaction_reader", 18, [11], behaviour="small_files", hours=[4, 12, 20]),
    job(112, "hourly_ingest", 14, [12], behaviour="startup", hours=[0, 6, 12, 18],
        deadline=30, impact=4),
    job(113, "nightly_features", 50, [13], behaviour="spot", spot=True, team="ml",
        workers=10),
    job(114, "revenue_attribution", 20, [14], behaviour="code_change", team="finance",
        hours=[5, 17], deadline=60, impact=4),
    job(115, "vendor_sync", 16, [15], behaviour="failing", team="sales",
        hours=[2, 10, 18]),
    job(116, "customer_360", 35, [21], team=None, workers=8),
    job(117, "inventory_sync", 18, hours=[5, 17], tasks=["extract", "transform", "publish"]),
    job(118, "ml_join_memory_heavy", 25, team="ml", node="r5.2xlarge", cpu=22, mem=78,
        hours=[4, 16]),
    job(119, "bursty_loader", 20, behaviour="burst", hours=[0, 12], cpu=18, mem=32),
    job(120, "serverless_report", 8, team="analytics", compute="serverless", hours=[7]),
]

# interactive clusters: sessions per weekday, minutes per session, busy CPU range
ALL_PURPOSE = [
    dict(cluster_id="0201-analytics-adhoc", scenarios=[1], team="analytics",
         node="m5.2xlarge", workers=4, auto_term=180, sessions=3, active=(25, 60),
         cpu=(30, 70)),
    dict(cluster_id="0202-ds-sandbox", scenarios=[1, 21], team=None, node="m5.xlarge",
         workers=3, auto_term=120, sessions=3, active=(20, 50), cpu=(30, 65)),
    dict(cluster_id="0203-science-busy", scenarios=[], team="science", node="m5.2xlarge",
         workers=4, auto_term=15, sessions=1, active=(420, 540), cpu=(40, 75)),
    dict(cluster_id="0204-analytics-light", scenarios=[], team="analytics",
         node="m5.xlarge", workers=2, auto_term=120, sessions=1, active=(400, 520),
         cpu=(9, 18)),
]
ETL_CLUSTER = dict(cluster_id="0101-etl-shared", team="sales", node="m5.2xlarge",
                   workers=5, auto_term=10)

WAREHOUSES = [
    dict(warehouse_id="wh0000000000a018", name="finance-oversized", type="PRO",
         size="LARGE", min=1, max=1, auto_stop=120, team="finance", scenarios=[18],
         per_day=14, seconds=(2, 12), hours=(7, 19)),
    dict(warehouse_id="wh0000000000a019", name="analytics-overloaded", type="PRO",
         size="SMALL", min=1, max=1, auto_stop=15, team="analytics", scenarios=[19],
         per_day=720, seconds=(60, 400), hours=(9, 13)),
    dict(warehouse_id="wh0000000000a000", name="shared-serverless", type="SERVERLESS",
         size="MEDIUM", min=1, max=3, auto_stop=10, team="data-eng", scenarios=[],
         per_day=120, seconds=(4, 40), hours=(8, 18)),
    dict(warehouse_id="wh0000000000a020", name="bi-refresh", type="PRO", size="MEDIUM",
         min=1, max=1, auto_stop=10, team="marketing", scenarios=[20], per_day=0,
         seconds=(0, 0), hours=(6, 20)),
    dict(warehouse_id="wh0000000000a021", name="adhoc-untagged", type="CLASSIC",
         size="X_SMALL", min=1, max=1, auto_stop=20, team=None, scenarios=[21],
         per_day=25, seconds=(3, 30), hours=(10, 16)),
]
REPEATED_QUERY = ("SELECT campaign_id, SUM(revenue) FROM main.marketing.touchpoints t "
                  "JOIN main.sales.orders o USING (customer_id) GROUP BY campaign_id")

GB = 1024 ** 3
# files, partitions, partition columns, clustering columns, filter column
LAYOUT_TABLES = {
    "main.web.events_unclustered": dict(
        size=2000 * GB, files=8000, partitions=0, partition_by=[], cluster_by=[],
        filter="customer_id", read_share=0.97, scenario=16),
    "main.iot.device_pings_overpartitioned": dict(
        size=45 * GB, files=140000, partitions=120000,
        partition_by=["device_id", "ping_hour"], cluster_by=[], filter="ping_hour",
        read_share=0.04, scenario=17),
    "main.sales.orders_clustered": dict(
        size=900 * GB, files=3600, partitions=0, partition_by=[],
        cluster_by=["order_date", "customer_id"], filter="order_date", read_share=0.02,
        scenario=None),
}
SMALL_FILE_TABLE = "main.iot.sensor_raw"  # scenario 11
