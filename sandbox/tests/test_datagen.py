import json
from datetime import datetime

import duckdb
import pytest

from datagen import catalog as K
from datagen.build import ALL_TABLES, build
from datagen.evidence import QUERIES
from get_data import local_sql, query

NOW = datetime(2026, 11, 30, 15, 20)


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    return build(42, NOW, tmp_path_factory.mktemp("sys") / "a.duckdb")


def one(db, sql):
    return query(sql, db).iloc[0, 0]


def test_columns_match_the_declared_layout(db):
    for table, schema in ALL_TABLES.items():
        got = list(query(f"DESCRIBE {table}", db).column_name)
        assert got == [name for name, _ in schema], table
    # documented column counts
    expected = {"billing.usage": 18, "billing.list_prices": 8, "compute.clusters": 27,
                "compute.node_types": 5, "compute.node_timeline": 17,
                "compute.instance_events": 10, "compute.warehouses": 13,
                "compute.warehouse_events": 6, "lakeflow.jobs": 20,
                "lakeflow.job_tasks": 9, "lakeflow.job_run_timeline": 22,
                "lakeflow.job_task_run_timeline": 18, "query.history": 44}
    assert {t: len(ALL_TABLES[t]) for t in expected} == expected


def test_every_table_has_rows(db):
    for table in ALL_TABLES:
        assert one(db, f"SELECT count(*) FROM {table}") > 0, table


@pytest.mark.parametrize("number", sorted(K.SCENARIOS))
def test_scenario_signal_is_retrievable(db, number):
    answers = json.loads(db.with_name("a_ground_truth.json").read_text())
    expected = {a["resource_id"] for a in answers if a["scenario"] == number}
    if number == 3:
        expected.add("109")  # skewed job also looks oversized
    if number == 20:
        expected = {"wh0000000000a020"}
    found = set(query(QUERIES[number], db).resource_id.astype(str))
    assert found == expected


def test_nothing_is_later_than_now(db):
    for table, column in (("billing.usage", "usage_end_time"),
                          ("compute.node_timeline", "end_time"),
                          ("compute.instance_events", "event_time"),
                          ("compute.warehouse_events", "event_time"),
                          ("lakeflow.job_run_timeline", "period_end_time"),
                          ("lakeflow.job_task_run_timeline", "period_end_time"),
                          ("query.history", "end_time"),
                          ("sim.gpu_utilization", "end_time")):
        assert one(db, f"SELECT max({column}) FROM {table}") <= NOW, table


def test_data_is_recent_and_covers_180_days(db):
    assert (NOW - one(db, "SELECT max(usage_end_time) FROM billing.usage")).total_seconds() < 7200
    assert one(db, "SELECT count(DISTINCT usage_date) FROM billing.usage") == 180


def test_corrections_cancel_out(db):
    assert one(db, "SELECT count(*) FROM billing.usage WHERE record_type='RETRACTION'") > 0
    assert one(db, """SELECT count(*) FROM (
        SELECT usage_start_time, usage_metadata, sku_name, product_features
        FROM billing.usage GROUP BY ALL HAVING sum(usage_quantity) <= 0)""") == 0


def test_run_slices_stay_within_one_clock_hour(db):
    for table in ("lakeflow.job_run_timeline", "lakeflow.job_task_run_timeline"):
        assert one(db, f"""SELECT count(*) FROM {table} WHERE period_end_time >
            date_trunc('hour', period_start_time) + INTERVAL 1 HOUR""") == 0
    assert one(db, """SELECT count(*) FROM (SELECT run_id FROM lakeflow.job_run_timeline
        GROUP BY run_id HAVING count(result_state) > 1)""") == 0


def test_ids_join_across_tables(db):
    checks = {
        "usage cluster without a cluster row": """SELECT count(*) FROM billing.usage
            WHERE usage_metadata.cluster_id IS NOT NULL AND usage_metadata.cluster_id
            NOT IN (SELECT cluster_id FROM compute.clusters)""",
        "usage price missing": """SELECT count(*) FROM billing.usage u WHERE sku_name
            NOT IN (SELECT sku_name FROM billing.list_prices)""",
        "unknown warehouse in queries": """SELECT count(*) FROM query.history WHERE
            compute.warehouse_id NOT IN (SELECT warehouse_id FROM compute.warehouses)""",
        "task run without job task": """SELECT count(*) FROM lakeflow.job_task_run_timeline r
            ANTI JOIN lakeflow.job_tasks t USING (job_id, task_key)""",
    }
    for name, sql in checks.items():
        assert one(db, sql) == 0, name


def test_real_table_names_work():
    assert local_sql("SELECT * FROM system.query.history") == "SELECT * FROM query.history"
    assert local_sql("select system.billing.usage") == "select billing.usage"


def test_later_refresh_does_not_rewrite_history(db, tmp_path):
    later = build(42, datetime(2026, 12, 2, 9, 5), tmp_path / "b.duckdb")
    con = duckdb.connect()
    con.execute(f"ATTACH '{db.as_posix()}' AS old (READ_ONLY)")
    con.execute(f"ATTACH '{later.as_posix()}' AS new (READ_ONLY)")
    start = "TIMESTAMP '2026-06-10'"  # inside both 180-day windows
    for table, column in (("billing.usage", "usage_end_time"),
                          ("compute.node_timeline", "end_time"),
                          ("query.history", "end_time"),
                          ("lakeflow.job_task_run_timeline", "period_end_time"),
                          ("compute.instance_events", "event_time"),
                          ("sim.spark_run_metrics", None)):
        where = (f"WHERE {column} >= {start} AND {column} <= TIMESTAMP '{NOW}'"
                 if column else "WHERE true")
        if table == "billing.usage":  # corrections can arrive two days later
            where += f" AND ingestion_date <= DATE '{NOW.date()}'"
        if table == "sim.spark_run_metrics":  # no time column: filter through its runs
            where = ("WHERE job_run_id IN (SELECT job_run_id FROM old.lakeflow."
                     f"job_task_run_timeline WHERE period_start_time >= {start})"
                     " AND task_run_id IN (SELECT task_run_id FROM old.sim.spark_run_metrics)")
        missing = con.execute(
            f"SELECT count(*) FROM (SELECT * FROM old.{table} {where} "
            f"EXCEPT ALL SELECT * FROM new.{table} {where})").fetchone()[0]
        assert missing == 0, table
    con.close()
