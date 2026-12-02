"""Build the data, run the engine and print the findings.

  python run_pipeline.py              generate (seed 42) and analyse
  python run_pipeline.py --holdout    also score on other random seeds
"""
import argparse
import tempfile
from pathlib import Path

from engine import config as C
from engine.evaluate import evaluate
from engine.generate import generate
from engine.pipeline import run

HOLDOUT_SEEDS = (7, 101, 2024, 31337, 9090)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=C.DEFAULT_SEED)
    parser.add_argument("--holdout", action="store_true")
    args = parser.parse_args()

    db, truth = generate(args.seed)
    out = run(db)
    s = out["summary"]
    print(f"As of {s['as_of']} (last {C.WINDOW_DAYS} days)")
    print(f"Databricks cost ${s['window_cost']:,.0f} | potential savings "
          f"${s['potential_savings']:,.0f} | tagged {s['tagged_share']:.0%}")

    print("\nURGENT TRACK (handle first; not ranked by TOPSIS)")
    urgent = sorted((r for r in out["results"] if r["track"] == "urgent"),
                    key=lambda r: r["rank"])
    for r in urgent:
        print(f"{r['rank']}. {r['resource_id']} ({r['root_cause']})\n   {r['justification']}")
    if not urgent:
        print("None")

    print("\nSAVINGS TRACK")
    ranked = sorted((r for r in out["results"] if r["track"] == "savings"),
                    key=lambda r: r["rank"])
    for r in ranked:
        c = r["chosen"]
        print(f"{r['rank']}. {r['resource_id']:<11} {r['type']:<19} score {r['score']:.3f} "
              f"(simple rank {r['simple_rank']})  ${c['savings_expected']:,.0f}/mo  "
              f"-> {c['name']}")
        print(f"   {r['justification']}")
    for track in ("governance", "review"):
        print(f"\n{track.upper()} TRACK")
        for r in (x for x in out["results"] if x["track"] == track):
            print(f"- {r['resource_id']} {r['type']} ({r['root_cause']}): {r['evidence']}")
    for d in out["deferred"]:
        print(f"\nDEFERRED {d['cluster_id']}: {d['reason']}")

    print(f"\nDETECTION CHECK (seed {args.seed}): {evaluate(out['results'], truth)}")
    if args.holdout:
        with tempfile.TemporaryDirectory() as tmp:
            for seed in HOLDOUT_SEEDS:
                db, truth = generate(seed, Path(tmp) / f"{seed}.duckdb",
                                     Path(tmp) / f"{seed}.json")
                e = evaluate(run(db)["results"], truth)
                print(f"holdout seed {seed}: precision {e['precision']:.2f} recall "
                      f"{e['recall']:.2f} root cause {e['root_cause_accuracy']:.2f} "
                      f"missed {e['missed']} false alarms {e['false_alarms']}")


if __name__ == "__main__":
    main()
