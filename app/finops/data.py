"""Everything read from the system tables. A new connection per query, closed at once,
so a data refresh can replace the database while the app is running."""
import duckdb
import pandas as pd

from . import settings as S

NO_TEAM = "No team tag"
# billing_origin_product -> workload type shown in the app
PRODUCT_TYPES = {"JOBS": "Jobs", "ALL_PURPOSE": "All-purpose clusters",
                 "INTERACTIVE": "Notebooks", "DLT": "Pipelines", "SQL": "SQL warehouses"}


class DataError(RuntimeError):
    pass


class Source:
    def __init__(self, path=None):
        self.path = path or S.db_path()
        if not self.path.exists():
            raise DataError(f"No system tables at {self.path}. In the sandbox folder run: "
                            "python get_data.py --refresh")
        self.as_of = pd.Timestamp(self.query("SELECT built_as_of FROM sim.build_info").iloc[0, 0])

    def query(self, sql: str) -> pd.DataFrame:
        with duckdb.connect(str(self.path), read_only=True) as con:
            return con.execute(sql).df()

    def last_billed(self) -> pd.Timestamp:
        """End of the latest billed hour: how far the cost data goes."""
        return pd.Timestamp(self.query("SELECT max(usage_end_time) FROM billing.usage").iloc[0, 0])

    def shown_path(self) -> str:
        """The data file as shown to people: relative to the project when possible."""
        try:
            return self.path.resolve().relative_to(S.PROJECT).as_posix()
        except ValueError:
            return f".../{self.path.name}"

    def ago(self, days: int) -> str:
        """SQL timestamp literal ``days`` before the data's build time."""
        return f"TIMESTAMP '{self.as_of - pd.Timedelta(days=days)}'"

    # ---- cost ------------------------------------------------------------
    def costs(self) -> pd.DataFrame:
        """Daily Databricks cost per resource. Every billing record is summed, including
        RETRACTION and RESTATEMENT rows, so corrections net out."""
        frame = self.query("""
            WITH priced AS (
              SELECT u.usage_date,
                     u.custom_tags['team'] AS team, u.billing_origin_product AS product,
                     u.usage_metadata.job_id AS job_id,
                     u.usage_metadata.job_run_id AS job_run_id,
                     u.usage_metadata.cluster_id AS cluster_id,
                     u.usage_metadata.warehouse_id AS warehouse_id,
                     u.usage_quantity AS dbus,
                     u.usage_quantity * p.pricing.effective_list."default" AS cost
              FROM billing.usage u
              LEFT JOIN billing.list_prices p
                ON p.sku_name = u.sku_name AND p.cloud = u.cloud
               AND p.usage_unit = u.usage_unit
               AND u.usage_start_time >= p.price_start_time
               AND (p.price_end_time IS NULL OR u.usage_start_time < p.price_end_time)
              WHERE u.usage_unit = 'DBU')
            SELECT usage_date, team, product, job_id, job_run_id, cluster_id, warehouse_id,
                   CAST(sum(dbus) AS DOUBLE) AS dbus, CAST(sum(cost) AS DOUBLE) AS cost,
                   count(*) - count(cost) AS unpriced
            FROM priced GROUP BY ALL""")
        if frame.unpriced.sum():
            raise DataError(f"{int(frame.unpriced.sum())} usage records have no list price.")
        frame["usage_date"] = pd.to_datetime(frame.usage_date)
        frame["department"] = frame.team.fillna(NO_TEAM)
        frame["workload_type"] = frame["product"].map(PRODUCT_TYPES).fillna("Other")
        return frame.drop(columns="unpriced")
