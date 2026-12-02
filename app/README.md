# Databricks cost recommendations

Built on the simulated system tables in `../sandbox/data/system_tables.duckdb`. It uses no other
data source and nothing from any earlier application.

## Run (PowerShell, from this folder)

```powershell
..\.venv\Scripts\python.exe -m streamlit run dashboard.py   # http://localhost:8700
..\.venv\Scripts\python.exe run_engine.py                    # results in the terminal
..\.venv\Scripts\python.exe -m pytest -q tests               # tests
```

Top of every page: the data source and how far it runs, a Light/Dark toggle (kept in the URL as
`?theme=`), and **Reload data**, which generates the simulated system tables up to the current time
(about a minute; one refresh at a time) and refreshes the page. The same seed keeps past days
unchanged. The command-line equivalent is `get_data.py --refresh` in `..\sandbox`.

## Layout

| File | Purpose |
|---|---|
| `finops/settings.py` | Thresholds, fix assumptions, TOPSIS weights |
| `finops/data.py` | Reads the tables; prices usage, netting billing corrections |
| `finops/detect.py` | The 21 detection rules |
| `finops/recommend.py` | Fix comparison and justification |
| `finops/prioritize.py` | Urgent track, deferral, TOPSIS |
| `finops/pipeline.py` | Runs the steps; one waste flag per resource |
| `finops/overview.py`, `dashboard.py` | Cost overview filters and the pages |
| `finops/echart.py`, `components/stacked_bar/` | Spend by department: stacked bar chart drawn by a local ECharts 6.1.0 component (unmodified official file, Apache-2.0, checksum in `VERSION.txt`) |
| `finops/findings_table.py`, `components/findings_table/` | Findings tab: the clickable, sortable, keyboard-accessible table (small local Streamlit component, no third-party code) |
| `finops/evidence.py` | Findings tab: what each piece of evidence means, how it was measured, the flag rule it met and how other resources compare |
| `finops/explain.py` | Per-scenario explanation, identification query and chart settings |

## Limits

- All data, prices and DBU rates are simulated. Databricks cost only.
- Detection rules and data were written by the same author. Finding all 21 simulated problems
  does not show real-world accuracy.
- Many savings rest on assumed fix effects (`settings.py`). Layout savings are the least certain.
- The engine also reads `sim.*` tables (Spark metrics, GPU use, table details, code changes, DBU
  rates, deadlines). These are not Databricks system tables.
- Idle detection uses CPU as a stand-in for user activity.
- Light/Dark is the app's own styling (Streamlit 1.67 cannot switch its theme from code), so
  tables are plain HTML: no sorting or resizing.
- Spend by department: rows are days for 7 days, calendar weeks (Monday to Sunday) for 30 days
  and calendar months for 90 or 180 days. Partial weeks and months are labelled. Each department keeps one colour (the 7 biggest
  by total spend; the rest are grouped as "Other departments"). Hovering a department dims the
  others. Numbers appear only on segments wide enough to hold them.
- Spend over time is daily for 7 days and weekly (calendar weeks, Monday to Sunday) for 30, 90
  and 180 days. Red means spend rose from the previous full day or week; green means it fell or
  stayed the same. A week cut off at either end of the range, or still filling, is a hollow
  marker and is not coloured. The axis starts above $0 so changes show, which exaggerates small
  differences.
- Slowdowns compare the last 14 days with runs older than 70 days. This needs the generator's
  `ANCHOR` to be recent (see the sandbox README).
- Table and column layouts are partly checked; this has not been run on a real workspace.

## Findings page flow

The Findings page opens with only the filters and the table. Clicking a row (or Enter on it) scrolls to that finding's details: the full recommendation first (fix, justification, saving range, payback, 12-month net benefit, effort, risk, confidence, every option compared including rejected ones with reasons), then closed accordions for evidence, peer comparison, the query and the daily cost chart. Close returns to the table; `?finding=F11` deep-links. Recommendations is a secondary page under *More* in the sidebar.

