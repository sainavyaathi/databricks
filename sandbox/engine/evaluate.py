"""Score detections against ground truth. Only this module reads the answers."""
import json


def evaluate(results, truth_path):
    truth = json.loads(truth_path.read_text())["findings"]
    expected = {(t["type"], t["resource_id"]) for t in truth if t["is_waste"]}
    # a slowdown diagnosed as data growth is not reported as waste
    # (deadline breaches are not injected waste, so they are not scored either)
    got = {(r["type"], r["resource_id"]) for r in results
           if r["type"] != "deadline_breach"
           and not (r["type"] == "slowdown" and r["root_cause"] == "data_growth")}
    hit = expected & got
    diagnosed = {r["resource_id"]: r["root_cause"] for r in results if r["type"] == "slowdown"}
    causes = [t for t in truth if t["type"] == "slowdown"]
    correct = sum(diagnosed.get(t["resource_id"]) == t["root_cause"] for t in causes)
    return dict(
        expected=len(expected), detected=len(got), true_positives=len(hit),
        precision=len(hit) / len(got) if got else 0.0,
        recall=len(hit) / len(expected) if expected else 0.0,
        root_cause_accuracy=correct / len(causes) if causes else 0.0,
        missed=sorted(map(list, expected - got)), false_alarms=sorted(map(list, got - expected)))
