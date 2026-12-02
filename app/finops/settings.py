"""Thresholds, assumptions and weights. All are placeholders to be agreed by the team."""
import os
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]


def db_path() -> Path:
    """The new system tables. This is the application's only data source."""
    return Path(os.environ.get("FINOPS_DB", PROJECT / "sandbox" / "data" / "system_tables.duckdb"))


WINDOW_DAYS = 30            # "monthly" = the last 30 days
RECENT_DAYS = 14            # slowdowns: last 14 days ...
BASELINE_BEFORE_DAYS = 70   # ... against runs older than 70 days
ENGINEERING_COST_PER_HOUR = 60.0
NEAR_TIE_SHARE = 0.10       # within 10% on 12-month benefit: lowest risk wins

DETECT = dict(
    idle_cpu=5.0, idle_share=0.30, idle_timeout_ignore=15,
    oversize_cpu=40.0, oversize_mem=50.0,
    under_cpu=85.0, under_mem=90.0, under_swap=5.0,
    gpu_util=10.0, photon_dbu_ratio=1.5, old_dbr_major=13,
    growth_runtime_x=3.0, growth_input_x=3.0, skew_ratio=5.0, spill_gb=100.0,
    files_x=5.0, files_input_x=2.0, setup_x=3.0, code_runtime_x=1.5,
    failure_share=0.30, scan_share=0.80, partitions=10000, small_file_mb=1.0,
    warehouse_busy_share=0.05, warehouse_auto_stop=60, queue_p90_seconds=60,
    repeat_count=500, repeat_hours=10.0,
    deadline_recent_runs=14, deadline_min_misses=3,
)

# Assumed effects of fixes. (low, expected, high) are the low/expected/high SAVINGS cases.
ASSUME = dict(
    idle_timeouts=(15, 30, 60, 90, 120), idle_realized=(0.8, 0.95, 1.0),
    idle_max_restarts_week=5.0,
    jobs_runtime_factor=(1.10, 1.0, 1.0),
    rightsize_alpha=(0.6, 0.4, 0.2), max_projected_p95=75.0,
    memory_runtime_factor=(0.85, 0.70, 0.60), more_workers_runtime_factor=(0.80, 0.70, 0.65),
    skew_removed=(0.7, 0.9, 1.0), double_speedup=(1.3, 1.7, 2.0),
    photon_speedup=(1.2, 1.5, 1.8), photon_dbu_multiplier=2.0,
    spill_removed=(0.4, 0.65, 0.85),
    compaction_removed=(0.6, 0.8, 0.95), compaction_cost_share=(0.20, 0.12, 0.08),
    spot_removed=(0.7, 0.85, 0.95), rollback_removed=(0.8, 0.95, 1.0),
    failures_removed=(0.5, 0.75, 0.9),
    # layout fixes: share of scan time avoided, and how much of that shortens billed time
    scan_avoided_clustering=(0.4, 0.6, 0.8), scan_avoided_repartition=(0.2, 0.4, 0.6),
    time_to_bill=(0.2, 0.5, 0.8), optimize_cost_share=(0.20, 0.12, 0.08),
    downsize_dbu_factor=0.5, downsize_runtime_factor=1.5, max_extra_starts_week=20.0,
)

WEIGHTS = dict(monthly_savings=0.35, effort_hours=0.15, risk=0.15, confidence=0.15,
               business_impact=0.10, waste_growth=0.10)
# fixed (worst, best) reference points, so adding a finding never reorders others
SCALES = dict(monthly_savings=(0.0, 20000.0), effort_hours=(40.0, 0.0), risk=(5.0, 1.0),
              confidence=(1.0, 3.0), business_impact=(1.0, 5.0), waste_growth=(-1.0, 1.0))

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
