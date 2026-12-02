# Project Context: Databricks Cost Recommendation Engine

Last updated: 2026-11-30

This is the reference file for the project. Read it before continuing work, and update it when a decision changes.

## 1. Goal

Build an engine that reduces Databricks compute cost by optimizing usage. It must:

1. Find problems that cause extra spend.
2. Recommend fixes, and justify why the chosen fix is better than the alternatives.
3. Prioritize which problem to solve first.
4. Show the findings on an interactive dashboard.

## 2. Status

| Item | Status |
|---|---|
| Overall design | Drafted (this file) |
| Local sandbox in `sandbox/` (see `sandbox/README.md`) | Built for the first five scenarios |
| Synthetic data schema and generator | First version; subset of tables, columns not yet checked against Databricks docs |
| Detection and diagnosis rules | First five scenarios |
| Recommendation comparison | First five scenarios |
| TOPSIS prioritization | Built with example weights; AHP not built |
| Dashboard | First version, six pages |
| GPU, data layout, SQL warehouse, serverless and other catalog items | Not started |

**Sandbox setup:** Python 3.12 in `.venv/` (created with uv). Packages: DuckDB, pandas, NumPy, Plotly, Streamlit, pytest.

**Choices made while building (proposed; settings in `sandbox/engine/config.py`)**

- Options within 10% of the best 12-month net benefit are a near tie; the lowest-risk one wins.
- Idle timeouts tested: 15, 30, 60, 90 and 120 minutes, with at most 5 extra restarts a week. The 90 and 120 options were added after one idle cluster had no eligible fix.
- A cluster with an open slowdown is not assessed for resizing until the slowdown is resolved.
- Potential savings count only the largest saving per cluster.

**Dashboard address:** http://localhost:8600 (port 8501 is used by another app on this machine).

**Latest check (2026-11-30):** 12 tests pass. All injected scenarios were detected on seed 42 and five other seeds. This does not show real-world accuracy (see `sandbox/README.md`).

**Confirmed by the team**

- Recommendations cover Databricks compute only: jobs compute, all-purpose compute, SQL warehouses and serverless.
- Cost means Databricks cost only. Cloud provider pricing is excluded (section 3).
- No access to real system tables. We will create the needed tables locally with about 180 days of data.
- The final output includes an interactive dashboard.
- We plan to use TOPSIS to prioritize problems.
- Jobs that are missing their deadline are marked urgent and handled outside TOPSIS (confirmed 2026-11-30). Proposed details: urgent means at least 3 of the last 14 runs over the deadline; urgent jobs are ordered by business impact, then by how far over; a fix that restores the deadline can be recommended even if it adds cost. Code: `sandbox/engine/urgent.py`.

**Proposed, not yet confirmed:** everything else in this file, including the pipeline stages, TOPSIS conditions, weights, thresholds, tech stack and first five scenarios.

**Full system tables (built 2026-11-30, at the user's request):** `sandbox/data/system_tables.duckdb`, covering all 21 scenarios in section 5.

- Code: `sandbox/datagen/`. Retrieval: `sandbox/get_data.py` (`--refresh` rebuilds up to the current time; accepts `system.` table names). One signal query per scenario: `python -m datagen.evidence`.
- 14 system tables: billing.usage, billing.list_prices; compute.clusters, node_types, node_timeline, instance_events, warehouses, warehouse_events; lakeflow.jobs, job_tasks, job_run_timeline, job_task_run_timeline; query.history. Column names and order follow the Databricks on AWS documentation read on 2026-11-30.
- Supplementary: sim.spark_run_metrics, gpu_utilization, table_details, code_changes, node_dbu_rates, workload_requirements (plus sim.build_info).
- AWS labels and node names are a placeholder; the cloud is still undecided. All prices, DBU rates, SKU names, deadlines and impact scores are invented.
- Not generated: compute.instance_pools, lakeflow.pipelines, lakeflow.pipeline_update_timeline.
- Problem start dates are fixed relative to `ANCHOR` in `sandbox/datagen/catalog.py`, so refreshes keep history. Move it forward after about two months; doing so changes history.
- **Not yet connected:** the engine and dashboard still read the older `sandbox.duckdb`.

**Current application (2026-12-01): `app/`** (see `app/README.md`), http://localhost:8700.

- User's instruction: use the new system tables and **do not fetch data from the previous app** (`finops-cost-cockpit`). The app uses no code or data from it.
- Pages: Cost overview, Findings, Recommendations, Priority, Scenarios and assumptions.
- Cost overview filters: date range (7/30/90/180 days), department, workload type (only types with spend; resets to All types). No workspace filter. This supersedes the earlier pending sandbox filter changes.
- All 21 scenarios have detection rules. Savings are claimed only where the tables support an estimate. One waste flag per resource; the largest saving counts.
- Choices to confirm: idle auto-stop limit of 5 extra restarts a week; warehouse limit of 20 extra cold starts a week; all fix assumptions and TOPSIS weights.
- Top bar (2026-12-01): data source and "through" time at the top left; Light/Dark toggle and Reload data (regenerates the system tables up to now) at the top right. Spend over time is red (rose) / green (fell or same) segments: daily for 7 days, weekly (Monday to Sunday) for 30/90/180 days; partial days/weeks are hollow markers. Colours were softened (muted department palette, separate calm palette for workload types). "Spend by department" notes it follows the selected filters.
- Spend by department (2026-12-01): ECharts stacked bars (`app/components/stacked_bar`, official ECharts 6.1.0 file verified against the npm checksum). Rows follow the date range filter: days for 7, calendar weeks (Monday to Sunday) for 30, calendar months for 90/180. Fixed colour per department; hover dims the others.
- Findings tab (2026-12-01): filters for department, track and workload type; the table, the "Show evidence for" list and the caption follow them. Each evidence item opens to an explanation (what it is, how it was measured, the detector's own flag rule and whether the finding meets it, how unflagged resources compare). Late jobs also show their deadline evidence. Code: `app/finops/evidence.py`.
- The older `sandbox/app.py` dashboard and `sandbox/engine/` read the old five-scenario database and are superseded.

## 3. Cost scope

**In scope:** the Databricks charge for compute usage (DBUs).

**Out of scope:** all cloud provider pricing, including VMs, disks, storage and networking. We do not model it, add it to any cost, or count it as savings.

`Databricks cost = DBUs used (system.billing.usage.usage_quantity) x unit price (system.billing.list_prices)`

Keep only DBU-measured usage. List prices do not reflect negotiated discounts.

**Runtime:** report runtime next to cost for every option. Record end-to-end duration (queue, startup, execution) for deadline checks, execution runtime for diagnosis, and DBU usage for cost. Runtime is not always the same as billed time.

**What this means for recommendations**

| Topic | Rule |
|---|---|
| Spot instances | Excluded as a savings recommendation. Spot discounts apply to the cloud VM charge, not the DBU rate. Spot interruptions stay as a possible cause of slowdowns, because longer runtime can use more DBUs. |
| VACUUM and storage cleanup | Excluded. The saving is mainly cloud storage. |
| Data layout, small files | Included only for the effect on runtime and DBUs. |
| Instance pools | Reduce startup wait. Do not claim savings without evidence of lower DBU cost. |
| Node type changes | Compare DBUs per hour and resulting runtime. |
| Serverless | Show its Databricks cost. Its price includes infrastructure, but classic DBU cost does not, so label any classic-versus-serverless comparison "not like for like". Proposed: leave these switches out of ranked savings. |
| Optimization work | Count the DBUs used by OPTIMIZE, predictive optimization and materialized view refreshes as added cost. |

## 4. Pipeline

Detect -> Diagnose root cause -> Compare fixes -> Prioritize -> Dashboard

A slow pipeline is a symptom, not a problem. Each root cause needs a different fix.

## 5. Recommendation catalog

Numeric thresholds in detection rules must be configurable.

### 5.1 Compute

| Problem | Detection signal | Possible fixes | When each applies |
|---|---|---|---|
| Idle all-purpose cluster | Billed time with little activity | Shorten auto-termination | Set from the observed gaps between uses; allow for restart delay |
| Scheduled job on all-purpose compute | Job runs billed under an all-purpose SKU | Move to jobs compute | The usual default for scheduled work |
| Oversized cluster | Low peak CPU and memory over many runs | Fewer workers; smaller nodes; autoscaling | Autoscaling for variable load; fixed smaller size for stable load |
| Undersized cluster | High memory use, spill, out-of-memory retries | Memory-optimized nodes; more workers | Memory nodes for memory pressure; workers for CPU-bound parallel work. Savings only if Databricks cost falls |
| Unneeded GPU | GPU nodes with no GPU library or low GPU use | CPU nodes; smaller GPU | CPU if no GPU work; smaller GPU if use is real but light |
| Photon mismatch | Compare cost per run with it on and off | Enable or disable | Enable only if the runtime gain outweighs the higher DBU rate |
| Old runtime | Outdated runtime version | Upgrade | After compatibility testing; claim savings only with evidence |

### 5.2 Jobs and pipelines (slowdowns and failures)

| Cause | Evidence | Fix |
|---|---|---|
| Data growth | Input size grew along with runtime | Incremental processing; resize if growth is legitimate |
| Data skew | A few tasks run far longer than the median | Tune adaptive query execution skew handling; salt keys |
| Spill or shuffle pressure | High spill bytes | Fix joins and shuffle partitions; add memory |
| Small files | Many files, small average size | OPTIMIZE, optimized writes, predictive optimization |
| Startup or queueing delay | Long wait, normal execution time | Reschedule; pools. Check whether the wait is billed before claiming savings |
| Spot interruptions | Node loss and recomputation | More reliable instance mix or on-demand; judge on DBU cost and deadlines |
| Code or config change | Slowdown starts at a change | Roll back or fix |
| Repeated failures | High retry and failed-run cost | Fix the error; limit retries; add timeouts |

### 5.3 Data layout, SQL and governance

| Problem | Detection signal | Possible fixes |
|---|---|---|
| Poor data layout | Many bytes or files scanned for selective queries | Liquid clustering (preferred for new tables); partitioning for very large tables with stable, low-cardinality filters; Z-order on existing tables |
| Over-partitioning | Many tiny partitions | Remove partitioning and use liquid clustering; compact files |
| Oversized or idle SQL warehouse | Low load, long idle periods | Downsize; shorten auto-stop; consolidate |
| Overloaded warehouse | Queued queries | Add clusters for concurrency; increase size for heavy queries. May raise cost, so treat as performance unless Databricks cost falls |
| Expensive repeated queries | Same query run often at high total cost | Rewrite; materialized view; reduce refresh frequency |
| Untagged usage | Required tags missing | Cluster policies; serverless budget policies; backfill ownership mapping |

## 6. Justifying a recommendation

Claim only that a fix is **the best of the options evaluated, for this workload, under stated assumptions**. Show:

1. **Eligibility:** reject options that break a hard constraint (deadline, compatibility, reliability, compliance).
2. **Net savings:** (current Databricks cost per run - projected cost per run) x runs per month - new recurring Databricks cost. For idle or always-on compute, compare monthly cost directly.
3. **Payback:** one-time implementation cost / monthly net savings. If savings are zero or negative, there is no payback.
4. **Break-even:** how wrong the estimate can be before another option wins.
5. **Evidence and risk:** confidence level, side effects, rollback plan.

Always include "do nothing" as the baseline.

| Confidence | Basis |
|---|---|
| High | A/B test or replay of the same workload |
| Medium | History of the same or very similar workloads |
| Low | Rule of thumb or assumed improvement factor |

Synthetic data cannot prove real-world savings. Show low/expected/high ranges and keep assumptions in an editable table.

### Worked example: 10-minute pipeline now takes 2 hours

All figures are invented. Daily runs, 30 per month. Current Databricks cost is $12/hour. Engineering time is $60/hour (used only for payback). Evidence shows skew. A run used to cost $2 and now costs $24.

| Option | Runtime | Databricks rate | Cost per run | Monthly savings | One-time cost | Payback |
|---|---|---|---|---|---|---|
| Do nothing | 120 min | $12/h | $24.00 | $0 | $0 | Baseline |
| Double the cluster | 70 min | $24/h | $28.00 | -$120 | About $0 | None |
| Enable Photon | 80 min | $18/h | $24.00 | $0 | $120 | None |
| Fix skew | 15 min | $12/h | $3.00 | $630 | $480 | About 0.76 months |

12-month net benefit: skew fix $7,080; Photon -$120.

Justification: task times show skew; adding workers does not split an oversized partition; the skew fix has the highest 12-month net benefit. It pays back within 12 months if savings reach $40 a month.

### Example: classic versus serverless (not like for like)

All figures are invented. A job runs 30 times a month.

| Option | End-to-end | Databricks cost per run | Monthly Databricks cost |
|---|---|---|---|
| Classic | 15 min | $2.00 | $60 |
| Serverless | 11 min | $3.30 | $99 |

Serverless costs $39 more a month in Databricks charges and finishes 4 minutes sooner. This does not show which is cheaper overall, because the serverless price includes infrastructure. Serverless usage cannot be assumed equal to classic DBUs; use a test run where possible.

## 7. Prioritization with TOPSIS

- Use TOPSIS to rank findings. Choose each fix with section 6, because TOPSIS can be unstable with only two or three options.
- One row = one finding on one resource with its chosen fix (for example, "skew fix on Job 42").

| Criterion | Better when | Example weight |
|---|---|---|
| Expected monthly net Databricks savings | Higher | 0.35 |
| Implementation effort (hours) | Lower | 0.15 |
| Implementation risk (defined 1-5 scale) | Lower | 0.15 |
| Confidence in diagnosis and estimate | Higher | 0.15 |
| Deadline or business impact (defined scale) | Higher | 0.10 |
| Waste growth rate | Higher | 0.10 |

Steps: build the matrix, normalize, apply weights, find ideal best and worst, compute distances D+ and D-, rank by D- / (D+ + D-).

| Concern | Handling |
|---|---|
| Weights | Derive with AHP and a consistency check, with stakeholder input |
| Rank reversal | Use fixed scales and fixed best and worst reference points |
| Outliers | Consider log-scaling or capping savings |
| Double counting | Do not score both current waste and expected savings without a clear reason |
| Overlapping fixes | Recalculate savings in sequence; do not add separate estimates |
| Dependencies | Apply prerequisites first (fix skew before resizing) |
| Tagging | Separate governance track, ranked by untagged Databricks spend |
| Urgent cases | Handle runaway costs and compliance breaches immediately, outside the ranking |
| Defending the ranking | Change each weight by +/-20%, rescale to total 1, report top-five stability; compare with a savings-per-effort-hour ranking |

## 8. Synthetic data (about 180 days)

Mirror real schemas. Check column names, types and retention against current Databricks documentation; real retention may be shorter than 180 days for some tables.

| Area | Tables to mimic |
|---|---|
| Cost | system.billing.usage, system.billing.list_prices |
| Compute | system.compute.clusters, node_types, node_timeline, warehouses, warehouse_events |
| Jobs | system.lakeflow.jobs, job_tasks, job_run_timeline, job_task_run_timeline |
| Queries | system.query.history |

Supplementary tables, clearly marked as not system tables: Spark stage and task metrics (skew, shuffle, spill), table details (size, file count, layout), GPU utilization, code and config change history. No cloud pricing tables.

Data requirements:

- Weekday patterns, gradual growth, month-end spikes and random noise.
- Consistent IDs, timestamps, runtimes and Databricks costs across tables.
- Injected problems, with answers in a `ground_truth` table the detection code never reads.
- False alarms, such as a longer run caused by 12 times more data.
- Measure precision, recall and root-cause accuracy on scenarios or seeds not used to tune rules.

Slowdown starting rule: compare with earlier runs of the same job. Flag runtime above median + 3 x MAD, at least 1.5 times the median, with extra Databricks cost above a minimum. Check data volume before diagnosing.

## 9. Dashboard

Proposed stack: Python, DuckDB, Streamlit, Plotly.

| Page | Contents |
|---|---|
| Overview | Total Databricks compute spend, trend, estimated avoidable cost, potential savings without overlaps |
| Cost explorer | Spend by workspace, team, job, SKU and tag coverage |
| Findings | Problem, evidence, root cause, runtime and cost history |
| Recommendation comparison | Options, runtime, Databricks cost, savings ranges, payback, rejection reasons |
| Priority | TOPSIS ranking, savings-versus-effort chart, weight sliders |
| Assumptions and accuracy | Estimate assumptions and detection test results |

## 10. Build plan

Build one complete path for five scenarios first: idle cluster, job on all-purpose compute, oversized cluster, skew-driven slowdown, untagged usage. The first four test the savings ranking; the last tests the governance track. Then add GPU, data layout, SQL and the rest.

Fields for each result: finding ID, resource, evidence, root cause, options, chosen fix, rejection reasons, savings range, effort, risk, confidence, dependencies, rank.

## 11. Open questions

1. Which cloud (AWS, Azure or GCP)? Only needed for realistic node type names, DBU rates and Databricks list prices. Keep configurable until decided.
2. Who sets the TOPSIS weights?
3. Should classic-versus-serverless switches stay out of ranked savings, as proposed in section 3?

## 12. Change log

- 2026-11-30: File created. Scope limited to Databricks compute.
- 2026-11-30: Team confirmed the compute types in scope and asked for a total-cost-of-ownership comparison.
- 2026-11-30: Team reversed the total-cost-of-ownership decision. Cost is Databricks cost only; cloud pricing is excluded.

## Findings page redesign (done)
- Findings = filters + clickable table only; row click auto-scrolls to details with the FULL recommendation open; evidence/peers/query/daily chart in closed accordions; Close button; ?finding= deep link.
- Recommendations is a secondary page (sidebar 'More'); Findings has an 'Open on the Recommendations page' button.
- Table is local component app/components/findings_table. 97 tests pass; verified in headless Edge (click, scroll, accordions, Close, no JS errors).
