"""Original-level decision opportunity; failures cannot earn fuel credit."""
import argparse
import statistics
from collections import Counter
from pathlib import Path

from study import CHOICES, eligible, read, write_new
from arrival import compact


def compare(rows, inventory=None):
    states = {}
    for row in rows:
        choices = states.setdefault(row["state_id"], {})
        assert row["choice"] not in choices
        choices[row["choice"]] = row
    if inventory:
        for item in inventory:
            states.setdefault(item["state_id"], {})
    complete = [choices for choices in states.values() if all(
        c in choices and eligible(choices[c]) for c in CHOICES)]
    fixed = min(CHOICES, key=lambda c: (
        -sum(c in choices and eligible(choices[c]) for choices in states.values()),
        statistics.mean(choices[c]["result"]["fuel_used_kg"] for choices in complete) if complete else 0,
        CHOICES.index(c)))
    recoveries, losses, local_status = {}, {}, {}
    for c in CHOICES:
        recoveries[c] = [sid for sid, choices in states.items() if c in choices and eligible(choices[c])
                         and ("direct" not in choices or not eligible(choices["direct"]))]
        losses[c] = [sid for sid, choices in states.items() if "direct" in choices and eligible(choices["direct"])
                     and (c not in choices or not eligible(choices[c]))]
        local_status[c] = dict(Counter(choices[c]["result"]["arrival_status"] if c in choices else "not_constructed"
                                      for choices in states.values()))
    wins, savings, direct_savings = [], [], []
    for sid, choices in states.items():
        if all(c in choices and eligible(choices[c]) for c in CHOICES):
            best = min(CHOICES, key=lambda c: (choices[c]["result"]["fuel_used_kg"], CHOICES.index(c)))
            delta = choices[fixed]["result"]["fuel_used_kg"]-choices[best]["result"]["fuel_used_kg"]
            savings.append(delta)
            direct_savings.append(choices["direct"]["result"]["fuel_used_kg"]-choices[best]["result"]["fuel_used_kg"])
            wins.append({"state_id": sid, "best": best, "saving_vs_fixed_kg": delta})
    denominator = statistics.mean(choices[fixed]["result"]["fuel_used_kg"] for choices in complete) if complete else None
    mean = statistics.mean(savings) if savings else None
    fraction = mean/denominator if denominator else None
    win_count = sum(v > 1 for v in savings)
    all_choices_pass = len(complete) == len(states) and bool(states)
    available = []
    for sid, choices in states.items():
        passing = {c: value for c, value in choices.items() if eligible(value)}
        if fixed in passing:
            best = min(passing, key=lambda c: (passing[c]["result"]["fuel_used_kg"], CHOICES.index(c)))
            available.append({"state_id": sid, "best": best,
                "saving_kg": passing[fixed]["result"]["fuel_used_kg"]-passing[best]["result"]["fuel_used_kg"]})
    return {"originals": len(states), "best_fixed": fixed, "complete_successful_originals": len(complete),
            "all_choices_pass": all_choices_pass, "fuel_conditional": not all_choices_pass,
            "hindsight_saving_vs_fixed_kg": mean, "hindsight_saving_vs_fixed_fraction": fraction,
            "hindsight_saving_vs_direct_kg": statistics.mean(direct_savings) if direct_savings else None,
            "over_1kg_originals": win_count, "over_1kg_fraction": win_count/len(states) if states else 0,
            "successes": {c: sum(c in cs and eligible(cs[c]) for cs in states.values()) for c in CHOICES},
            "native_landings": {c: sum(c in cs and cs[c]["result"]["success"] for cs in states.values()) for c in CHOICES},
            "mean_fuel_on_joint_success_kg": {c: statistics.mean(cs[c]["result"]["fuel_used_kg"] for cs in complete)
                                             if complete else None for c in CHOICES},
            "status": local_status, "recoveries": recoveries, "losses": losses, "best_choices": wins,
            "available_choice_oracle": {"fixed_successful_originals": len(available),
                "mean_saving_kg": statistics.mean(v["saving_kg"] for v in available) if available else None,
                "over_1kg_originals": sum(v["saving_kg"] > 1 for v in available),
                "best_counts": dict(Counter(v["best"] for v in available)),
                "scope": "best fixed choice must succeed; other choices need not all succeed; recoveries separate"},
            "confirmation_release": bool(all_choices_pass and fraction is not None and fraction >= .01
                                         and win_count/len(states) >= .1)}


def analysis(root):
    old = read(root/"comparison/result.json")["rows"]
    for case, capture in read(root/"comparison-inputs/result.json")["reused_directs"].items():
        info = read(Path(capture["capture"])/"decisions.json")
        old.append({"case": case, "state_id": case.removesuffix("-direct"), "choice": "direct",
                    "result": compact(info), "capture": capture["capture"], "reused": True})
    broad = read(root/"broad/result.json")["rows"]
    inventory = read(root/"broad-inputs/result.json")["inventory"]
    core_ids = {r["state_id"] for r in inventory if r["population"].startswith("core")}
    panels = {"exposed_comparison": compare(old),
              "broader_core": compare([r for r in broad if r["state_id"] in core_ids],
                                      [r for r in inventory if r["state_id"] in core_ids]),
              "broader_stress": compare([r for r in broad if r["state_id"] not in core_ids],
                                        [r for r in inventory if r["state_id"] not in core_ids])}
    return {"panels": panels, "confirmation_release": panels["broader_core"]["confirmation_release"],
            "no_rl_updates": True, "scope": "exposed development, finite goal menu and timing bank; no generalization claim"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    write_new(args.output, analysis(args.root))
