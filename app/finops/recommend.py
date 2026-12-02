"""Compare fixes for each finding. "Savings" are monthly Databricks (DBU) cost only.

Where the tables cannot support a dollar figure, none is given: the finding goes to
the review track and says why."""
import numpy as np
import pandas as pd

from . import settings as S

A = S.ASSUME
CASES = (0, 1, 2)  # low, expected, high savings


def option(name, savings=None, effort=0.0, risk=1, reject=None, note="", runtime=None,
           runtime_worst=None):
    """``savings`` is (low, expected, high) monthly, or None when it cannot be estimated."""
    low = expected = high = None
    if savings is not None:
        low, expected, high = float(min(savings)), float(savings[1]), float(max(savings))
    cost = effort * S.ENGINEERING_COST_PER_HOUR
    return dict(name=name, savings_low=low, savings_expected=expected, savings_high=high,
                effort_hours=effort, risk=risk, one_time_cost=cost,
                payback_months=cost / expected if expected and expected > 0 else None,
                net_benefit_12m=None if expected is None else 12 * expected - cost,
                eligible=reject is None, reject_reason=reject, note=note,
                runtime_minutes=runtime, runtime_worst_minutes=runtime_worst)


def nothing(reject=None, runtime=None):
    return option("Do nothing", (0, 0, 0), reject=reject, runtime=runtime)


def deadline_of(ctx, job_id):
    value = ctx.requirements.deadline_minutes.get(job_id)
    return None if value is None or pd.isna(value) else float(value)


def non_run_minutes(ctx, job_id):
    """Queue and setup time on top of execution, from recent runs."""
    recent, _ = ctx.periods(job_id)
    return float((recent.total_s - recent.exec_s).median() / 60) if len(recent) else 0.0


def timed(ctx, job_id, name, minutes, savings, effort, risk, note):
    """An option with an expected execution time (low, expected, high), checked against the
    job's end-to-end deadline."""
    deadline = deadline_of(ctx, job_id)
    extra = non_run_minutes(ctx, job_id)
    expected, worst = minutes[1] + extra, max(minutes) + extra
    reject = None
    if deadline and expected > deadline:
        reject = f"Expected {expected:.0f} min end to end misses the {deadline:.0f} min deadline"
    return option(name, savings, effort, risk, reject, note, expected, worst)


def current_state(ctx, job_id, minutes_s):
    deadline = deadline_of(ctx, job_id)
    total = minutes_s / 60 + non_run_minutes(ctx, job_id)
    reject = (f"Currently {total:.0f} min end to end, over the {deadline:.0f} min deadline"
              if deadline and total > deadline else None)
    return nothing(reject, total)


def recent_run_cost(ctx, job_id):
    costs = ctx.run_costs(job_id)
    recent, _ = ctx.periods(job_id)
    values = costs.reindex(recent.job_run_id).dropna()
    return float(values.median()) if len(values) else 0.0


# ---- compute ----------------------------------------------------------------
def idle(f, ctx):
    m = f["minutes"]
    stretches, i, flags = [], 0, m.idle.to_numpy()
    times = m.start_time.to_numpy()
    step = np.timedelta64(90, "s")
    while i < len(m):
        if not flags[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(m) and flags[j + 1] and times[j + 1] - times[j] <= step:
            j += 1
        resumed = j + 1 < len(m) and times[j + 1] - times[j] <= step
        stretches.append((j - i + 1, resumed))
        i = j + 1
    cluster_cost = ctx.cost_of("cluster_id", f["resource_id"])
    per_minute = cluster_cost / len(m)
    options = [nothing()]
    for t in A["idle_timeouts"]:
        if f["timeout"] and t >= f["timeout"]:
            continue
        saved = sum(max(0, length - t) for length, _ in stretches) * per_minute
        restarts = sum(1 for length, resumed in stretches if resumed and length > t) / (
            S.WINDOW_DAYS / 7)
        reject = None
        if restarts > A["idle_max_restarts_week"]:
            reject = (f"{restarts:.1f} extra restarts a week is over the limit of "
                      f"{A['idle_max_restarts_week']:.0f}")
        options.append(option(f"Auto-terminate after {t} min",
                              [saved * r for r in A["idle_realized"]], 0.5,
                              2 if t <= 15 else 1, reject,
                              f"Replay of 30 days: {restarts:.1f} extra restarts a week"))
    return options, 2


def jobs_compute(f, ctx):
    cluster = ctx.clusters.loc[f["cluster_id"]]
    dbu_hour = (cluster.worker_count + 1) * ctx.node_types.dbu_per_hour[cluster.worker_node_type]
    prices = ctx.src.query("""SELECT sku_name, pricing.effective_list."default" AS price
        FROM billing.list_prices WHERE price_end_time IS NULL""").set_index("sku_name").price
    hours = f["runs"].exec_s.sum() / 3600
    now = float(prices["PREMIUM_ALL_PURPOSE_COMPUTE"])
    jobs = float(prices["PREMIUM_JOBS_COMPUTE"])
    savings = [hours * dbu_hour * (now - jobs * k) for k in A["jobs_runtime_factor"]]
    return [nothing(), option("Move to jobs compute", savings, 2.0, 1,
                              note="Counts run time only; idle-tail savings are left out. "
                                   "Serverless is not compared (not like for like).")], 2


def rightsize(f, ctx):
    job_id = f["resource_id"]
    cluster, nt = ctx.latest_cluster_of(job_id), ctx.node_types
    cost = ctx.cost_of("job_id", job_id)
    run_s = float(ctx.month_runs(job_id).exec_s.median())
    kind, workers = cluster.worker_node_type, int(cluster.worker_count)

    def shape(node, count):
        return ((count + 1) * nt.core_count[node], (count + 1) * nt.memory_mb[node],
                (count + 1) * nt.dbu_per_hour[node])

    old = shape(kind, workers)
    choices = [(f"Remove {int(p * 100)}% of workers", kind, max(1, round(workers * (1 - p))), r)
               for p, r in ((0.25, 1), (0.5, 2))]
    family = nt[nt.index.str.startswith(kind.split(".")[0] + ".")
                & (nt.core_count < nt.core_count[kind])].sort_values("core_count")
    if len(family):
        choices.append((f"Use {family.index[-1]} nodes, same count", family.index[-1], workers, 3))
    options = [current_state(ctx, job_id, run_s)]
    for name, node, count, risk in choices:
        new = shape(node, count)
        cpu, mem = f["p95_cpu"] * old[0] / new[0], f["p95_mem"] * old[1] / new[1]
        stretch = [(old[0] / new[0]) ** a for a in A["rightsize_alpha"]]
        o = timed(ctx, job_id, name, [run_s / 60 * s for s in stretch],
                  [cost * (1 - new[2] / old[2] * s) for s in stretch], 2.0, risk,
                  f"Projected p95 CPU {cpu:.0f}%, memory {mem:.0f}%")
        if max(cpu, mem) > A["max_projected_p95"]:
            o.update(eligible=False, reject_reason=
                     f"Projected p95 CPU {cpu:.0f}% / memory {mem:.0f}% is too high")
        options.append(o)
    return options, 1


def undersized(f, ctx):
    job_id = f["resource_id"]
    cluster, nt = ctx.latest_cluster_of(job_id), ctx.node_types
    cost = ctx.cost_of("job_id", job_id)
    run_s = float(ctx.month_runs(job_id).exec_s.median())
    kind, workers = cluster.worker_node_type, int(cluster.worker_count)
    options = [current_state(ctx, job_id, run_s)]
    bigger = f"r5.{kind.split('.')[1]}"
    plans = []
    if bigger in nt.index:
        plans.append((f"Memory-optimized {bigger} nodes",
                      nt.dbu_per_hour[bigger] / nt.dbu_per_hour[kind],
                      A["memory_runtime_factor"], 2))
    more = int(np.ceil(workers * 1.5))
    plans.append((f"Increase workers from {workers} to {more}", (more + 1) / (workers + 1),
                  A["more_workers_runtime_factor"], 2))
    for name, rate, factors, risk in plans:
        options.append(timed(ctx, job_id, name, [run_s / 60 * k for k in factors],
                             [cost * (1 - rate * k) for k in factors], 3.0, risk,
                             "Assumed runtime effect; retry savings are not included"))
    return options, 1


def gpu(f, ctx):
    job_id = f["resource_id"]
    nt, cluster = ctx.node_types, f["cluster"]
    cost = ctx.cost_of("job_id", job_id)
    kind = cluster.worker_node_type
    same = nt[(nt.gpu_count == 0) & (nt.core_count == nt.core_count[kind])
              & (nt.memory_mb >= nt.memory_mb[kind])]
    options = [nothing()]
    for node, row in same.iterrows():
        change = cost * (1 - row.dbu_per_hour / nt.dbu_per_hour[kind])
        options.append(option(f"CPU nodes ({node})", (change,) * 3, 3.0, 2,
                              note="Same cores and memory, assumed same runtime"))
    return options, 1


def photon(f, ctx):
    cost = ctx.cost_of("job_id", f["resource_id"])
    saved = cost * (1 - 1 / f["dbu_ratio"])
    return [nothing(), option("Disable Photon", (saved * 0.8, saved, saved), 1.0, 1,
                              note="From this job's own runs with and without Photon, "
                                   "adjusted for input size")], 2


# ---- slowdowns --------------------------------------------------------------
def by_runtime(ctx, job_id, name, now_s, new_minutes, rate, effort, risk, note):
    """Savings when cost is proportional to run time times a DBU rate multiplier."""
    per_run = recent_run_cost(ctx, job_id)
    runs = len(ctx.month_runs(job_id))
    savings = [(per_run - per_run * rate * m / (now_s / 60)) * runs for m in new_minutes]
    return timed(ctx, job_id, name, new_minutes, savings, effort, risk, note)


def removed(f, shares):
    now, base = f["now_s"] / 60, f["base_s"] / 60
    return [now - (now - base) * s for s in shares]


def skew(f, ctx):
    j, now = f["resource_id"], f["now_s"]
    cluster = ctx.latest_cluster_of(j)
    workers = int(cluster.worker_count)
    return [
        current_state(ctx, j, now),
        by_runtime(ctx, j, "Fix skew (adaptive query execution tuning or key salting)", now,
                   removed(f, A["skew_removed"]), 1.0, 8.0, 2, "Assumed share of excess removed"),
        by_runtime(ctx, j, "Double the workers", now,
                   [now / 60 / s for s in A["double_speedup"]],
                   (2 * workers + 1) / (workers + 1), 0.5, 1,
                   "Optimistic: more workers do not split one large partition"),
        by_runtime(ctx, j, "Enable Photon", now, [now / 60 / s for s in A["photon_speedup"]],
                   A["photon_dbu_multiplier"], 2.0, 2, "Assumed speed-up and DBU multiplier"),
    ], 1


def spill(f, ctx):
    j, now = f["resource_id"], f["now_s"]
    cluster = ctx.latest_cluster_of(j)
    kind = cluster.worker_node_type
    options = [current_state(ctx, j, now),
               by_runtime(ctx, j, "Fix joins and shuffle partitions", now,
                          removed(f, A["spill_removed"]), 1.0, 8.0, 2,
                          "Assumed share of excess removed")]
    bigger = f"r5.{kind.split('.')[1]}"
    if bigger in ctx.node_types.index:
        options.append(by_runtime(
            ctx, j, f"Memory-optimized {bigger} nodes", now,
            [now / 60 * k for k in A["memory_runtime_factor"]],
            ctx.node_types.dbu_per_hour[bigger] / ctx.node_types.dbu_per_hour[kind], 2.0, 1,
            "Assumed runtime effect"))
    return options, 1


def small_files(f, ctx):
    j, now = f["resource_id"], f["now_s"]
    o = by_runtime(ctx, j, "OPTIMIZE and optimized writes", now,
                   removed(f, A["compaction_removed"]), 1.0, 4.0, 1,
                   "Net of an assumed compaction cost")
    cost = ctx.cost_of("job_id", j)
    values = [o["savings_low"], o["savings_expected"], o["savings_high"]]
    net = [v - cost * share for v, share in zip(values, A["compaction_cost_share"])]
    return [current_state(ctx, j, now),
            option(o["name"], net, 4.0, 1, o["reject_reason"], o["note"],
                   o["runtime_minutes"], o["runtime_worst_minutes"])], 1


def spot(f, ctx):
    j = f["resource_id"]
    hit, normal = f["hit"], f["normal_s"]
    costs = ctx.run_costs(j).reindex(hit.job_run_id).to_numpy()
    excess = float(np.nansum(costs * np.clip(1 - normal / hit.exec_s.to_numpy(), 0, 1)))
    now = float(ctx.month_runs(j).exec_s.median())
    minutes = [(now - (now - normal) * s) / 60 for s in A["spot_removed"]]
    return [current_state(ctx, j, now),
            timed(ctx, j, "Use on-demand or a more reliable instance mix", minutes,
                  [excess * s for s in A["spot_removed"]], 1.0, 1,
                  "Databricks cost of recomputation only; cloud prices are out of scope")], 2


def code_change(f, ctx):
    j, now = f["resource_id"], f["now_s"]
    return [current_state(ctx, j, now),
            by_runtime(ctx, j, f"Roll back or fix commit {f['evidence']['commit']}", now,
                       removed(f, A["rollback_removed"]), 1.0, 4.0, 2,
                       "Based on runtimes before and after the change")], 2


def failures(f, ctx):
    j = f["resource_id"]
    month = ctx.month_runs(j)
    costs = ctx.run_costs(j).reindex(month.job_run_id).to_numpy()
    share = (month.failed_exec_s.fillna(0) / month.exec_s).to_numpy()
    wasted = float(np.nansum(costs * share))
    return [nothing(), option("Fix the error, limit retries, add timeouts",
                              [wasted * s for s in A["failures_removed"]], 4.0, 1,
                              note=f"Failed attempts cost ${wasted:,.0f} in 30 days")], 2


# ---- tables and warehouses --------------------------------------------------
def layout(f, ctx):
    """Warehouse cost attributable to scans of the table, times assumed improvements."""
    attributable = 0.0
    for r in f["usage"].itertuples():
        total = ctx.src.query(f"""SELECT sum(execution_duration_ms) / 1000.0 FROM query.history
            WHERE compute.warehouse_id = '{r.warehouse_id}'
            AND start_time >= {ctx.src.ago(S.WINDOW_DAYS)}""").iloc[0, 0]
        attributable += ctx.cost_of("warehouse_id", r.warehouse_id) * r.exec_s / total
    def savings(avoided, extra=1.0):
        return [attributable * (a * extra * b - c) for a, b, c in
                zip(avoided, A["time_to_bill"], A["optimize_cost_share"])]
    note = (f"${attributable:,.0f}/month of warehouse time goes to these scans; "
            "assumed scan reduction and billing effect, net of optimization cost")
    if f["scenario"] == 16:
        options = [nothing(),
                   option("Liquid clustering on the filter column",
                          savings(A["scan_avoided_clustering"]), 6.0, 2, note=note),
                   option("Z-order on the filter column",
                          savings(A["scan_avoided_clustering"], 0.8), 4.0, 1, note=note),
                   option("Partition by the filter column", effort=12.0, risk=4,
                          reject="High-cardinality filter column: risks over-partitioning")]
    else:
        options = [nothing(),
                   option("Replace partitioning with liquid clustering",
                          savings(A["scan_avoided_repartition"]), 12.0, 3, note=note),
                   option("Compact files, keep partitioning",
                          savings(A["scan_avoided_repartition"], 0.5), 3.0, 1, note=note)]
    return options, 1


def running_seconds(starts, ends, auto_stop_minutes):
    """Warehouse running time implied by query times and an auto-stop setting."""
    total, periods = 0.0, []
    stop = pd.Timedelta(minutes=auto_stop_minutes)
    for a, b in zip(starts, ends):
        if periods and a <= periods[-1][1] + stop:
            periods[-1][1] = max(periods[-1][1], b)
        else:
            periods.append([a, b])
    total = sum((b - a + stop).total_seconds() for a, b in periods)
    return total, len(periods)


def idle_warehouse(f, ctx):
    wid, q = f["resource_id"], f["queries"]
    w = ctx.warehouses.loc[wid]
    cost = ctx.cost_of("warehouse_id", wid)
    base, starts = running_seconds(q.start_time, q.end_time, w.auto_stop_minutes)
    options = [nothing()]
    for stop, risk in ((10, 2), (30, 1)):
        new, new_starts = running_seconds(q.start_time, q.end_time, stop)
        saved = cost * (1 - new / base)
        extra = (new_starts - starts) / (S.WINDOW_DAYS / 7)
        reject = None
        if extra > A["max_extra_starts_week"]:
            reject = f"{extra:.0f} extra cold starts a week is over the limit"
        options.append(option(f"Auto-stop after {stop} min", (saved * 0.8, saved, saved), 0.5,
                              risk, reject, f"Replay of 30 days: {extra:.0f} extra starts a week"))
    ratio = A["downsize_dbu_factor"] * A["downsize_runtime_factor"]
    options.append(option("Downsize by one size", (cost * (1 - ratio) * 0.5,
                                                   cost * (1 - ratio), cost * (1 - ratio)),
                          2.0, 3, note="Assumes half the DBU rate and 1.5x query time; "
                                       "idle time is billed at the smaller rate"))
    return options, 2


def repeated_query(f, ctx):
    wid, q = f["resource_id"], f["queries"]
    w = ctx.warehouses.loc[wid]
    cost = ctx.cost_of("warehouse_id", wid)
    base, _ = running_seconds(q.start_time, q.end_time, w.auto_stop_minutes)
    repeated = q.statement_text == f["statement"]
    options = [nothing()]
    for every, label, risk, effort in ((2, "30 minutes", 2, 1.0), (4, "hour", 3, 1.0)):
        keep = ~repeated | (repeated.cumsum() % every == 1)
        new, _ = running_seconds(q[keep].start_time, q[keep].end_time, w.auto_stop_minutes)
        saved = cost * (1 - new / base)
        options.append(option(f"Refresh every {label} instead of every 15 minutes",
                              (saved * 0.8, saved, saved), effort, risk,
                              note="Replay of 30 days. Data owner must accept older results"))
    return options, 2


BUILDERS = {1: idle, 2: jobs_compute, 3: rightsize, 4: undersized, 5: gpu, 6: photon,
            9: skew, 10: spill, 11: small_files, 13: spot, 14: code_change, 15: failures,
            16: layout, 17: layout, 18: idle_warehouse, 20: repeated_query}

# scenarios where no Databricks saving is claimed
REVIEW_TEXT = {
    7: "Upgrade the runtime after compatibility testing. No saving is claimed: the tables hold "
       "no before-and-after evidence for this job.",
    8: "Input grew with run time, so this is not counted as waste. Review incremental "
       "processing and confirm the growth is expected. No saving is claimed.",
    12: "Time is lost in setup and queueing, not execution. Options to test: instance pools, "
        "serverless or rescheduling. No Databricks saving is claimed because this data does "
        "not bill setup time.",
    19: "Queries queue for capacity. Add clusters (raise the maximum) for concurrency. This "
        "may raise Databricks cost, so it is a performance fix, not a saving.",
}


def choose(options):
    """Best 12-month net benefit among eligible money-saving options; within the near-tie
    band the lowest risk wins."""
    good = [o for o in options if o["eligible"] and (o["savings_expected"] or 0) > 0
            and o["net_benefit_12m"] > 0]
    if not good:
        return None, None
    floor = max(o["net_benefit_12m"] for o in good) * (1 - S.NEAR_TIE_SHARE)
    chosen = min((o for o in good if o["net_benefit_12m"] >= floor),
                 key=lambda o: (o["risk"], -o["net_benefit_12m"]))
    others = sorted((o for o in good if o is not chosen), key=lambda o: -o["net_benefit_12m"])
    return chosen, (others[0] if others else None)


def justify(chosen, runner_up, options):
    text = (f"Best of the options evaluated: {chosen['name']}. Expected saving "
            f"${chosen['savings_expected']:,.0f}/month (range ${chosen['savings_low']:,.0f} to "
            f"${chosen['savings_high']:,.0f}), payback {chosen['payback_months']:.1f} months, "
            f"12-month net benefit ${chosen['net_benefit_12m']:,.0f}. ")
    other = runner_up["net_benefit_12m"] if runner_up else 0.0
    name = runner_up["name"] if runner_up else "making no change"
    if other > chosen["net_benefit_12m"]:
        text += (f"{name} scores slightly higher (${other:,.0f}) but is within the "
                 f"{S.NEAR_TIE_SHARE:.0%} near-tie band and carries more risk.")
    else:
        needed = max(0.0, (other + chosen["one_time_cost"]) / 12)
        text += (f"Next best: {name} (${other:,.0f}). With other estimates unchanged, it stays "
                 f"ahead if it saves more than ${needed:,.0f}/month.")
    if chosen["savings_low"] <= 0:
        text += " Warning: the low case saves nothing."
    rejected = [f"{o['name']}: {o['reject_reason']}" for o in options if not o["eligible"]]
    if rejected:
        text += " Rejected - " + "; ".join(rejected) + "."
    return text


def recommend(f, ctx):
    keep = ("scenario", "scenario_name", "resource_type", "resource_id", "resource_name",
            "department", "workload_type", "evidence", "waste_growth")
    result = {k: f[k] for k in keep}
    impact = ctx.requirements.business_impact.get(f["resource_id"], 3)
    result.update(options=[], chosen=None, confidence=None, business_impact=int(impact))
    n = f["scenario"]
    if n == 21:
        result.update(track="governance", untagged_cost=f["untagged_cost"], justification=(
            "Add the team tag, enforce it with a cluster or budget policy and record an owner. "
            "No direct saving is claimed."))
        return result
    if n in REVIEW_TEXT:
        result.update(track="review", justification=REVIEW_TEXT[n])
        return result
    options, confidence = BUILDERS[n](f, ctx)
    chosen, runner_up = choose(options)
    result.update(options=options, confidence=confidence)
    if chosen is None:
        text = "No evaluated option is both eligible and saves Databricks cost."
        small = max((o["savings_expected"] or 0 for o in options if o["eligible"]), default=0)
        if small > 0:
            text = (f"The best eligible fix saves about ${small:,.0f}/month, which does not repay "
                    "its engineering time within 12 months. Review it for reliability or "
                    "performance instead.")
        if n == 5:
            text = ("The GPUs are almost unused, but with these DBU rates the CPU node of the "
                    "same size uses MORE DBUs, so no Databricks saving is claimed. Any saving "
                    "would be in cloud machine prices, which are out of scope.")
        elif n == 4:
            text = ("The cluster is short of memory. Under these assumptions each fix raises or "
                    "does not lower Databricks cost, so treat it as a reliability and "
                    "performance fix.")
        result.update(track="review", justification=text)
        return result
    result.update(track="savings", chosen=chosen,
                  justification=justify(chosen, runner_up, options))
    return result
