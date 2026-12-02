"""Simulate activity. Each (seed, day, resource) has its own random stream, so a
given day produces the same rows no matter when the data is rebuilt."""
import math
import uuid
import zlib
from collections import defaultdict
from datetime import date, datetime, time, timedelta

import numpy as np

from . import catalog as K

EPOCH = date(2026, 1, 1)
MINUTE = timedelta(minutes=1)


def key_id(*parts, length=16):
    return uuid.uuid5(uuid.NAMESPACE_OID, "|".join(map(str, parts))).hex[:length]


def stream(seed, day, name):
    return np.random.default_rng([seed, day.toordinal(), zlib.crc32(name.encode())])


def hour_slices(start, end):
    """Split a period at clock hours, as the jobs timeline tables do."""
    cur = start
    while True:
        boundary = cur.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        if boundary >= end:
            yield cur, end
            return
        yield cur, boundary
        cur = boundary


def tags(team):
    return {"team": team} if team else {}


class Sim:
    def __init__(self, seed, now):
        self.seed = seed
        self.now = now
        self.first_day = now.date() - timedelta(days=K.WINDOW_DAYS - 1)
        self.rows = defaultdict(list)
        self.node_chunks = []
        # (hour, resource key) -> [dbus, attributes]
        self.billing = {}

    def add(self, table, **row):
        self.rows[table].append(row)

    # ---- shared pieces -------------------------------------------------
    def bill(self, start, end, dbu_per_hour, **attrs):
        for a, b in hour_slices(start, end):
            hour = a.replace(minute=0, second=0, microsecond=0)
            key = (hour,) + tuple(str(attrs.get(k)) for k in
                                  ("cluster_id", "warehouse_id", "job_id", "job_run_id",
                                   "sku", "photon"))
            entry = self.billing.setdefault(key, [0.0, dict(attrs, hour=hour)])
            entry[0] += dbu_per_hour * (b - a).total_seconds() / 3600

    def nodes(self, rng, cluster_id, node_type, workers, start, minutes, cpu, mem,
              swap=0.2, instances=None, burst=False):
        """Per-instance, per-minute utilisation rows."""
        n = max(1, int(round(minutes)))
        base = np.datetime64(start.replace(second=0, microsecond=0), "us")
        starts = base + np.arange(n) * np.timedelta64(60, "s")
        instances = instances or [(f"i-{key_id(cluster_id, k)}", 0, n)
                                  for k in range(workers + 1)]
        for index, (instance, lo, hi) in enumerate(instances):
            hi = min(hi, n)
            if hi <= lo:
                continue
            m = hi - lo
            use = rng.normal(cpu, 3, m)
            if burst:
                use = np.where(rng.random(m) < 0.15, rng.normal(88, 4, m), use)
            use = np.clip(use, 0.3, 99.5)
            self.node_chunks.append(dict(
                cluster_id=np.full(m, cluster_id, object),
                instance_id=np.full(m, instance, object),
                start_time=starts[lo:hi], driver=np.full(m, index == 0),
                cpu_user_percent=(use * 0.88).astype("float32"),
                cpu_system_percent=(use * 0.12).astype("float32"),
                cpu_wait_percent=np.abs(rng.normal(1.5, 0.6, m)).astype("float32"),
                mem_used_percent=np.clip(rng.normal(mem, 2.5, m), 2, 99.5).astype("float32"),
                mem_swap_percent=np.abs(rng.normal(swap, swap / 5, m)).astype("float32"),
                network_sent_bytes=(use * rng.uniform(2e5, 4e5, m)).astype("int64"),
                network_received_bytes=(use * rng.uniform(2e5, 4e5, m)).astype("int64"),
                node_type=np.full(m, node_type, object),
                private_ip=np.full(m, f"10.0.{index % 250}.{zlib.crc32(instance.encode()) % 250}",
                                   object)))

    def instance_life(self, cluster_id, instance, node_type, launched, placed, ended, kind):
        for state, at, cid in (("INSTANCE_LAUNCHING", launched, None),
                               ("INSTANCE_READY", placed - timedelta(seconds=20), None),
                               ("INSTANCE_PLACED", placed, cluster_id),
                               ("INSTANCE_TERMINATED", ended, None)):
            if at > self.now:
                continue
            self.add("compute.instance_events", instance_id=instance, event_time=at,
                     event_type="INSTANCE_LAUNCHING" if state == "INSTANCE_LAUNCHING"
                     else "STATE_TRANSITION",
                     cluster_id=cid, node_type=node_type, state=state,
                     availability_type=kind)

    def cluster(self, cluster_id, name, node, workers, source, team, created, deleted,
                dbr=K.CURRENT_DBR, auto_term=None, spot=False):
        self.add("compute.clusters", cluster_id=cluster_id, cluster_name=name,
                 owned_by=f"{team or 'unknown'}@sim.example", create_time=created,
                 delete_time=deleted, driver_node_type=node, worker_node_type=node,
                 worker_count=workers, auto_termination_minutes=auto_term,
                 enable_elastic_disk=True, tags=tags(team), cluster_source=source,
                 availability="SPOT_WITH_FALLBACK" if spot else "ON_DEMAND",
                 dbr_version=dbr, change_time=created, change_date=created.date(),
                 data_security_mode="USER_ISOLATION" if source != "JOB" else "SINGLE_USER")

    # ---- jobs ----------------------------------------------------------
    def job_run(self, spec, day, hour):
        rng = stream(self.seed, day, f"job{spec['job_id']}-{hour}")
        jid, behaviour = spec["job_id"], spec["behaviour"]
        age = (day - EPOCH).days
        size = (1 + 0.0006 * age) * (0.9 if day.weekday() >= 5 else 1.0)
        size *= 1.15 if day.day >= 28 else 1.0
        size *= rng.lognormal(0, 0.04)
        runtime = spec["minutes"] * size * rng.lognormal(0, 0.06)
        cpu, mem, swap = spec["cpu"], spec["mem"], 0.2
        input_gb, files = spec["input_gb"] * size, 400 * size
        skew, spill = rng.uniform(1.2, 2.2), 0.0
        setup, queue = rng.uniform(150, 300), rng.uniform(2, 12)
        photon, attempts, final = False, 1, "SUCCEEDED"
        since = lambda name: (day - K.ONSET[name]).days
        interrupted = 0

        if behaviour == "undersized":
            swap, spill = rng.uniform(8, 18), rng.uniform(30, 80)
            if rng.random() < 0.18:
                attempts = 2  # out of memory, then retried
        elif behaviour == "photon" and since("photon") >= 0:
            photon = True
            runtime *= 0.93  # barely faster although the DBU rate doubles
        elif behaviour == "growth" and since("growth") >= 0:
            factor = rng.uniform(8.5, 10)
            runtime *= factor
            input_gb *= factor * 1.15
            files *= factor
        elif behaviour == "skew" and since("skew") >= 0:
            runtime *= rng.uniform(10, 12.5)
            input_gb *= 1.04
            skew, spill, cpu, mem = rng.uniform(18, 35), rng.uniform(20, 60), 10, 36
        elif behaviour == "spill" and since("spill") >= 0:
            runtime *= rng.uniform(2.3, 2.9)
            spill, mem = rng.uniform(150, 300), 91
            swap = rng.uniform(2, 5)
        elif behaviour == "small_files":
            grown = max(0, since("small_files"))
            files *= 1 + grown * 1.8
            runtime *= 1 + min(grown, 90) * 0.025
        elif behaviour == "startup" and since("startup") >= 0:
            setup, queue = rng.uniform(900, 1400), rng.uniform(180, 600)
        elif behaviour == "spot" and since("spot") >= 0 and rng.random() < 0.7:
            interrupted = int(rng.integers(2, 6))
            runtime *= 1 + 0.22 * interrupted
        elif behaviour == "code_change" and since("code_change") >= 0:
            runtime *= rng.uniform(2.2, 2.6)
            cpu = 78
        elif behaviour == "failing" and rng.random() < 0.55:
            attempts = int(rng.integers(2, 4))
            final = "FAILED" if rng.random() < 0.3 else "SUCCEEDED"

        triggered = datetime.combine(day, time(hour)) + timedelta(minutes=rng.uniform(0, 4))
        if triggered > self.now:
            return
        run_id = str(int(key_id(self.seed, jid, day, hour, length=12), 16))
        run_start = triggered
        cursor = triggered + timedelta(seconds=queue)
        compute_id, cluster_id = None, None
        if spec["compute"] == "job_cluster":
            cluster_id = f"{day:%m%d}-{hour:02d}0000-{key_id(run_id, length=8)}"
        elif spec["compute"] == "all_purpose":
            cluster_id = spec["ap_cluster"]
            setup = rng.uniform(5, 20)
        compute_id = [cluster_id] if cluster_id else []
        cluster_created = cursor

        task_runs, keys = [], spec["tasks"]
        for t_index, task_key in enumerate(keys):
            tries = attempts if t_index == 0 else 1
            for attempt in range(tries):
                last = attempt == tries - 1
                state = final if last else "FAILED"
                minutes = runtime / len(keys) * (rng.uniform(0.4, 0.9) if state == "FAILED" else 1)
                task_setup = setup if (t_index == 0 and attempt == 0) else rng.uniform(2, 10)
                if spec["compute"] == "serverless":
                    task_setup = rng.uniform(3, 15)
                exec_start = cursor + timedelta(seconds=task_setup)
                exec_end = exec_start + timedelta(minutes=minutes)
                end = exec_end + timedelta(seconds=20)
                task_runs.append(dict(
                    key=task_key, id=str(int(key_id(run_id, task_key, attempt, length=12), 16)),
                    start=cursor, exec_start=exec_start, exec_end=exec_end, end=end,
                    setup=task_setup, state=state, minutes=minutes))
                cursor = end
            if state == "FAILED":
                break
        run_end = cursor

        for i, t in enumerate(task_runs):
            parts = list(hour_slices(t["start"], t["end"]))
            for n, (a, b) in enumerate(parts):
                done = n == len(parts) - 1
                if b > self.now:
                    break  # a slice appears only once its period has finished
                self.add("lakeflow.job_task_run_timeline", job_id=jid, run_id=t["id"],
                         job_run_id=run_id, parent_run_id=run_id, period_start_time=a,
                         period_end_time=b, task_key=t["key"], compute_ids=compute_id,
                         result_state=t["state"] if done else None,
                         termination_code=("SUCCESS" if t["state"] == "SUCCEEDED"
                                           else "RUN_EXECUTION_ERROR") if done else None,
                         setup_duration_seconds=int(t["setup"]) if done else None,
                         cleanup_duration_seconds=20 if done else None,
                         execution_duration_seconds=int(t["minutes"] * 60) if done else None)
            median = float(rng.uniform(8, 12))
            if t["end"] <= self.now and t["state"] == "SUCCEEDED":
                self.add("sim.spark_run_metrics", job_id=jid, job_run_id=run_id,
                         task_run_id=t["id"], task_key=t["key"],
                         input_bytes=int(input_gb * K.GB / len(keys)),
                         files_read=int(files / len(keys)),
                         median_task_seconds=median,
                         max_task_seconds=median * float(skew), spill_bytes=int(spill * K.GB),
                         shuffle_read_bytes=int(input_gb * K.GB * (1.8 if behaviour == "spill"
                                                                   else 0.35)))

        parts = list(hour_slices(run_start, run_end))
        for n, (a, b) in enumerate(parts):
            done = n == len(parts) - 1
            if b > self.now:
                break
            # duration columns are 0 for non-legacy runs, as documented
            self.add("lakeflow.job_run_timeline", job_id=jid, run_id=run_id,
                     period_start_time=a, period_end_time=b, trigger_type="CRON",
                     run_type="JOB_RUN", run_name=spec["name"], compute_ids=compute_id,
                     result_state=final if done else None,
                     termination_code=("SUCCESS" if final == "SUCCEEDED"
                                       else "RUN_EXECUTION_ERROR") if done else None,
                     job_parameters={}, setup_duration_seconds=0, queue_duration_seconds=0,
                     run_duration_seconds=0, cleanup_duration_seconds=0,
                     execution_duration_seconds=0)

        self._job_compute(rng, spec, day, run_id, cluster_id, cluster_created, run_end,
                          task_runs, photon, cpu, mem, swap, interrupted)

    def _job_compute(self, rng, spec, day, run_id, cluster_id, created, run_end,
                     task_runs, photon, cpu, mem, swap, interrupted):
        node, workers, jid = spec["node"], spec["workers"], spec["job_id"]
        rate = (workers + 1) * K.NODE_TYPES[node][3]
        common = dict(job_id=jid, job_name=spec["name"], team=spec["team"],
                      run_as=f"{spec['team'] or 'unknown'}@sim.example")
        if spec["compute"] == "serverless":
            for t in task_runs:
                self.bill(t["exec_start"], min(t["exec_end"], self.now), 14.0,
                          sku="PREMIUM_JOBS_SERVERLESS_COMPUTE_SIM", product="JOBS",
                          serverless=True, photon=True, job_run_id=run_id, **common)
            return
        on_all_purpose = spec["compute"] == "all_purpose"
        if not on_all_purpose and created <= self.now:
            self.cluster(cluster_id, f"job-{jid}-run-{run_id}", node, workers, "JOB",
                         spec["team"], created,
                         run_end if run_end <= self.now else None, spec["dbr"],
                         spot=spec["spot"])

        instances = None
        first, last = task_runs[0]["exec_start"], task_runs[-1]["exec_end"]
        total = max(1, int(round((last - first).total_seconds() / 60)))
        if not on_all_purpose:
            instances = [[f"i-{key_id(cluster_id, k)}", 0, total] for k in range(workers + 1)]
            kinds = ["ON_DEMAND"] + ["SPOT" if spec["spot"] else "ON_DEMAND"] * workers
            ends = [run_end] * (workers + 1)
            launches = [created] * (workers + 1)
            placed = [first] * (workers + 1)
            for n in range(interrupted):
                victim = 1 + n % workers
                lost = int(total * (n + 1) / (interrupted + 1))
                instances[victim][2] = lost
                ends[victim] = first + lost * MINUTE
                replacement = f"i-{key_id(cluster_id, 'replacement', n)}"
                back = min(total, lost + int(rng.integers(3, 8)))
                instances.append([replacement, back, total])
                kinds.append("SPOT")
                ends.append(run_end)
                launches.append(first + lost * MINUTE)
                placed.append(first + back * MINUTE)
            for (instance, _, _), kind, end, launched, at in zip(instances, kinds, ends,
                                                                 launches, placed):
                self.instance_life(cluster_id, instance, node, launched, at, end, kind)

        multiplier = K.PHOTON_DBU_MULTIPLIER if photon else 1.0
        sku = ("PREMIUM_ALL_PURPOSE_COMPUTE" if on_all_purpose else "PREMIUM_JOBS_COMPUTE")
        if photon:
            sku += "_(PHOTON)"
        if on_all_purpose:  # billed to the cluster, with no job id
            common = dict(team=K.ETL_CLUSTER["team"], run_as="sales@sim.example")
        for t in task_runs:
            if t["exec_start"] >= self.now:
                continue
            self.bill(t["exec_start"], min(t["exec_end"], self.now), rate * multiplier, sku=sku,
                      product="ALL_PURPOSE" if on_all_purpose else "JOBS",
                      cluster_id=cluster_id, node_type=node, photon=photon,
                      job_run_id=None if on_all_purpose else run_id, **common)
            # full length here; rows after "now" are removed when loading
            minutes = (t["exec_end"] - t["exec_start"]).total_seconds() / 60
            span = None
            if instances:
                offset = int((t["exec_start"] - first).total_seconds() // 60)
                span = [(i, max(0, lo - offset), hi - offset) for i, lo, hi in instances]
            self.nodes(rng, cluster_id, node, workers, t["exec_start"], minutes, cpu, mem,
                       swap, span, spec["behaviour"] == "burst")
            if spec["gpu_util"] is not None:
                for k in range(workers + 1):
                    for step in range(0, max(1, int(minutes)), 5):
                        at = t["exec_start"] + step * MINUTE
                        use = float(np.clip(rng.normal(spec["gpu_util"], 2), 0, 100))
                        self.add("sim.gpu_utilization", cluster_id=cluster_id,
                                 instance_id=f"i-{key_id(cluster_id, k)}", start_time=at,
                                 end_time=at + 5 * MINUTE, gpu_util_percent=use,
                                 gpu_mem_percent=float(np.clip(use * 0.8 + 1, 0, 100)))
        if on_all_purpose:  # idle tail until auto-termination
            tail_start = task_runs[-1]["end"]
            length = K.ETL_CLUSTER["auto_term"]
            if self.now > tail_start:
                self.bill(tail_start, min(tail_start + length * MINUTE, self.now), rate,
                          sku=sku, product="ALL_PURPOSE", cluster_id=cluster_id,
                          node_type=node, photon=False, **common)
                self.nodes(rng, cluster_id, node, workers, tail_start, length, 2, 15)

    # ---- interactive clusters ------------------------------------------
    def interactive_day(self, c, day):
        if day.weekday() >= 5:
            return
        rng = stream(self.seed, day, c["cluster_id"])
        node, workers, cid = c["node"], c["workers"], c["cluster_id"]
        rate = (workers + 1) * K.NODE_TYPES[node][3]
        cursor = datetime.combine(day, time(9)) + timedelta(minutes=rng.uniform(0, 30))
        for i in range(c["sessions"]):
            active = float(round(rng.uniform(*c["active"])))
            gap = float(round(rng.uniform(40, 150))) if i < c["sessions"] - 1 else None
            idle = c["auto_term"] if gap is None else min(gap, c["auto_term"])
            for start, minutes, cpu, mem in (
                    (cursor, active, rng.uniform(*c["cpu"]), 45),
                    (cursor + active * MINUTE, idle, 2.0, 15)):
                if start >= self.now:
                    continue
                self.bill(start, min(start + minutes * MINUTE, self.now), rate,
                          sku="PREMIUM_ALL_PURPOSE_COMPUTE",
                          product="ALL_PURPOSE", cluster_id=cid, node_type=node,
                          photon=False, team=c["team"], run_as="user@sim.example")
                self.nodes(rng, cid, node, workers, start, minutes, cpu, mem)
            cursor += (active + (gap or idle)) * MINUTE

    # ---- SQL warehouses ------------------------------------------------
    def warehouse_queries(self, w, day):
        """Queries for one warehouse-day: (arrival, execution seconds, profile)."""
        rng = stream(self.seed, day, w["warehouse_id"])
        out = []
        weekend = 0.25 if day.weekday() >= 5 else 1.0
        midnight = datetime.combine(day, time(0))
        count = int(rng.poisson(w["per_day"] * weekend)) if w["per_day"] else 0
        for _ in range(count):
            at = midnight + timedelta(hours=rng.uniform(*w["hours"]))
            out.append((at, rng.uniform(*w["seconds"]), "adhoc"))
        if 20 in w["scenarios"]:  # the same heavy statement every 15 minutes
            at = midnight + timedelta(hours=w["hours"][0])
            while at < midnight + timedelta(hours=w["hours"][1]):
                out.append((at, rng.uniform(150, 230), "repeated"))
                at += timedelta(minutes=15)
        if w["name"] == "shared-serverless":
            for table in K.LAYOUT_TABLES:
                for _ in range(int(rng.integers(8, 14) * weekend) + 1):
                    at = midnight + timedelta(hours=rng.uniform(*w["hours"]))
                    out.append((at, 0.0, table))
        return rng, sorted(out, key=lambda q: q[0])

    def warehouse_day(self, w, day):
        rng, queries = self.warehouse_queries(w, day)
        wid, stop_after = w["warehouse_id"], w["auto_stop"] * MINUTE
        serverless = w["type"] == "SERVERLESS"
        slots = [datetime.min] * (10 * w["max"])  # concurrent queries per warehouse
        periods = []  # [start, last query end]
        for n, (arrival, seconds, profile) in enumerate(queries):
            waiting = 0.0
            if not periods or arrival > periods[-1][1] + stop_after:
                waiting = rng.uniform(2, 8) if serverless else rng.uniform(90, 240)
                periods.append([arrival, arrival])
            ready = arrival + timedelta(seconds=waiting)
            stats = self.scan_stats(rng, profile)
            if profile in K.LAYOUT_TABLES:
                seconds = stats["read_bytes"] / 2.5e9 + stats["read_files"] / 900 + 2
            slot = min(range(len(slots)), key=slots.__getitem__)
            begin = max(ready, slots[slot])
            capacity = (begin - ready).total_seconds()
            compile_ms = rng.uniform(150, 900)
            end = begin + timedelta(seconds=seconds, milliseconds=compile_ms)
            slots[slot] = end
            periods[-1][1] = max(periods[-1][1], end)
            if profile == "repeated":
                text = K.REPEATED_QUERY
            elif profile in K.LAYOUT_TABLES:
                column = K.LAYOUT_TABLES[profile]["filter"]
                text = f"SELECT * FROM {profile} WHERE {column} = {int(rng.integers(1, 99999))}"
            else:
                text = f"SELECT * FROM main.reporting.view_{int(rng.integers(1, 60))} LIMIT 1000"
            user = f"analyst{int(rng.integers(1, 12))}@sim.example"
            failed = rng.random() < 0.01
            row = dict(statement_id=key_id(self.seed, wid, day, n, length=32),
                     session_id=key_id(wid, day, user), compute_type="WAREHOUSE",
                     warehouse_id=wid, execution_status="FAILED" if failed else "FINISHED",
                     error_message="Simulated query error" if failed else None,
                     executed_by=user, executed_by_user_id=key_id(user, length=10),
                     statement_text=text, statement_type="SELECT",
                     client_application="Simulated BI tool" if profile == "repeated"
                     else "Databricks SQL Editor",
                     start_time=arrival, end_time=end, update_time=end,
                     waiting_for_compute_duration_ms=int(waiting * 1000),
                     waiting_at_capacity_duration_ms=int(capacity * 1000),
                     compilation_duration_ms=int(compile_ms),
                     execution_duration_ms=int(seconds * 1000),
                     total_duration_ms=int((end - arrival).total_seconds() * 1000),
                     total_task_duration_ms=int(seconds * 6000),
                     result_fetch_duration_ms=int(rng.uniform(20, 400)),
                     from_result_cache=False, read_io_cache_percent=int(rng.integers(0, 40)),
                     query_tags={}, **stats)
            if end <= self.now:  # checked after all random draws
                self.rows["query.history"].append(row)

        rate = K.WAREHOUSE_DBU_PER_HOUR[w["size"]]
        sku = "PREMIUM_SERVERLESS_SQL_COMPUTE_SIM" if serverless else "PREMIUM_SQL_COMPUTE"
        for start, last in periods:
            stop = last + stop_after
            events = [("STARTING", start, 1), ("RUNNING", start + timedelta(seconds=30), 1)]
            extra = None
            if w["max"] > 1 and last - start > timedelta(hours=2):
                up, down = start + (last - start) * 0.4, start + (last - start) * 0.6
                events += [("SCALED_UP", up, 2), ("SCALED_DOWN", down, 1)]
                extra = (up, down)
            events += [("STOPPING", stop, 1), ("STOPPED", stop + timedelta(seconds=30), 0)]
            for kind, at, count in events:
                if at <= self.now:
                    self.add("compute.warehouse_events", warehouse_id=wid, event_type=kind,
                             cluster_count=count, event_time=at)
            for a, b in [(start, stop)] + ([extra] if extra else []):
                if a < self.now:
                    self.bill(a, min(b, self.now), rate, sku=sku, product="SQL",
                              warehouse_id=wid, team=w["team"], serverless=serverless,
                              photon=True, owned_by=f"{w['team'] or 'unknown'}@sim.example",
                              sql_tier="CLASSIC" if w["type"] == "CLASSIC" else "PRO")

    def scan_stats(self, rng, profile):
        if profile in K.LAYOUT_TABLES:
            t = K.LAYOUT_TABLES[profile]
            read = max(1, int(t["files"] * t["read_share"] * rng.uniform(0.9, 1.02)))
            read = min(read, t["files"])
            per_file = t["size"] / t["files"]
            partitions = int(t["partitions"] * t["read_share"]) if t["partitions"] else 0
            produced = int(rng.integers(5, 5000))
        elif profile == "repeated":
            read, per_file, partitions = 5200, 128e6, 0
            produced = 340
        else:
            read, per_file, partitions = int(rng.integers(5, 200)), 96e6, 0
            produced = int(rng.integers(1, 1000))
        pruned = 0
        if profile in K.LAYOUT_TABLES:
            pruned = K.LAYOUT_TABLES[profile]["files"] - read
        bytes_read = int(read * per_file)
        return dict(
            read_files=read, pruned_files=pruned, read_partitions=partitions,
            read_files_bytes=bytes_read, pruned_files_bytes=int(pruned * per_file),
            read_bytes=bytes_read, read_rows=int(bytes_read / 180), produced_rows=produced,
            spilled_local_bytes=int(rng.uniform(4, 12) * K.GB) if profile == "repeated" else 0,
            shuffle_read_bytes=int(bytes_read * 0.1), written_bytes=0, written_rows=0,
            written_files=0)

    # ---- reference data ------------------------------------------------
    def reference(self):
        start = datetime.combine(self.first_day - timedelta(days=30), time(0))
        for node, (cores, gb, gpus, dbu) in K.NODE_TYPES.items():
            self.add("compute.node_types", node_type=node, core_count=float(cores),
                     memory_mb=gb * 1024, gpu_count=gpus)
            self.add("sim.node_dbu_rates", node_type=node, dbu_per_hour=dbu)
        for sku, price in K.PRICES.items():
            self.add("billing.list_prices", price_start_time=datetime(2026, 1, 1),
                     price_end_time=None, sku_name=sku, currency_code="USD",
                     usage_unit="DBU", price=price)
        for c in K.ALL_PURPOSE + [K.ETL_CLUSTER]:
            self.cluster(c["cluster_id"], c["cluster_id"][5:], c["node"], c["workers"],
                         "UI", c["team"], datetime(2026, 3, 2, 9), None,
                         auto_term=c["auto_term"])
        for j in K.JOBS:
            created = datetime(2026, 2, 2, 12)
            user = f"{j['team'] or 'unknown'}@sim.example"
            self.add("lakeflow.jobs", job_id=j["job_id"], name=j["name"],
                     description="Simulated job", creator_id=key_id(user, length=10),
                     tags=tags(j["team"]), change_time=created, run_as=user,
                     trigger_type="CRON", run_as_user_name=user, creator_user_name=user,
                     paused=False, timeout_seconds=28800, create_time=created)
            for i, task in enumerate(j["tasks"]):
                self.add("lakeflow.job_tasks", job_id=j["job_id"], task_key=task,
                         depends_on_keys=j["tasks"][i - 1:i] if i else [],
                         change_time=created, timeout_seconds=14400)
            if j["deadline"] or j["impact"] != 3:
                self.add("sim.workload_requirements", resource_type="job",
                         resource_id=j["job_id"], deadline_minutes=j["deadline"],
                         business_impact=j["impact"])
        for w in K.WAREHOUSES:
            self.add("compute.warehouses", warehouse_id=w["warehouse_id"],
                     warehouse_name=w["name"], warehouse_type=w["type"],
                     warehouse_channel="CURRENT", warehouse_size=w["size"],
                     min_clusters=w["min"], max_clusters=w["max"],
                     auto_stop_minutes=w["auto_stop"], tags=tags(w["team"]),
                     change_time=start, delete_time=None)
        change = datetime.combine(K.ONSET["code_change"], time(1))
        if change <= self.now:
            self.add("sim.code_changes", job_id="114", commit_id=key_id("commit", length=10),
                     description="Replaced a broadcast join with a Python row-by-row step",
                     deployed_at=change)

    def table_snapshots(self, day):
        age = (day - EPOCH).days
        for name, t in K.LAYOUT_TABLES.items():
            grow = 1 + 0.001 * age
            self.add("sim.table_details", snapshot_date=day, table_name=name,
                     size_bytes=int(t["size"] * grow), num_files=int(t["files"] * grow),
                     num_partitions=int(t["partitions"] * grow),
                     partition_columns=t["partition_by"],
                     clustering_columns=t["cluster_by"],
                     common_filter_columns=[t["filter"]])
        grown = max(0, (day - K.ONSET["small_files"]).days)
        self.add("sim.table_details", snapshot_date=day, table_name=K.SMALL_FILE_TABLE,
                 size_bytes=int(80 * K.GB * (1 + 0.0006 * age)),
                 num_files=int(400 * (1 + grown * 1.8)), num_partitions=0,
                 partition_columns=[], clustering_columns=[],
                 common_filter_columns=["sensor_id"])

    def run(self):
        self.reference()
        day = self.first_day
        while day <= self.now.date():
            for spec in K.JOBS:
                for hour in spec["hours"]:
                    self.job_run(spec, day, hour)
            for c in K.ALL_PURPOSE:
                self.interactive_day(c, day)
            for w in K.WAREHOUSES:
                self.warehouse_day(w, day)
            self.table_snapshots(day)
            day += timedelta(days=1)
        return self
