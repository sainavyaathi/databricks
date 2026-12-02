"""All prices, thresholds, assumptions and weights. Every number here is invented
or a placeholder; edit it to change the engine's behaviour."""
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"

END_DATE = date(2026, 11, 29)   # last day of simulated data
DAYS = 180
WINDOW_DAYS = 30                # "monthly" figures use the last 30 days
SAMPLE_MINUTES = 5              # simplified node_timeline interval
DEFAULT_SEED = 42

# Illustrative Databricks list prices (USD per DBU). NOT real prices.
LIST_PRICES = {"SIM_JOBS_COMPUTE": 0.15, "SIM_ALL_PURPOSE_COMPUTE": 0.55}

# name: (vCPUs, memory GB, DBU per hour). Invented.
NODE_TYPES = {
    "sim.medium": (4, 16, 1.0),
    "sim.large": (8, 32, 2.0),
    "sim.xlarge": (16, 64, 4.0),
}

HOURLY_ENGINEERING_COST = 60.0  # used only for payback and 12-month benefit
# options within this share of the best 12-month benefit count as a near tie;
# the lowest-risk one wins
NEAR_TIE_SHARE = 0.10

DETECTION = {
    "idle_cpu_percent": 5.0,
    "idle_share_min": 0.30,
    "idle_monthly_cost_min": 100.0,
    "idle_timeout_ignore_at_or_below": 15,
    "ap_job_min_runs": 10,
    "ap_job_min_monthly_savings": 25.0,
    "slow_baseline_runs": 30,
    "slow_min_baseline_runs": 14,
    "slow_mad_multiplier": 3.0,
    "slow_ratio_min": 1.5,
    "slow_min_extra_cost_per_run": 1.0,
    "slow_recent_runs": 14,
    "slow_recent_share_min": 0.6,
    "growth_input_share_of_runtime": 0.5,
    "skew_task_ratio_min": 5.0,
    "skew_max_input_ratio": 1.5,
    "oversize_p95_cpu_max": 40.0,
    "oversize_p95_mem_max": 50.0,
    "oversize_min_runs": 10,
    "deadline_recent_runs": 14,
    "deadline_min_misses": 3,
    "required_tag": "team",
    "untagged_monthly_cost_min": 10.0,
}

# "low" / "high" mean the low-savings and high-savings cases.
ASSUMPTIONS = {
    "idle": {
        "timeouts": [15, 30, 60, 90, 120],
        "realized_share": {"low": 0.8, "expected": 0.95, "high": 1.0},
        "max_restarts_per_week": 5.0,
        "risk": {15: 2, 30: 1, 60: 1, 90: 1, 120: 1},
        "effort_hours": 0.5,
    },
    "jobs_compute": {
        "runtime_factor": {"low": 1.10, "expected": 1.0, "high": 1.0},
        "added_startup_minutes": 5.0,  # assumed unbilled; verify
        "effort_hours": 2.0, "risk": 1,
    },
    "rightsize": {
        # runtime multiplier = (old capacity / new capacity) ** alpha
        "alpha": {"low": 0.6, "expected": 0.4, "high": 0.2},
        "max_projected_p95": 75.0,
        "effort_hours": 2.0,
    },
    "fix_skew": {
        "excess_runtime_removed": {"low": 0.7, "expected": 0.9, "high": 1.0},
        "effort_hours": 8.0, "risk": 2,
    },
    "double_workers": {
        "speedup": {"low": 1.3, "expected": 1.7, "high": 2.0},
        "effort_hours": 0.5, "risk": 1,
    },
    "photon": {
        "speedup": {"low": 1.2, "expected": 1.5, "high": 1.8},
        "dbu_multiplier": 1.5,  # assumed; check the real rate for your SKU
        "effort_hours": 2.0, "risk": 2,
    },
}

# TOPSIS. Weights are placeholders until the team sets them (for example by AHP).
WEIGHTS = {
    "monthly_savings": 0.35, "effort_hours": 0.15, "risk": 0.15,
    "confidence": 0.15, "business_impact": 0.10, "waste_growth": 0.10,
}
# Fixed (worst, best) reference points prevent rank reversal.
SCALES = {
    "monthly_savings": (0.0, 10000.0),  # log-scaled
    "effort_hours": (40.0, 0.0),
    "risk": (5.0, 1.0),
    "confidence": (1.0, 3.0),           # 1 Low, 2 Medium, 3 High
    "business_impact": (1.0, 5.0),
    "waste_growth": (-1.0, 1.0),
}
