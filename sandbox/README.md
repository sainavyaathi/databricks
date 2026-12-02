# Databricks cost sandbox

A local simulation of the recommendation engine. All data, prices and assumptions are invented.

## Run it

From this folder, in PowerShell:

```powershell
..\.venv\Scripts\python.exe run_pipeline.py --holdout   # rebuild data, print findings
..\.venv\Scripts\python.exe -m streamlit run app.py     # dashboard at http://localhost:8600
..\.venv\Scripts\python.exe -m pytest -q tests          # tests
```

To set up on another machine (needs `uv`), run from the parent folder:

```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r sandbox\requirements.txt
```

The dashboard reads `data/sandbox.duckdb`. After rebuilding data or editing settings, restart it.

## Full system tables (all 21 scenarios)

A separate database, `data/system_tables.duckdb`. The engine and dashboard do **not** read it yet.

```powershell
..\.venv\Scripts\python.exe get_data.py --refresh      # rebuild up to now (about 1 minute)
..\.venv\Scripts\python.exe get_data.py --list         # tables, row counts, latest data
..\.venv\Scripts\python.exe get_data.py --table system.query.history --days 1 --limit 20
..\.venv\Scripts\python.exe get_data.py "SELECT * FROM system.lakeflow.jobs" --csv jobs.csv
..\.venv\Scripts\python.exe -m datagen.evidence        # the signal for each scenario
```

- All times are UTC. Data changes only when you refresh.
- Close other programs using the database before refreshing.
- The same seed and `ANCHOR` keep past rows unchanged across refreshes (tested two days apart).
- Sum `usage_quantity` to net out billing corrections.
- Column names and order follow Databricks on AWS documentation (read 2026-11-30). Values, many nested details and volumes are simulated; many columns are empty. This is not a replica.
- Ground truth: `data/system_tables_ground_truth.json`.

## Layout

| File | Purpose |
|---|---|
| `engine/config.py` | Prices, thresholds, assumptions, TOPSIS weights |
| `engine/generate.py` | Synthetic data and ground truth |
| `engine/detect.py` | Detection and root-cause rules |
| `engine/recommend.py` | Option comparison and justification |
| `engine/urgent.py` | Deadline-missing jobs: urgent track, outside TOPSIS |
| `engine/prioritize.py` | TOPSIS, simple-ranking check, weight sensitivity |
| `engine/evaluate.py` | Precision, recall, root-cause accuracy |
| `app.py` | Dashboard |

## Data

Schemas `billing`, `compute` and `lakeflow` mimic a **subset** of Databricks system tables. Add the `system.` prefix on Databricks (DuckDB reserves that name). Column names and types have **not** been checked against current Databricks documentation.

Schema `sim` is not in system tables: Spark stage metrics, run input sizes, node DBU rates, and deadline and business-impact values. The engine needs a real source for each before it can run on Databricks.

Simplifications:

- `node_timeline` has one cluster-level row per 5 minutes, not one per node per minute.
- Each job keeps one cluster ID instead of a new one per run.
- One workspace; no serverless or SQL warehouses yet.
- Startup time is not billed (unverified assumption).
- Projected savings do not account for future workload growth.

## Scenarios

| Included | Expected result |
|---|---|
| 2 idle all-purpose clusters | Found |
| 2 scheduled jobs on all-purpose compute | Found |
| 2 oversized job clusters | Found |
| 1 skew-driven slowdown | Found and diagnosed |
| 2 untagged clusters | Found (governance track) |
| Slowdown from data growth | Diagnosed as growth, not waste |
| Low CPU with high memory; bursty CPU; light interactive use | Not flagged |
| Skewed cluster that looks oversized | Resize deferred |

## What the accuracy score means

The generator and the rules were written together, and the problems are clear-cut. Extra random seeds change noise and magnitudes, not the kinds of scenario. A high score shows the code works on these cases, **not** that it will be accurate on real data.
