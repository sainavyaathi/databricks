"""Compare fixes for each finding and justify the choice."""
import numpy as np

from . import config as C

A = C.ASSUMPTIONS
CASES = ("low", "expected", "high")


def option(name, savings, effort, risk, runtime=None, cost_per_run=None,
           reject=None, note=None, runtime_worst=None):
    """savings: {case: monthly Databricks savings}."""
    one_time = effort * C.HOURLY_ENGINEERING_COST
    expected = savings["expected"]
    return dict(
        name=name, runtime_minutes=runtime, runtime_worst_minutes=runtime_worst,
        cost_per_run=cost_per_run,
        savings_low=min(savings.values()), savings_expected=expected,
        savings_high=max(savings.values()), effort_hours=effort, risk=risk,
        one_time_cost=one_time,
        payback_months=one_time / expected if expected > 0 else None,
        net_benefit_12m=12 * expected - one_time,
        eligible=reject is None, reject_reason=reject, note=note)


def do_nothing(runtime=None, cost_per_run=None, reject=None):
    return option("Do nothing", dict.fromkeys(CASES, 0.0), 0.0, 1,
                  runtime, cost_per_run, reject)


def idle_options(f, data):
    cfg, s = A["idle"], f["stretches"]
    current = f["evidence"]["auto_termination_minutes"]
    weeks = C.WINDOW_DAYS / 7
    opts = [do_nothing()]
    for t in cfg["timeouts"]:
        if 0 < current <= t:
            continue
        saved = np.clip(s.minutes - t, 0, None).sum() / 60 * f["cost_per_hour"]
        restarts = int((s.followed_by_use & (s.minutes > t)).sum()) / weeks
        reject = None
        if restarts > cfg["max_restarts_per_week"]:
            reject = (f"{restarts:.1f} extra restarts a week exceeds the limit of "
                      f"{cfg['max_restarts_per_week']:.0f}")
        opts.append(option(
            f"Auto-terminate after {t} min",
            {k: saved * cfg["realized_share"][k] for k in CASES},
            cfg["effort_hours"], cfg["risk"][t], reject=reject,
            note=f"Replay of last 30 days: {restarts:.1f} extra restarts a week"))
    return opts, 2


def jobs_compute_options(f, data):
    cfg, runs = A["jobs_compute"], f["runs"]
    hours = runs.minutes.sum() / 60
    old = data.cluster_price(f["cluster_id"])
    new = data.price("SIM_JOBS_COMPUTE")
    savings = {k: hours * f["dbu_per_hour"] * (old - new * cfg["runtime_factor"][k])
               for k in CASES}
    runtime = float(runs.minutes.median())
    deadline = data.requirements.deadline_minutes.get(f["cluster_id"])
    end_to_end = runtime + cfg["added_startup_minutes"]
    per_run = runtime / 60 * f["dbu_per_hour"]
    reject = None
    if deadline == deadline and deadline is not None and end_to_end > deadline:
        reject = f"{end_to_end:.0f} min end-to-end misses the {deadline:.0f} min deadline"
    return [
        do_nothing(runtime, per_run * old),
        option("Move to jobs compute", savings, cfg["effort_hours"], cfg["risk"],
               end_to_end, per_run * new, reject,
               "Counts run time only; any idle-tail saving is left out"),
    ], 2


def rightsize_options(f, data):
    cfg = A["rightsize"]
    cid = f["cluster_id"]
    c = data.clusters.loc[cid]
    nt = data.node_types
    deadline = float(data.requirements.deadline_minutes[cid])
    runtime = float(f["runs"].minutes.median())
    per_run = f["cost_30d"] / len(f["runs"])

    def shape(node, workers):
        count = workers + 1
        return (count * nt.core_count[node], count * nt.memory_mb[node],
                count * nt.dbu_per_hour[node])

    old = shape(c.worker_node_type, c.worker_count)
    candidates = [(f"Remove {int(p * 100)}% of workers", c.worker_node_type,
                   max(1, round(c.worker_count * (1 - p))), risk)
                  for p, risk in ((0.25, 1), (0.5, 2))]
    smaller = nt[nt.core_count < nt.core_count[c.worker_node_type]].sort_values("core_count")
    if len(smaller):
        node = smaller.index[-1]
        candidates.append((f"Use {node} nodes, same count", node, c.worker_count, 3))

    opts = [do_nothing(runtime, per_run)]
    for name, node, workers, risk in candidates:
        cores, memory, dbu = shape(node, workers)
        cpu, mem = f["p95_cpu"] * old[0] / cores, f["p95_mem"] * old[1] / memory
        stretch = {k: (old[0] / cores) ** cfg["alpha"][k] for k in CASES}
        savings = {k: f["cost_30d"] * (1 - dbu / old[2] * stretch[k]) for k in CASES}
        new_runtime = runtime * stretch["expected"]
        reject = None
        if max(cpu, mem) > cfg["max_projected_p95"]:
            reject = f"Projected p95 CPU {cpu:.0f}% / memory {mem:.0f}% is too high"
        elif runtime * stretch["low"] > deadline:
            reject = f"Worst-case runtime misses the {deadline:.0f} min deadline"
        opts.append(option(name, savings, cfg["effort_hours"], risk, new_runtime,
                           per_run * dbu / old[2] * stretch["expected"], reject,
                           f"Projected p95 CPU {cpu:.0f}%, memory {mem:.0f}%"))
    return opts, 1


def skew_options(f, data):
    cid = f["cluster_id"]
    now, base = f["current_minutes"], f["baseline_minutes"]
    cost, n = f["current_cost_per_run"], f["runs_30d"]
    deadline = float(data.requirements.deadline_minutes[cid])
    workers = data.clusters.worker_count[cid]

    def build(name, runtimes, rate, effort, risk, note):
        per_run = {k: cost * rate * runtimes[k] / now for k in CASES}
        savings = {k: (cost - per_run[k]) * n for k in CASES}
        reject = None
        if runtimes["expected"] > deadline:
            reject = (f"Expected runtime {runtimes['expected']:.0f} min misses the "
                      f"{deadline:.0f} min deadline")
        return option(name, savings, effort, risk, runtimes["expected"],
                      per_run["expected"], reject, note, max(runtimes.values()))

    fix, double, photon = A["fix_skew"], A["double_workers"], A["photon"]
    nothing_reject = (f"Current runtime {now:.0f} min misses the {deadline:.0f} min deadline"
                      if now > deadline else None)
    return [
        do_nothing(now, cost, nothing_reject),
        build("Fix skew (adaptive query execution tuning or key salting)",
              {k: now - (now - base) * fix["excess_runtime_removed"][k] for k in CASES},
              1.0, fix["effort_hours"], fix["risk"], "Assumed share of excess runtime removed"),
        build("Double the workers", {k: now / double["speedup"][k] for k in CASES},
              (2 * workers + 1) / (workers + 1), double["effort_hours"], double["risk"],
              "Assumed speed-up; adding workers does not split a large partition"),
        build("Enable Photon", {k: now / photon["speedup"][k] for k in CASES},
              photon["dbu_multiplier"], photon["effort_hours"], photon["risk"],
              "Assumed speed-up and DBU multiplier"),
    ], 1


BUILDERS = {"idle_cluster": idle_options, "job_on_all_purpose": jobs_compute_options,
            "oversized_cluster": rightsize_options}


def choose(options):
    """Highest 12-month net benefit among eligible options that save money."""
    good = [o for o in options if o["eligible"] and o["savings_expected"] > 0
            and o["net_benefit_12m"] > 0]
    if not good:
        return None, None
    floor = max(o["net_benefit_12m"] for o in good) * (1 - C.NEAR_TIE_SHARE)
    near = [o for o in good if o["net_benefit_12m"] >= floor]
    chosen = min(near, key=lambda o: (o["risk"], -o["net_benefit_12m"]))
    others = sorted((o for o in good if o is not chosen), key=lambda o: -o["net_benefit_12m"])
    return chosen, (others[0] if others else None)


def justify(chosen, runner_up):
    other = runner_up["net_benefit_12m"] if runner_up else 0.0
    other_name = runner_up["name"] if runner_up else "Do nothing"
    break_even = max(0.0, (other + chosen["one_time_cost"]) / 12)
    text = (f"Best of the options evaluated: {chosen['name']}. Expected savings "
            f"${chosen['savings_expected']:,.0f}/month (range ${chosen['savings_low']:,.0f} to "
            f"${chosen['savings_high']:,.0f}), payback {chosen['payback_months']:.1f} months, "
            f"12-month net benefit ${chosen['net_benefit_12m']:,.0f}. ")
    if other > chosen["net_benefit_12m"]:
        text += (f"{other_name} has a slightly higher benefit (${other:,.0f}), within the "
                 f"{C.NEAR_TIE_SHARE:.0%} near-tie band; the chosen fix has lower risk.")
        break_even = None
    else:
        text += (f"Next best: {other_name} (${other:,.0f}). With other estimates unchanged, "
                 f"it stays ahead if it saves more than ${break_even:,.0f}/month.")
    if chosen["savings_low"] <= 0:
        text += " Warning: the low case saves nothing."
    return text, break_even


def recommend(f, data):
    """Return the finding enriched with options, choice, track and justification."""
    result = {k: f[k] for k in ("type", "resource_id", "cluster_id", "root_cause",
                                "evidence", "waste_growth")}
    result.update(options=[], chosen=None, confidence=None, break_even=None,
                  business_impact=int(data.requirements.business_impact[f["cluster_id"]]))
    if f["type"] == "untagged_usage":
        result.update(track="governance", untagged_cost=f["untagged_cost"], justification=(
            "Add the required tag, enforce it with a cluster policy and record an owner. "
            "No direct savings are claimed."))
        return result
    if f["type"] == "slowdown" and f["root_cause"] != "data_skew":
        if f["root_cause"] == "data_growth":
            text = ("Input grew with runtime, so this is not counted as waste. Review "
                    "incremental processing and whether the growth is expected.")
        else:
            text = "Cause not identified. Investigate before recommending a fix."
        result.update(track="review", justification=text)
        return result

    build = skew_options if f["type"] == "slowdown" else BUILDERS[f["type"]]
    options, confidence = build(f, data)
    chosen, runner_up = choose(options)
    result.update(options=options, confidence=confidence)
    if chosen is None:
        result.update(track="review", justification="No eligible option has a net benefit.")
        return result
    text, break_even = justify(chosen, runner_up)
    result.update(track="savings", chosen=chosen, justification=text, break_even=break_even)
    return result
