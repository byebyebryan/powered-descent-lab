"""Evaluate the frozen distance schedule on the held-out descending-away game panel."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from itertools import product
import json
from pathlib import Path

from entry_approach_policy import FEATURES
from entry_crossed_analysis import (
    ACTIONS, METRICS, REFERENCES, block_sensitivity, constant, exact, landed, metrics,
    opportunity, paired_records, paired_summary, read_input, require,
)


SCHEDULE = {"near": "14", "far": "20"}
OFFSETS = {"near": (15, 30), "far": (50, 65)}
SPEEDS = {"low": (4, 6), "high": (8, 10)}
HALVES = ("A", "B")
POLICIES = (*ACTIONS, "scheduled")
PRIMARY = "common_stock"


def validate(rows):
    require(len(rows) == 32 and len({r["id"] for r in rows}) == 32, "expected 32 unique starts")
    groups = defaultdict(list)
    for row in rows:
        ident = row["id"]
        require(row["family"] == "descending" and row["motion"] == "away", f"wrong family or motion on {ident}")
        require(row["distance"] in OFFSETS and row["speed_band"] in SPEEDS, f"unknown cell on {ident}")
        require(set(row["arms"]) == set(ACTIONS + REFERENCES), f"incomplete control arm matrix on {ident}")
        groups[row["block"]].append(row)
        f = row["initial_features"]
        for key in FEATURES:
            exact(f[key])
        lo, hi = OFFSETS[row["distance"]]
        # Offsets come from subtraction of world coordinates specified in millimetres.
        require(lo - 1e-9 <= f["abs_offset_m"] <= hi + 1e-9, f"offset outside admitted band on {ident}")
        slow, fast = SPEEDS[row["speed_band"]]
        require(-fast <= f["targetward_speed_mps"] <= -slow and f["downward_speed_mps"] > 0,
                f"velocity inconsistent with descending-away cell on {ident}")
        for arm, run in row["arms"].items():
            touchdown = (run["physical"], run["mission"], run["end_reason"]) == (
                "landed_on_target", "success", "touchdown_on_target")
            flag = run["verified_target_landing"]
            require(type(flag) is bool and flag == touchdown, f"inconsistent landing tuple on {ident}/{arm}")
            if arm in ACTIONS and "action" in run:
                require(run["action"] == arm, f"action differs from control label on {ident}/{arm}")
            if flag:
                require(run["center_error_basis"] == "touchdown_center_offset_m",
                        f"missing touchdown placement on {ident}/{arm}")
                fuel, time, center = metrics(row, arm)
                require(fuel > 0 and time >= 0 and center >= 0, f"invalid landing metrics on {ident}/{arm}")
    require(len(groups) == 16, "expected 16 distinct matched backgrounds")
    balance = Counter()
    for block, members in groups.items():
        require(len(members) == 2 and {r["distance"] for r in members} == set(OFFSETS),
                f"missing matched near/far pair on {block}")
        labels = {(r["half"], r["side"], r["speed_band"]) for r in members}
        require(len(labels) == 1, f"changed background label on {block}")
        balance[labels.pop()] += 1
        first, second = [r["initial_features"] for r in members]
        require(all(first[k] == second[k] for k in FEATURES if k != "abs_offset_m"),
                f"changed matched initial features on {block}")
    expected = {labels: 2 for labels in product(HALVES, ("east", "west"), SPEEDS)}
    require(balance == expected, "unbalanced half/side/speed background allocation")


def group_summary(rows, policies, *, sensitivity):
    def compare(candidate, reference):
        records = paired_records(rows, policies[candidate], policies[reference])
        summary = paired_summary(records)
        if sensitivity:
            summary.update(block_sensitivity(records))
        return summary

    return {
        "comparisons": {ref: {name: compare(name, ref) for name in POLICIES} for ref in REFERENCES},
        "contrasts": {
            "20_vs_14": compare("20", "14"),
            "scheduled_vs_14": compare("scheduled", "14"),
            "scheduled_vs_20": compare("scheduled", "20"),
            "common_stock_vs_ordinary": compare(PRIMARY, "ordinary"),
        },
    }


def matched_distance_interaction(rows):
    """Compute (20 minus 14 at far) minus (20 minus 14 at near) on each matched pair."""
    blocks = defaultdict(dict)
    for row in rows:
        blocks[row["block"]][row["distance"]] = row
    landing = {}
    complete = {}
    for block, pair in blocks.items():
        near, far = pair["near"], pair["far"]
        landing[block] = ((int(landed(far, "20")) - int(landed(far, "14")))
                          - (int(landed(near, "20")) - int(landed(near, "14"))))
        if all(landed(r, a) for r in (near, far) for a in ACTIONS):
            complete[block] = [
                (fast_far - slow_far) - (fast_near - slow_near)
                for fast_far, slow_far, fast_near, slow_near in zip(
                    metrics(far, "20"), metrics(far, "14"), metrics(near, "20"), metrics(near, "14"), strict=True)
            ]
    return {
        "expression": "(20 minus 14 at far) minus (20 minus 14 at near)",
        "landing_backgrounds": len(landing),
        "mean_verified_landing_contrast": sum(landing.values()) / len(landing),
        "backgrounds_with_four_landings": sorted(complete),
        "mean_metric_contrasts_on_four_landings": {
            m: float(sum(v[i] for v in complete.values()) / len(complete)) if complete else None
            for i, m in enumerate(METRICS)
        },
    }


def analyze(results):
    rows = sorted(results, key=lambda r: r["id"])
    validate(rows)
    policies = {a: constant(rows, a) for a in ACTIONS + REFERENCES}
    policies["scheduled"] = {r["id"]: SCHEDULE[r["distance"]] for r in rows}
    bands = {}
    for distance, choice in SCHEDULE.items():
        members = [r for r in rows if r["distance"] == distance]
        bands[distance] = group_summary(members, policies, sensitivity=True)
        bands[distance]["halves"] = {
            half: group_summary([r for r in members if r["half"] == half], policies, sensitivity=False)
            for half in HALVES
        }
        witnesses = opportunity(members, PRIMARY)["actions"]
        bands[distance]["per_start_primary_coverage_witnesses"] = {
            a: {"scheduled_here": a == choice, "witnesses": witnesses[a]["witnesses"]} for a in ACTIONS
        }

    def passes_both(policy, reference, key):
        return all(band["comparisons"][reference][policy][key] for band in bands.values())

    competent = {name: passes_both(name, PRIMARY, "passes") for name in POLICIES}
    constants = [a for a in ACTIONS if competent[a]]
    passes = competent["scheduled"]
    omissions = [set(band["comparisons"][PRIMARY]["scheduled"]["omissions_passing"]) for band in bands.values()]
    return {
        "schema": "entry-away-confirmation-analysis-v1",
        "design": {
            "schedule": SCHEDULE, "distance_support_m": OFFSETS, "away_speed_support_mps": SPEEDS,
            "primary_reference": PRIMARY, "secondary_reference": "ordinary",
            "criteria": "In each distance band, zero reference-only landings and at least one shared "
                "landing, with candidate minus reference fuel sum <=5% of reference fuel sum, mean "
                "time difference <=1 s and mean absolute touchdown center-error difference <=0.25 m. "
                "Costs use shared verified landings in that band.",
            "selection_value_criterion": "Scheduled policy passes both primary distance gates and "
                "neither global constant passes both. This describes the two declared targets.",
            "fit_or_training": False,
            "primary_evidence_requirement": "The projected choices require successful external readback "
                "of all 128 control captures and all 32 physically flown schedule captures, including "
                "schedule-to-selected-arm identity on every start.",
            "uncertainty": "The 16 backgrounds are the independent units. Each contributes one matched "
                "pair. Half results and leave-one-background-out ranges describe sample sensitivity. "
                "Wilson intervals describe the proportion of reference-landing backgrounds with a loss "
                "under a hypothetical common risk. These summaries do not estimate game-wide reliability.",
        },
        "roster": {"starts": len(rows), "independent_backgrounds": 16,
                   "control_captures": 4 * len(rows), "expected_schedule_identity_checks": len(rows)},
        "selections": policies["scheduled"],
        "bands": bands,
        "overall": group_summary(rows, policies, sensitivity=True),
        "matched_distance_interaction": matched_distance_interaction(rows),
        "verdict": {
            "primary_both_bands_by_policy": competent,
            "schedule_competent_in_both_bands": passes,
            "global_constants_competent_in_both_bands": constants,
            "schedule_adds_value_at_primary_bands": passes and not constants,
            "ordinary_both_bands_by_policy": {
                name: {"zero_loss": passes_both(name, "ordinary", "passes"),
                       "legacy_net_count": passes_both(name, "ordinary", "passes_net_count")}
                for name in POLICIES
            },
            "background_omissions_passing_both_primary_bands": sorted(set.intersection(*omissions)),
        },
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("flights", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    flights, receipt = read_input(args.flights)
    result = analyze(flights["results"])
    result["inputs"] = {"flights": receipt}
    payload = json.dumps(result, indent=2, allow_nan=False) + "\n"
    with args.output.open("x", encoding="utf-8") as target:
        target.write(payload)


if __name__ == "__main__":
    main()
