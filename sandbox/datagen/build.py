"""Write the simulated rows into DuckDB using the documented table layouts."""
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from . import catalog as K
from .schemas import FEATURES, IDENTITY, SIM_TABLES, TABLES, USAGE_METADATA
from .simulate import Sim, key_id

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DB_PATH = DATA_DIR / "system_tables.duckdb"
ALL_TABLES = {**TABLES, **SIM_TABLES}


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def usage_rows(sim):
    """Hourly billing records, including a few later corrections."""
    rows = []
    for key, (dbu, a) in sorted(sim.billing.items(), key=lambda kv: str(kv[0])):
        end = a["hour"] + timedelta(hours=1)
        if end > sim.now or dbu <= 0:
            continue  # an hour is reported only after it has ended
        record = key_id(sim.seed, *key, length=32)
        base = dict(
            record_id=record, sku_name=a["sku"], usage_start_time=a["hour"],
            usage_end_time=end, usage_date=a["hour"].date(),
            custom_tags={"team": a["team"]} if a.get("team") else {},
            usage_quantity=round(dbu, 9), record_type="ORIGINAL",
            ingestion_date=end.date(), billing_origin_product=a["product"],
            cluster_id=a.get("cluster_id"), job_id=a.get("job_id"),
            warehouse_id=a.get("warehouse_id"), node_type=a.get("node_type"),
            job_run_id=a.get("job_run_id"), job_name=a.get("job_name"),
            run_as=a.get("run_as"), owned_by=a.get("owned_by"),
            jobs_tier="CLASSIC" if a["product"] == "JOBS" and not a.get("serverless") else None,
            sql_tier=a.get("sql_tier"), is_serverless=bool(a.get("serverless")),
            is_photon=bool(a.get("photon")))
        corrected = end.date() + timedelta(days=2)
        # about 1 in 500 records is later retracted and restated
        if int(record[:6], 16) % 500 == 0 and corrected <= sim.now.date():
            wrong = round(dbu * 1.25, 9)
            rows.append(dict(base, usage_quantity=wrong))
            rows.append(dict(base, record_id=record[:30] + "r1", record_type="RETRACTION",
                             usage_quantity=-wrong, ingestion_date=corrected))
            rows.append(dict(base, record_id=record[:30] + "r2", record_type="RESTATEMENT",
                             ingestion_date=corrected))
        else:
            rows.append(base)
    return rows


def pack(fields):
    """struct_pack expression from {field: sql}."""
    return "struct_pack(" + ", ".join(f'"{k}" := {v}' for k, v in fields.items()) + ")"


def full_struct(type_text, values):
    """Every field of a STRUCT type, NULL unless given in values."""
    inner = type_text[len("STRUCT("):-1]
    fields, depth, current = [], 0, ""
    for ch in inner + ",":
        if ch == "," and depth == 0:
            fields.append(current.strip())
            current = ""
            continue
        depth += (ch == "(") - (ch == ")")
        current += ch
    out = {}
    for field in fields:
        name, kind = field.split(" ", 1)
        name = name.strip('"')
        out[name] = values.get(name, f"CAST(NULL AS {kind})")
    return pack(out)


def expressions(table):
    """SQL that builds columns which are not plain values in the frames."""
    account = {"account_id": f"'{K.ACCOUNT_ID}'", "workspace_id": f"'{K.WORKSPACE_ID}'",
               "cloud": f"'{K.CLOUD}'"}
    if table == "billing.usage":
        account.update(
            usage_unit="'DBU'", usage_type="'COMPUTE_TIME'",
            usage_metadata=full_struct(USAGE_METADATA, {
                k: f'CAST("{k}" AS VARCHAR)' for k in
                ("cluster_id", "job_id", "warehouse_id", "node_type", "job_run_id", "job_name")}),
            identity_metadata=full_struct(IDENTITY, {
                "run_as": "CAST(run_as AS VARCHAR)", "owned_by": "CAST(owned_by AS VARCHAR)"}),
            product_features=full_struct(FEATURES, {
                "jobs_tier": "CAST(jobs_tier AS VARCHAR)",
                "sql_tier": "CAST(sql_tier AS VARCHAR)",
                "is_serverless": "is_serverless", "is_photon": "is_photon"}))
    elif table == "billing.list_prices":
        account["pricing"] = ("{'default': price, 'promotional': NULL, "
                              "'effective_list': {'default': price}}")
    elif table == "compute.clusters":
        account["aws_attributes"] = "{'availability': availability}"
    elif table == "compute.node_timeline":
        account.update(
            end_time="start_time + INTERVAL 1 MINUTE",
            disk_free_bytes_per_mount_point="MAP {'/local_disk0': 150000000000}")
    elif table == "query.history":
        account.update(
            compute="{'type': compute_type, 'cluster_id': NULL, 'warehouse_id': warehouse_id}",
            executed_as="executed_by", executed_as_user_id="executed_by_user_id",
            cache_origin_statement_id="statement_id")
    return account


def load(con, table, frame):
    schema = ALL_TABLES[table]
    ddl = ", ".join(f'"{name}" {kind}' for name, kind in schema)
    con.execute(f"CREATE TABLE {table} ({ddl})")
    if frame is None or not len(frame):
        return
    special = expressions(table) if table in TABLES else {}
    select = []
    for name, kind in schema:
        if name in special:
            source = special[name]
        elif name in frame.columns:
            source = f'"{name}"'
        else:
            source = "NULL"
        select.append(f'CAST({source} AS {kind}) AS "{name}"')
    con.register("frame", frame)
    con.execute(f"INSERT INTO {table} SELECT {', '.join(select)} FROM frame")
    con.unregister("frame")


def to_frame(table, rows):
    frame = pd.DataFrame(rows)
    # dictionaries become DuckDB maps through two parallel lists
    kinds = dict(ALL_TABLES[table])
    for column in frame.columns:
        if kinds.get(column) == "MAP(VARCHAR, VARCHAR)":
            frame[column] = [{"key": list(v), "value": list(v.values())} if isinstance(v, dict)
                             else None for v in frame[column]]
    # keep whole-number columns with gaps from turning into floats
    for column in frame.columns:
        if kinds.get(column) in ("BIGINT", "INTEGER"):
            frame[column] = frame[column].astype("Int64")
    return frame


def build(seed=K.DEFAULT_SEED, now=None, path=DB_PATH):
    now = now or utc_now()
    sim = Sim(seed, now).run()
    sim.rows["billing.usage"] = usage_rows(sim)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".building")
    temp.unlink(missing_ok=True)
    con = duckdb.connect(str(temp))
    try:
        for schema in ("billing", "compute", "lakeflow", "query", "sim"):
            con.execute(f'CREATE SCHEMA "{schema}"')
        for table in ALL_TABLES:
            if table == "compute.node_timeline":
                chunks = sim.node_chunks
                frame = pd.DataFrame({k: np.concatenate([c[k] for c in chunks])
                                      for k in chunks[0]})
                frame = frame[frame.start_time + pd.Timedelta("1min") <= pd.Timestamp(now)]
            else:
                frame = to_frame(table, sim.rows.get(table, []))
                if table == "sim.gpu_utilization":
                    frame = frame[frame.end_time <= pd.Timestamp(now)]
            load(con, table, frame)
        con.execute("CREATE TABLE sim.build_info AS SELECT ?::BIGINT AS seed, "
                    "?::TIMESTAMP AS built_as_of, ?::DATE AS first_day, ?::DATE AS anchor",
                    [seed, now, sim.first_day, K.ANCHOR])
    finally:
        con.close()
    for attempt in range(6):
        try:
            os.replace(temp, path)
            break
        except PermissionError:  # another process is reading the file
            if attempt == 5:
                raise
            time.sleep(2)
    write_answers(path.with_name(path.stem + "_ground_truth.json"))
    return path


def write_answers(path):
    """Which resource carries which problem. Detection code must not read this."""
    answers = []
    for j in K.JOBS:
        answers += [dict(scenario=n, name=K.SCENARIOS[n], resource_type="job",
                         resource_id=j["job_id"]) for n in j["scenarios"]]
    for c in K.ALL_PURPOSE:
        answers += [dict(scenario=n, name=K.SCENARIOS[n], resource_type="cluster",
                         resource_id=c["cluster_id"]) for n in c["scenarios"]]
    for w in K.WAREHOUSES:
        answers += [dict(scenario=n, name=K.SCENARIOS[n], resource_type="warehouse",
                         resource_id=w["warehouse_id"]) for n in w["scenarios"]]
    for name, t in K.LAYOUT_TABLES.items():
        if t["scenario"]:
            answers.append(dict(scenario=t["scenario"], name=K.SCENARIOS[t["scenario"]],
                                resource_type="table", resource_id=name))
    path.write_text(json.dumps(sorted(answers, key=lambda a: a["scenario"]), indent=2))
