"""Print the engine's results:  python run_engine.py"""
from finops.pipeline import run


def main():
    out = run()
    print(f"Data as of {out['as_of']} UTC")
    for r in out["results"]:
        c = r["chosen"]
        money = f"${c['savings_expected']:,.0f}/mo" if c and c["savings_expected"] is not None else "-"
        print(f"{r['finding_id']} s{r['scenario']:>2} {r['resource_id'][:38]:<38} {r['track']:<10} "
              f"{money:>10}  {c['name'] if c else ''}")
    print("\nURGENT")
    for u in out["urgent"]:
        print(u["rank"], u["job_id"], u["action"])
    print("\nSAVINGS RANKING")
    for r in sorted((r for r in out["results"] if r["track"] == "savings"), key=lambda r: r["rank"]):
        print(r["rank"], r["finding_id"], r["resource_name"], f"{r['score']:.3f}", r["chosen"]["name"])
    flags = out["flags"]
    print(f"\nDeduplicated flags: {len(flags)}, monthly savings "
          f"${flags.estimated_monthly_savings.sum():,.0f}")


if __name__ == "__main__":
    main()
