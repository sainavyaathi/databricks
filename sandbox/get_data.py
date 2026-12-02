"""Get data from the simulated system tables.

  python get_data.py --refresh                      rebuild up to this moment
  python get_data.py --list                         tables, row counts, latest data
  python get_data.py --table system.billing.usage --days 7 --limit 20
  python get_data.py "SELECT ... FROM system.lakeflow.jobs"
  add --csv out.csv to save a result

In Python:  from get_data import query ; df = query("SELECT ...")
"""
import argparse
import re

import duckdb
import pandas as pd

from datagen import catalog as K
from datagen.build import ALL_TABLES, DB_PATH, build, utc_now

# the column that says how recent each table's rows are
TIME_COLUMN = {
    "billing.usage": "usage_end_time", "compute.clusters": "change_time",
    "compute.node_timeline": "end_time", "compute.instance_events": "event_time",
    "compute.warehouse_events": "event_time", "lakeflow.job_run_timeline": "period_end_time",
    "lakeflow.job_task_run_timeline": "period_end_time", "query.history": "end_time",
    "sim.gpu_utilization": "start_time", "sim.table_details": "snapshot_date",
    "sim.code_changes": "deployed_at",
}


def local_sql(sql):
    """Allow real names: system.billing.usage -> billing.usage."""
    return re.sub(r"\bsystem\.(?=(billing|compute|lakeflow|query)\.)", "", sql,
                  flags=re.IGNORECASE)


def query(sql, path=DB_PATH, params=None):
    if not path.exists():
        raise SystemExit("No data yet. Run: python get_data.py --refresh")
    with duckdb.connect(str(path), read_only=True) as con:
        return con.execute(local_sql(sql), params or []).df()


def table_summary(path=DB_PATH):
    rows = []
    for table in ALL_TABLES:
        column = TIME_COLUMN.get(table)
        latest = f"max({column})" if column else "NULL"
        r = query(f"SELECT count(*) AS n, {latest} AS latest FROM {table}", path).iloc[0]
        name = table if table.startswith("sim.") else "system." + table
        rows.append(dict(table=name, rows=int(r.n),
                         latest="" if pd.isna(r.latest) else str(r.latest)))
    return pd.DataFrame(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("sql", nargs="?")
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--seed", type=int, default=K.DEFAULT_SEED)
    p.add_argument("--list", action="store_true")
    p.add_argument("--table")
    p.add_argument("--days", type=float, help="only rows from the last N days")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--csv")
    a = p.parse_args()
    if a.refresh:
        build(a.seed)
        print(f"Refreshed with seed {a.seed}.")
    result = None
    if a.table:
        name = local_sql(a.table)
        if name not in ALL_TABLES:
            p.error(f"unknown table {a.table}; use --list")
        where, order, params = "", "", []
        column = TIME_COLUMN.get(name)
        if column:
            order = f" ORDER BY {column} DESC"
            if a.days is not None:
                where, params = f" WHERE {column} >= ?", [utc_now() - pd.Timedelta(days=a.days)]
        result = query(f"SELECT * FROM {name}{where}{order} LIMIT {int(a.limit)}",
                       params=params)
    elif a.sql:
        result = query(a.sql)
    if result is not None:
        if a.csv:
            result.to_csv(a.csv, index=False)
            print(f"Saved {len(result)} rows to {a.csv}")
        else:
            print(result.to_string(index=False, max_colwidth=60))
    if a.list or (a.refresh and result is None):
        built = query("SELECT seed, built_as_of FROM sim.build_info").iloc[0]
        print(f"Data as of {built.built_as_of} UTC (seed {built.seed})")
        print(table_summary().to_string(index=False))


if __name__ == "__main__":
    main()
