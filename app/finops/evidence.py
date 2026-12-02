"""Plain-language explanation of the evidence behind a finding.

For every evidence item: what it is, how it was measured, the rule that triggers a flag (taken
from the same settings the detector uses), whether this finding meets it, and how other
resources compare."""
import operator

from . import settings as S

D = S.DETECT
W = S.WINDOW_DAYS
R = S.RECENT_DAYS
B = S.BASELINE_BEFORE_DAYS


def pct(v):
    return f"{v:.1f}%"


def frac(v):
    return f"{v * 100:.1f}%"


def times(v):
    return f"{v:.1f}×"


def mins(v):
    return f"{v:,.1f} min"


def count(v):
    return f"{int(v):,}"


def text(v):
    return str(v)


def mb(v):
    return f"{v:,.2f} MB"


def secs(v):
    return f"{v:,.0f} s"


def gb(v):
    return f"{v:,.0f} GB"


def hours(v):
    return f"{v:,.1f} h"


def usd(v):
    return f"${v:,.2f}"


# key: (label, formatter, what it is, how it was measured)
KEYS = {
    "idle_share": ("Idle share of billed time", frac,
                   "The part of the time this cluster was switched on in which nobody was using it.",
                   f"Driver CPU (5-minute middle value) under {D['idle_cpu']:.0f}% counts as idle, "
                   f"over the last {W} days. CPU stands in for user activity."),
    "auto_termination_minutes": ("Auto-termination setting", lambda v: f"{int(v)} min",
                                 "How long the cluster stays on after its last activity before it "
                                 "stops itself.", "Read from the cluster's configuration."),
    "runs_30d": ("Runs in the last 30 days", count,
                 "How many times the job ran in the last 30 days.",
                 "Counted from the job run history."),
    "cluster": ("All-purpose cluster used", text,
                "The interactive cluster the scheduled job runs on.",
                "Found by matching the job's task runs to cluster records."),
    "median_run_minutes": ("Typical run time", mins,
                           "How long a run takes on this cluster, excluding queue and setup.",
                           "Median execution time of the runs in the last 30 days."),
    "p95_cpu_percent": ("CPU use, busiest 5% of the time", pct,
                        "The CPU level reached or exceeded only 5% of the time. It shows how much "
                        "of the cluster's CPU the job needs at its busiest.",
                        f"95th percentile of per-minute CPU across the job's machines, last {W} days."),
    "p95_memory_percent": ("Memory use, busiest 5% of the time", pct,
                           "The memory level reached or exceeded only 5% of the time.",
                           f"95th percentile of per-minute memory across the job's machines, last {W} days."),
    "average_swap_percent": ("Average swap (memory pushed to disk)", pct,
                             "How much memory was moved to disk because the machines ran short. "
                             "Swapping slows a job and signals too little memory.",
                             f"Average per-minute swap across the job's machines, last {W} days."),
    "average_gpu_percent": ("Average GPU use", pct,
                            "How busy the GPUs were while the job's GPU machines were running.",
                            "Average of GPU readings taken every 5 minutes. Databricks system tables "
                            "do not record this, so it comes from the supplementary table."),
    "node_type": ("Machine type", text,
                  "The machine type of the job's workers.", "Read from the cluster's configuration."),
    "dbus_per_tb_with_photon_vs_without": (
        "DBUs per TB: with Photon ÷ without", times,
        "How many times more DBUs the job uses per terabyte of input when Photon is on.",
        "Median DBUs per TB of the job's runs with Photon divided by the median of its runs "
        "without Photon (needs at least 10 runs of each)."),
    "photon_runs": ("Runs with Photon", count, "Runs used in the comparison.", "Counted from billing records."),
    "non_photon_runs": ("Runs without Photon", count, "Runs used in the comparison.", "Counted from billing records."),
    "runtime_version": ("Databricks Runtime version", text,
                        "The Runtime version the job's clusters run.",
                        "Read from the clusters' configuration."),
    "baseline_minutes": ("Typical run time before", mins,
                         f"How long runs usually took when the job was healthy.",
                         f"Median execution time of runs older than {B} days."),
    "recent_minutes": ("Typical run time now", mins,
                       "How long runs take at the moment.",
                       f"Median execution time of runs in the last {R} days."),
    "runtime_ratio": ("Run time now ÷ before", times,
                      "How many times longer a run takes than it used to.",
                      f"Recent run time (last {R} days) divided by the earlier baseline."),
    "input_ratio": ("Input size now ÷ before", times,
                    "How many times more data a run reads than it used to. If this is about 1, "
                    "the job slowed down for a reason other than more data.",
                    f"Median input size of recent runs divided by the baseline."),
    "task_skew_ratio": ("Longest task ÷ typical task", times,
                        "How much longer the slowest task runs than the typical task. A large value "
                        "means a few tasks get most of the data while the others wait.",
                        "Per run, the longest task time divided by the median task time; this is the "
                        "median of recent runs."),
    "median_spill_gb": ("Typical spill per run", gb,
                        "Data written to disk during a run because memory ran out.",
                        "Median of the recent runs."),
    "files_read_ratio": ("Files opened now ÷ before", times,
                         "How many times more files a run opens than it used to.",
                         "Median files read by recent runs divided by the baseline."),
    "recent_setup_minutes": ("Setup time now", mins,
                             "Time the job spends getting its compute ready before work starts.",
                             f"Median of runs in the last {R} days."),
    "baseline_setup_minutes": ("Setup time before", mins,
                               "Setup time when the job was healthy.",
                               f"Median of runs older than {B} days."),
    "interrupted_runs_30d": ("Runs with replaced spot machines", count,
                             "Runs in which spot machines were taken back and replaced.",
                             "Clusters that used more spot machines than their worker count, "
                             "matched to runs in the last 30 days."),
    "minutes_interrupted": ("Typical run time when interrupted", mins,
                            "How long runs take when spot machines were replaced.",
                            "Median execution time of those runs."),
    "minutes_uninterrupted": ("Typical run time without interruption", mins,
                              "How long the same job takes when nothing is replaced.",
                              "Median execution time of runs without replaced machines."),
    "commit": ("Code change (commit)", text, "The recorded change to the job's code.",
               "From the supplementary change record; Databricks system tables do not hold code changes."),
    "change": ("What the change did", text, "The description recorded with the change.",
               "From the supplementary change record."),
    "deployed": ("Deployed on", text, "When the change went live.",
                 "From the supplementary change record."),
    "runs_with_a_failed_attempt": ("Runs with a failed attempt", frac,
                                   "How often a run needed a retry or ended in failure.",
                                   f"Runs in the last {W} days with at least one failed attempt."),
    "runs_that_ended_failed": ("Runs that ended failed", count,
                               "Runs that failed even after retries.", f"Counted over the last {W} days."),
    "queries_30d": ("Queries in the last 30 days", count,
                    "How many queries ran against this table or warehouse.",
                    "Counted from query history."),
    "files": ("Files in the table", count, "How many data files the table holds.",
              "Latest snapshot of the table's details (supplementary table)."),
    "average_file_mb": ("Average file size", mb, "How large a typical file is. Very small files "
                        "make every query open many files.", "Table size divided by file count."),
    "partitions": ("Partitions", count, "How many partitions the table is split into.",
                   "Latest snapshot of the table's details (supplementary table)."),
    "average_share_of_files_read": ("Share of files a query opens", frac,
                                    "The part of the table's files a typical filtered query has to read. "
                                    "A well laid-out table lets a query skip most files.",
                                    "Files read ÷ (files read + files skipped), averaged over filtered "
                                    f"queries in the last {W} days."),
    "busy_share": ("Query time ÷ running time", frac,
                   "How much of the time the warehouse was on that it was actually running queries.",
                   f"Total query execution time divided by running time, last {W} days. Overlapping "
                   "queries add up, so a busy warehouse can exceed 100%."),
    "auto_stop_minutes": ("Auto-stop setting", lambda v: f"{int(v)} min",
                          "How long the warehouse stays on after its last query.",
                          "Read from the warehouse's configuration."),
    "size": ("Warehouse size", text, "The size of the warehouse.", "Read from the warehouse's configuration."),
    "p90_queue_seconds": ("Queue wait, slowest 10% of queries", secs,
                          "How long 1 query in 10 waited for capacity before starting.",
                          f"90th percentile of capacity wait time, last {W} days."),
    "max_clusters": ("Most clusters allowed", count,
                     "How far the warehouse may scale out to absorb busy periods.",
                     "Read from the warehouse's configuration."),
    "times_run_30d": ("Times the top statement ran", count,
                      "How often the single most-repeated SQL statement ran.",
                      f"Statements grouped by identical text over the last {W} days."),
    "execution_hours": ("Total execution time of that statement", hours,
                        "How much compute time the repeated statement used in total.",
                        "Sum of its execution time, last 30 days."),
    "statement": ("The repeated statement", text, "The SQL that keeps running.",
                  "Real query text can be hidden unless you have the right access."),
    "missing_tag": ("Tag that is missing", text, "The tag every resource should carry.",
                    "Billing records without this tag."),
    "untagged_cost_30d": ("Untagged cost", usd,
                          "Databricks cost that no team owns because the tag is missing.",
                          "Cost of the resource's billing records without the tag, last 30 days."),
}

# (scenario, key) -> (comparison, limit, wording of the flag rule). The limits are the ones the
# detector uses, so what is shown here is what actually triggered the flag.
GT, LT, GE = operator.gt, operator.lt, operator.ge
RULES = {
    (1, "idle_share"): (GT, D["idle_share"], f"over {D['idle_share']:.0%} of billed time"),
    (1, "auto_termination_minutes"): (GT, D["idle_timeout_ignore"],
                                      f"over {D['idle_timeout_ignore']} min (shorter is ignored)"),
    (2, "runs_30d"): (GE, 10, "at least 10 runs"),
    (3, "p95_cpu_percent"): (LT, D["oversize_cpu"], f"under {D['oversize_cpu']:.0f}%"),
    (3, "p95_memory_percent"): (LT, D["oversize_mem"], f"under {D['oversize_mem']:.0f}%"),
    (4, "p95_cpu_percent"): (GT, D["under_cpu"], f"over {D['under_cpu']:.0f}%"),
    (4, "p95_memory_percent"): (GT, D["under_mem"], f"over {D['under_mem']:.0f}%"),
    (4, "average_swap_percent"): (GT, D["under_swap"], f"over {D['under_swap']:.0f}%"),
    (5, "average_gpu_percent"): (LT, D["gpu_util"], f"under {D['gpu_util']:.0f}%"),
    (6, "dbus_per_tb_with_photon_vs_without"): (GT, D["photon_dbu_ratio"],
                                                f"over {D['photon_dbu_ratio']}×"),
    (8, "runtime_ratio"): (GT, D["growth_runtime_x"], f"over {D['growth_runtime_x']:.0f}×"),
    (8, "input_ratio"): (GT, D["growth_input_x"], f"over {D['growth_input_x']:.0f}×"),
    (9, "task_skew_ratio"): (GT, D["skew_ratio"], f"over {D['skew_ratio']:.0f}×"),
    (10, "median_spill_gb"): (GT, D["spill_gb"], f"over {D['spill_gb']:.0f} GB"),
    (11, "files_read_ratio"): (GT, D["files_x"], f"over {D['files_x']:.0f}×"),
    (11, "input_ratio"): (LT, D["files_input_x"], f"under {D['files_input_x']:.0f}× (input did not grow)"),
    (13, "interrupted_runs_30d"): (GT, 0, "at least one run"),
    (14, "runtime_ratio"): (GT, D["code_runtime_x"], f"over {D['code_runtime_x']}×"),
    (15, "runs_with_a_failed_attempt"): (GT, D["failure_share"], f"over {D['failure_share']:.0%} of runs"),
    (16, "average_share_of_files_read"): (GT, D["scan_share"], f"over {D['scan_share']:.0%}"),
    (17, "partitions"): (GT, D["partitions"], f"over {D['partitions']:,}"),
    (17, "average_file_mb"): (LT, D["small_file_mb"], f"under {D['small_file_mb']:.0f} MB"),
    (18, "busy_share"): (LT, D["warehouse_busy_share"], f"under {D['warehouse_busy_share']:.0%}"),
    (18, "auto_stop_minutes"): (GE, D["warehouse_auto_stop"], f"{D['warehouse_auto_stop']} min or more"),
    (19, "p90_queue_seconds"): (GT, D["queue_p90_seconds"], f"over {D['queue_p90_seconds']} s"),
    (20, "times_run_30d"): (GT, D["repeat_count"], f"over {D['repeat_count']} runs"),
    (20, "execution_hours"): (GT, D["repeat_hours"], f"over {D['repeat_hours']:.0f} hours"),
    (21, "untagged_cost_30d"): (GT, 0, "any cost without the tag"),
}

# (scenario, key) -> column of the scenario's comparison query that holds the same measure
PEERS = {
    (1, "idle_share"): "value", (2, "runs_30d"): "value", (3, "p95_cpu_percent"): "x",
    (3, "p95_memory_percent"): "y", (4, "p95_cpu_percent"): "x", (4, "p95_memory_percent"): "y",
    (5, "average_gpu_percent"): "value", (6, "dbus_per_tb_with_photon_vs_without"): "value",
    (8, "runtime_ratio"): "x", (8, "input_ratio"): "y", (9, "task_skew_ratio"): "value",
    (10, "median_spill_gb"): "value", (11, "files_read_ratio"): "x", (11, "input_ratio"): "y",
    (13, "interrupted_runs_30d"): "value", (14, "runtime_ratio"): "value",
    (15, "runs_with_a_failed_attempt"): "value", (16, "average_share_of_files_read"): "value",
    (17, "partitions"): "x", (17, "average_file_mb"): "y", (18, "busy_share"): "value",
    (19, "p90_queue_seconds"): "value", (20, "times_run_30d"): "value",
    (21, "untagged_cost_30d"): "value",
}

# Scenario-specific meaning where the same key means something different.
OVERRIDES = {
    (14, "runtime_ratio"): dict(
        label="Run time after the change ÷ before",
        what="How many times longer a run takes since the code change.",
        how="Median execution time of runs after the deployment divided by the median before it."),
    (16, "queries_30d"): dict(what="How many filtered queries read this table.",
                              how="Queries in the last 30 days whose text selects from the table with WHERE."),
    (17, "queries_30d"): dict(what="How many filtered queries read this table.",
                              how="Queries in the last 30 days whose text selects from the table with WHERE."),
    (18, "queries_30d"): dict(what="How many queries ran on this warehouse.",
                              how="Queries in the last 30 days."),
    (19, "queries_30d"): dict(what="How many queries ran on this warehouse.",
                              how="Queries in the last 30 days."),
}


def describe(finding, peers=None):
    """A list of dicts, one per evidence item, ready to display.

    ``peers`` is the scenario's comparison table (one row per resource, with a ``status``
    column of Flagged, On hold or Not flagged), used to say how other resources look."""
    n = finding["scenario"]
    items = []
    for key, value in finding["evidence"].items():
        label, fmt, what, how = KEYS[key]
        spec = OVERRIDES.get((n, key), {})
        label, what, how = spec.get("label", label), spec.get("what", what), spec.get("how", how)
        shown = fmt(value) if value is not None else "n/a"
        rule, verdict = None, None
        if (n, key) in RULES:
            compare, limit, wording = RULES[(n, key)]
            rule = f"Flagged when {wording}."
            verdict = ("✔ Meets this condition." if compare(value, limit)
                       else "Does not meet this condition on its own.")
        comparison = None
        column = PEERS.get((n, key))
        if peers is not None and column in getattr(peers, "columns", []):
            others = peers[peers.status == "Not flagged"][column]
            if len(others):
                comparison = (f"Resources not flagged for this scenario: typical (median) "
                              f"{fmt(others.median())}, range {fmt(others.min())} to "
                              f"{fmt(others.max())}.")
        items.append(dict(key=key, label=label, value=shown, what=what, how=how, rule=rule,
                          verdict=verdict, comparison=comparison, long=len(shown) > 60))
    return items


def row_html(item):
    """One evidence item as a plain line with a small (i) that opens what it is, how it was
    measured, the flag rule and how others compare. The explanation stays hidden until clicked."""
    from html import escape
    title = item["label"] if item.get("long") else f"{item['label']}: {item['value']}"
    body = body_html(item)
    if item.get("long"):
        body += f'<div class="ck-code">{escape(item["value"]).replace(chr(10), "&#10;")}</div>'
    return (f'<details class="ck-i"><summary><span class="ck-i-text">{escape(title)}</span>'
            f'<span class="ck-i-icon" title="What does this mean?">i</span></summary>'
            f'<div class="ck-i-body">{body}</div></details>')


def body_html(item):
    """The explanation of one evidence item as safe HTML paragraphs."""
    from html import escape
    parts = [f"<p><b>What it is:</b> {escape(item['what'])}</p>",
             f"<p><b>How it was measured:</b> {escape(item['how'])}</p>"]
    if item.get("rule"):
        parts.append(f"<p><b>Flag rule:</b> {escape(item['rule'])} {escape(item['verdict'])}</p>")
    if item.get("comparison"):
        parts.append(f"<p><b>Compared with others:</b> {escape(item['comparison'])}</p>")
    return "".join(parts)


def setup_comparison(finding):
    """Scenario 12: setup time now against before, as one extra item."""
    e = finding["evidence"]
    if finding["scenario"] != 12 or not e.get("baseline_setup_minutes"):
        return None
    ratio = e["recent_setup_minutes"] / e["baseline_setup_minutes"]
    return dict(key="setup_ratio", label="Setup time now ÷ before", value=times(ratio),
                what="How many times longer the job now waits for its compute.",
                how="Recent setup time divided by the baseline setup time.",
                rule=f"Flagged when over {D['setup_x']:.0f}×.",
                verdict="✔ Meets this condition." if ratio > D["setup_x"]
                else "Does not meet this condition on its own.",
                comparison=None, long=False)


def deadline_items(item):
    """Evidence for a job that is missing its deadline."""
    return [
        dict(label="Deadline", value=f"{item['deadline_minutes']:.0f} min",
             what="The time the job should finish within, from start to end.",
             how="Set for the job in the workload requirements (supplementary table)."),
        dict(label="Recent runs over the deadline",
             value=f"{item['missed_runs']} of {item['recent_runs']}",
             what="How many of the latest runs took longer than the deadline, including queueing "
                  "and setup.",
             how=f"Counted over the last {D['deadline_recent_runs']} runs; at least "
                 f"{D['deadline_min_misses']} makes the job urgent."),
        dict(label="Typical time of the late runs", value=mins(item["typical_late_minutes"]),
             what="How long the late runs took end to end.",
             how="Median of the runs that missed the deadline."),
    ]


def _x(v):
    return f"{v:.0f} times" if v >= 9.5 else f"{v:.1f} times"


def _m(v):
    return f"{v:,.0f} minutes" if v < 120 else f"{v / 60:.1f} hours"


# scenario -> a short paragraph (2-3 sentences) in everyday words, using this finding's own numbers
SUMMARIES = {
    1: lambda n, e: f"{n} is a shared computer that stays switched on even when nobody is using it: "
                    f"for {e['idle_share']:.0%} of the time it is on, it sits idle. It only turns "
                    f"itself off after {e['auto_termination_minutes']} minutes of silence, and we pay "
                    f"for every one of those minutes. Making it switch off sooner removes most of "
                    f"that waste without changing anyone's work.",
    2: lambda n, e: f"{n} is a routine task that runs about {e['runs_30d']} times a month, "
                    f"each time for around {_m(e['median_run_minutes'])}. It runs on a shared "
                    f"computer that costs more per hour than one made for scheduled tasks. Moving "
                    f"it to the cheaper kind does the same work at a lower price.",
    3: lambda n, e: f"{n} is a computer much bigger than its work needs. Even at its busiest it uses "
                    f"only about {e['p95_cpu_percent']:.0f}% of its processing power and "
                    f"{e['p95_memory_percent']:.0f}% of its memory, so most of what we pay for is never "
                    f"used. A smaller computer would cope just as well and cost less.",
    4: lambda n, e: f"{n} is too small for its work. At its busiest it uses almost all of its power "
                    f"({e['p95_cpu_percent']:.0f}%) and memory ({e['p95_memory_percent']:.0f}%), so it "
                    f"has to park data on the much slower disk. That makes jobs run long, and since "
                    f"we pay for every minute, a bigger computer can finish sooner and even cost less.",
    5: lambda n, e: f"{n} runs on expensive graphics-card machines, but the graphics cards are busy "
                    f"only {e['average_gpu_percent']:.0f}% of the time. That means we are paying a "
                    f"premium for hardware this job barely touches. Ordinary machines should do the "
                    f"same job at a much lower price.",
    6: lambda n, e: f"{n} runs with a speed-up feature called Photon, which is supposed to save money. "
                    f"Here it does the opposite: each terabyte of data costs "
                    f"{e['dbus_per_tb_with_photon_vs_without']:.1f} times as much as without it. "
                    f"Turning it off for this job should lower the bill.",
    7: lambda n, e: f"{n} runs on an old version ({e['runtime_version']}) of the Databricks software. "
                    f"Old versions are usually slower and eventually stop being supported, which is a "
                    f"risk for the business. We do not claim a dollar saving here; it is a cleanup "
                    f"recommendation.",
    8: lambda n, e: f"{n} now takes {_m(e['recent_minutes'])} per run instead of "
                    f"{_m(e['baseline_minutes'])}. The reason is simple: it reads "
                    f"{_x(e['input_ratio'])} more data than before, so it has far more work to do. "
                    f"The job is not broken, so the fix is about giving it the right size of "
                    f"computer for the bigger workload.",
    9: lambda n, e: f"{n} now takes {_m(e['recent_minutes'])} instead of {_m(e['baseline_minutes'])}, "
                    f"although it reads about the same amount of data. The work is shared unevenly: "
                    f"the slowest piece takes {_x(e['task_skew_ratio'])} longer than a normal piece, "
                    f"and everything waits for it. Spreading the data more evenly should bring the "
                    f"run time, and the cost, back down.",
    10: lambda n, e: f"{n} now takes {_m(e['recent_minutes'])} instead of {_m(e['baseline_minutes'])} "
                     f"even though the amount of data is the same. The computer runs out of memory and "
                     f"writes about {e['median_spill_gb']:.0f} GB to the slow disk on every run. "
                     f"Giving it more memory, or reducing what it has to hold, removes that slowdown.",
    11: lambda n, e: f"{n} now takes {_m(e['recent_minutes'])} instead of {_m(e['baseline_minutes'])} "
                     f"with the same amount of data. Its data has been broken into very many tiny "
                     f"files, so each run opens {_x(e['files_read_ratio'])} more files than before. "
                     f"Joining the small files into larger ones makes every run faster.",
    12: lambda n, e: f"{n} spends about {_m(e['recent_setup_minutes'])} just waiting for its computer "
                     f"to be ready, up from {_m(e['baseline_setup_minutes'])}. The work itself takes "
                     f"about the same time as before, so the delay is in getting started and not in the "
                     f"job. Keeping some computers ready, or starting earlier, avoids the wait.",
    13: lambda n, e: f"{n} runs on discounted computers that the cloud can take back at any moment. "
                     f"This happened in {e['interrupted_runs_30d']} runs this month, and those runs "
                     f"took {_m(e['minutes_interrupted'])} instead of {_m(e['minutes_uninterrupted'])}. "
                     f"Using regular computers for the key parts of the job makes it steadier.",
    14: lambda n, e: f"{n} became {_x(e['runtime_ratio'])} slower right after a change on "
                     f"{e['deployed']}: {e['change']}. Nothing else about the job changed, so that "
                     f"change is the most likely cause. Reviewing or undoing it is the best first step.",
    15: lambda n, e: f"{n} often does not work the first time: {e['runs_with_a_failed_attempt']:.0%} "
                     f"of its runs needed a retry or failed, and {e['runs_that_ended_failed']} ended "
                     f"in failure. Every failed attempt is paid for and produces nothing. Finding "
                     f"and fixing the cause avoids paying for work that has to be repeated.",
    16: lambda n, e: f"Every query on {n} has to read about {e['average_share_of_files_read']:.0%} of "
                     f"all its files, even when it only needs a small part. The data is not organised "
                     f"so that queries can skip what they do not need. Reorganising it lets queries "
                     f"read less, which makes them faster and cheaper.",
    17: lambda n, e: f"{n} is cut into {e['partitions']:,} separate sections for only "
                     f"{e['files']:,} files, so each file is tiny (about {e['average_file_mb']:.1f} MB). "
                     f"That many sections makes the table slow and costly to look after. Using far "
                     f"fewer, larger sections fixes this.",
    18: lambda n, e: f"{n} is a large database computer, yet it is busy with queries only "
                     f"{e['busy_share']:.1%} of the time it is on. It also stays on for "
                     f"{e['auto_stop_minutes']} minutes after the last query. A smaller one that "
                     f"stops sooner would cost much less for the same work.",
    19: lambda n, e: f"{n} is too small for its workload. One in ten queries waits about "
                     f"{_m(e['p90_queue_seconds'] / 60)} before it even starts, because the "
                     f"warehouse can open only {e['max_clusters']} computer to handle them. This is a "
                     f"speed problem for the people using it, and the fix is more capacity, not a saving.",
    20: lambda n, e: f"The same question is asked of {n} {e['times_run_30d']:,} times a month, using "
                     f"{e['execution_hours']:.0f} hours of computing in total. Each time the answer is "
                     f"worked out from scratch. Saving the answer once and reusing it avoids repeating "
                     f"all that work.",
    21: lambda n, e: f"{n} has no {e['missing_tag']} label, so nobody is responsible for its "
                     f"${e['untagged_cost_30d']:,.0f} of spending last month. Adding the label does not "
                     f"cut the cost by itself. It does show who owns the spending, so that person can "
                     f"decide whether it is still needed.",
}


def plain_summary(finding):
    """A short paragraph in everyday words, built from this finding's own numbers."""
    make = SUMMARIES.get(finding["scenario"])
    try:
        return make(finding["resource_name"], finding["evidence"]) if make else ""
    except (KeyError, TypeError, ValueError):
        return ""

# What the saving is based on, per scenario: (measured from the records, assumed). The rating
# itself is fixed per kind of finding in recommend.py: 2 = Medium, 1 = Low.
CONFIDENCE_BASIS = {
    1: ("which idle stretches the cluster had in the last 30 days (replayed minute by minute)",
        "that 80% to 100% of the idle time removed becomes saved money"),
    2: ("how many hours the job ran on the shared cluster, and the price difference between the two kinds of compute",
        "that the job runs equally fast on jobs compute (up to 10% worse in the low case)"),
    3: ("how much CPU and memory the cluster really used at its busiest",
        "how much longer the job takes with fewer or smaller machines"),
    4: ("how close to full the cluster's CPU and memory were, and how much memory spilled to disk",
        "how much faster the job runs on a bigger machine (15% to 40% shorter)"),
    5: ("the GPU was busy only a few percent of the time",
        "that the same job runs equally fast on ordinary machines with the same cores and memory"),
    6: ("this job's own cost per terabyte with and without Photon",
        "that 80% to 100% of the extra cost goes away when it is switched off"),
    9: ("how much longer the slowest piece of work takes than a normal piece, and the run times before and after the slowdown",
        "how much of the extra run time the fix removes (70% to 100%)"),
    10: ("the run times before and after, and the data spilled to disk",
         "how much of the extra run time the fix removes (40% to 85%)"),
    11: ("the run times before and after, and how many more files are opened",
         "how much of the extra run time compaction removes (60% to 95%), minus an assumed compaction cost"),
    13: ("which runs lost spot machines and how much longer they took",
         "that 70% to 95% of that extra cost is avoided with more reliable machines"),
    14: ("the run times before and after the recorded code change",
         "that undoing the change removes 80% to 100% of the extra run time"),
    15: ("the cost of every failed attempt in the last 30 days",
         "that the fix removes 50% to 90% of the failures"),
    16: ("how much of the warehouse time goes to scanning this table",
         "how much scanning the fix avoids (20% to 80%) and how much of that shows up as lower billed time"),
    17: ("how much of the warehouse time goes to scanning this table",
         "how much scanning the fix avoids (20% to 60%) and how much of that shows up as lower billed time"),
    18: ("when queries ran in the last 30 days, replayed against the new auto-stop or size",
         "that a smaller size would run queries 1.5 times longer and halve the hourly rate"),
    20: ("when the repeated statement ran in the last 30 days, replayed with fewer refreshes",
         "that the data owner accepts older results"),
}
LEVEL_RULE = (
    "**How the rating works.** It is a fixed rating for each kind of finding, not a statistical "
    "score. **High**: the saving is measured directly from past records with no assumptions. "
    "**Medium**: the saving is replayed from this resource's own history, but still relies on "
    "some assumptions about how much is really saved. **Low**: the saving mainly depends on an "
    "assumed effect of the fix. No finding here reaches High, because every saving is a "
    "forecast of something that has not been done yet.")


def confidence_explanation(finding):
    """Plain paragraphs (as (kind, text) pairs) saying how the confidence level was reached."""
    c = finding.get("chosen")
    level = {1: "Low", 2: "Medium", 3: "High"}.get(finding.get("confidence"))
    if not c or not level:
        return []
    measured, assumed = CONFIDENCE_BASIS.get(finding["scenario"], ("the usage records", "the effect of the fix"))
    out = [("p", f"**Why {level}.** The estimate is built from what was measured: {measured}. "
                 f"It then assumes {assumed}. "
                 + ("The measured part is replayed from this resource's own history, so the "
                    "estimate is fairly grounded." if level == "Medium" else
                    "That assumed part is the main source of uncertainty, so treat the figure "
                    "as a rough guide."))]
    exp, low, high = c["savings_expected"], c["savings_low"], c["savings_high"]
    if exp:
        spread = (high - low) / 2 / exp
        out.append(("p", f"**How wide the estimate is.** Low case ${low:,.0f}, expected ${exp:,.0f}, "
                         f"high case ${high:,.0f} a month: the range is about "
                         f"{'+/-' if spread else ''}{spread:.0%} around the expected figure."))
    out.append(("p", f"**Where it is used.** Confidence is one of the six criteria in the Priority "
                     f"ranking (weight {S.WEIGHTS['confidence']:.0%}, on a scale from Low = 1 to High = 3)."))
    out.append(("p", LEVEL_RULE))
    return out
