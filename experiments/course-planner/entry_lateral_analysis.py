"""Score a paired 2×2 horizontal-request and descent-target study in the lander game."""

import json
from argparse import ArgumentParser
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import product
from pathlib import Path

from entry_approach_policy import FEATURES
from entry_crossed_analysis import (
    ACTIONS,
    FAMILIES,
    METRICS,
    REFERENCES,
    block_sensitivity,
    constant,
    exact,
    landed,
    metrics,
    paired_records,
    paired_summary,
    read_input,
    require,
)

ASSISTED = ("lateral14", "lateral20")
LATERAL_PAIRS = tuple(zip(ASSISTED, ACTIONS, strict=True))
VERTICAL_PAIRS = (("20", "14"), ("lateral20", "lateral14"))
PILOTS = ACTIONS + ASSISTED
ARMS = PILOTS + REFERENCES
HALVES = ("A", "B")
OFFSETS = {"apex": {"near": (110, 125), "far": (145, 158)},
           "descending": {"near": (15, 30), "far": (50, 65)}}
SPEEDS = {"low": (4, 6), "high": (8, 10)}
MOTIONS = {"apex": ("toward", "away"), "descending": ("toward",)}
LANDMARKS = ("first_descending_at_or_below_60m", "native_takeover",
             "first_warm_descending_at_or_below_24m_grid")
SIGNS = ("changed_x_sign_requests", "changed_x_from_zero_requests",
         "changed_x_to_zero_requests", "changed_x_same_sign_requests")
COUNTS = ("eligible_requests", "script_powered_requests", "changed_x_requests", *SIGNS)
MIN_PLACEMENT_GAIN = Fraction(1, 4)
MIN_IMPROVING_BACKGROUNDS = 5
PRIMARY = "common_stock"


def mean_or_none(values):
    return float(sum(values) / len(values)) if values else None


def pre_entry_change(row, candidate, control):
    tick = row["interventions"][candidate]["first_differing_command_tick"]
    return tick is not None and all(
        row["arms"][arm]["native_tick"] is None or tick < row["arms"][arm]["native_tick"]
        for arm in (candidate, control)
    )


def validate_intervention(row, candidate, control):
    audit = row["interventions"][candidate]
    context = f"{row['id']}/{candidate}"
    for key in COUNTS:
        require(type(audit[key]) is int and audit[key] >= 0, f"bad {key} on {context}")
    require(audit["eligible_requests"] >= audit["script_powered_requests"] >= audit["changed_x_requests"],
            f"inconsistent activation counts on {context}")
    require(sum(audit[key] for key in SIGNS) == audit["changed_x_requests"],
            f"inconsistent sign partition on {context}")
    req = audit["first_differing_request"]
    require((req is not None) == (audit["changed_x_requests"] > 0), f"missing first x change on {context}")
    require(audit["first_x_change_tick"] == (req["tick"] if req else None), f"first x tick mismatch on {context}")
    if req is not None:
        x, y = map(exact, req["original"])
        ax, ay = map(exact, req["assisted"])
        require(type(req["tick"]) is int and req["tick"] >= 0 and x != ax and y == ay == -int(control),
                f"first request differs outside horizontal component on {context}")
    changed = row["arms"][candidate]["command_sha256"] != row["arms"][control]["command_sha256"]
    tick = audit["first_differing_command_tick"]
    require(audit["command_tape_changed"] is changed and (tick is not None) == changed,
            f"command divergence disagrees with tapes on {context}")
    if changed:
        require(req is not None and type(tick) is int and tick >= req["tick"], f"command precedes request on {context}")


def validate(rows):
    require(len(rows) == len({r["id"] for r in rows}) == 48, "expected 48 unique starts")
    blocks = defaultdict(list)
    for row in rows:
        ident, family = row["id"], row["family"]
        require(family in FAMILIES and row["motion"] in MOTIONS[family], f"bad family or motion on {ident}")
        require(row["distance"] in OFFSETS[family] and row["speed_band"] in SPEEDS, f"bad distance/speed on {ident}")
        require(set(row["arms"]) == set(row["boundaries"]) == set(ARMS), f"incomplete flight or landmarks on {ident}")
        require(set(row["interventions"]) == set(ASSISTED), f"incomplete intervention records on {ident}")
        for key in FEATURES:
            exact(row["initial_features"][key])
        features = row["initial_features"]
        lo, hi = OFFSETS[family][row["distance"]]
        require(lo - 1e-9 <= features["abs_offset_m"] <= hi + 1e-9, f"offset outside band on {ident}")
        lo, hi = SPEEDS[row["speed_band"]]
        toward = features["targetward_speed_mps"]
        require(lo <= abs(toward) <= hi and (toward > 0) == (row["motion"] == "toward"),
                f"speed outside band or wrong direction on {ident}")
        require(family != "descending" or features["downward_speed_mps"] > 0, f"start is not descending on {ident}")
        for arm, run in row["arms"].items():
            touchdown = (run["physical"], run["mission"], run["end_reason"]) == (
                "landed_on_target", "success", "touchdown_on_target")
            require(run["verified_target_landing"] is touchdown, f"invalid landing tuple on {ident}/{arm}")
            if touchdown:
                require(run["center_error_basis"] == "touchdown_center_offset_m", f"missing touchdown error on {ident}/{arm}")
                fuel, time, error = metrics(row, arm)
                require(fuel > 0 and time >= 0 and error >= 0, f"invalid landing costs on {ident}/{arm}")
            for key in LANDMARKS:
                landmark = row["boundaries"][arm][key]
                if landmark is not None:
                    dx, vx, targetward = (exact(landmark[k]) for k in ("target_dx_m", "vx_mps", "targetward_speed_mps"))
                    require(targetward == vx * ((dx > 0) - (dx < 0)), f"landmark speed sign on {ident}/{arm}/{key}")
        for candidate, control in LATERAL_PAIRS:
            validate_intervention(row, candidate, control)
        blocks[row["block"]].append(row)
    balance = Counter()
    for block, members in blocks.items():
        labels = {(r["family"], r["half"], r["side"], r["speed_band"]) for r in members}
        require(len(labels) == 1, f"background labels changed on {block}")
        label, = labels
        balance[label] += 1
        family = label[0]
        cells = list(product(OFFSETS[family], MOTIONS[family]))
        require(Counter((r["distance"], r["motion"]) for r in members) == Counter(cells),
                f"incomplete or repeated siblings on {block}")
        fixed = [k for k in FEATURES if k not in ("abs_offset_m", "targetward_speed_mps")]
        require(len({tuple(r["initial_features"][k] for k in fixed) for r in members}) == 1
                and len({abs(r["initial_features"]["targetward_speed_mps"]) for r in members}) == 1,
                f"unmatched initial features on {block}")
        for distance in OFFSETS[family]:
            require(len({r["initial_features"]["abs_offset_m"] for r in members if r["distance"] == distance}) == 1,
                    f"direction siblings have different offset magnitudes on {block}")
    require(balance == Counter(product(FAMILIES, HALVES, ("east", "west"), SPEEDS)), "unbalanced background allocation")


def records_for(rows, candidate, control):
    return paired_records(rows, constant(rows, candidate), constant(rows, control))


def arm_means(rows, arm):
    successes = [metrics(r, arm) for r in rows if landed(r, arm)]
    return {"starts": len(rows), "verified_landings": len(successes), "mean_on_verified_landings": {
        name: mean_or_none([values[i] for values in successes]) for i, name in enumerate(METRICS)
    }}


def landmark_values(point):
    return {"absolute_offset_m": abs(exact(point["target_dx_m"])),
            "horizontal_speed_magnitude_mps": abs(exact(point["vx_mps"])),
            "signed_targetward_speed_mps": exact(point["targetward_speed_mps"]),
            "vertical_velocity_mps": exact(point["vy_mps"]),
            "time_s": exact(point["time_s"])}


def boundary_contrasts(rows, candidate, control):
    out = {}
    for name in LANDMARKS:
        points = [(r["boundaries"][candidate][name], r["boundaries"][control][name]) for r in rows]
        pairs = [(landmark_values(a), landmark_values(b)) for a, b in points if a is not None and b is not None]
        out[name] = {
            "candidate_reached": sum(a is not None for a, _ in points),
            "reference_reached": sum(b is not None for _, b in points), "shared": len(pairs),
            "measurements": {k: {"candidate_mean": mean_or_none([a[k] for a, _ in pairs]),
                                  "reference_mean": mean_or_none([b[k] for _, b in pairs]),
                                  "paired_delta": mean_or_none([a[k] - b[k] for a, b in pairs])}
                             for k in (pairs[0][0] if pairs else ())},
        }
    return out


def compare(rows, candidate, reference, sensitivity):
    records = records_for(rows, candidate, reference)
    summary = paired_summary(records)
    if sensitivity:
        summary.update(block_sensitivity(records))
    return summary


def group_summary(rows, sensitivity):
    comparisons = {ref: {p: compare(rows, p, ref, sensitivity) for p in PILOTS} for ref in REFERENCES}
    contrasts = {}
    for candidate, control in LATERAL_PAIRS + VERTICAL_PAIRS:
        contrast = compare(rows, candidate, control, sensitivity)
        contrast["landmarks"] = boundary_contrasts(rows, candidate, control)
        contrasts[f"{candidate}_minus_{control}"] = contrast
    interventions = {}
    for arm, control in LATERAL_PAIRS:
        audits = [r["interventions"][arm] for r in rows]
        interventions[arm] = {
            **{k: sum(a[k] for a in audits) for k in COUNTS},
            "starts_with_x_change": sum(a["changed_x_requests"] > 0 for a in audits),
            "starts_with_command_change": sum(a["command_tape_changed"] for a in audits),
            "starts_with_pre_entry_command_change": sum(pre_entry_change(r, arm, control) for r in rows),
        }
    return {"arm_magnitudes": {arm: arm_means(rows, arm) for arm in ARMS}, "comparisons": comparisons,
            "contrasts": contrasts, "interventions": interventions}


def cell_gate(rows, candidate, control, primary):
    records = records_for(rows, candidate, control)
    centers = {ident: v[3] for ident, _, _, _, v in records if v is not None}
    half_means, omission_means = {}, {}
    improving = []
    for row in rows:
        ident = row["id"]
        if ident in centers and centers[ident] < 0 and pre_entry_change(row, candidate, control):
            improving.append(row["block"])
        # One start per independent background within this cell.
        remaining = [v for key, v in centers.items() if key != ident]
        omission_means[row["block"]] = sum(remaining) / len(remaining) if remaining else None
    for half in HALVES:
        values = [centers[r["id"]] for r in rows if r["half"] == half and r["id"] in centers]
        half_means[half] = sum(values) / len(values) if values else None
    criteria = {
        "preserves_original_landings": all(ca or not ref for _, _, ca, ref, _ in records),
        "mean_placement_gain_at_least_0_25m": bool(centers) and sum(centers.values()) <= -MIN_PLACEMENT_GAIN * len(centers),
        "both_halves_improve": all(v is not None and v < 0 for v in half_means.values()),
        "five_backgrounds_improve_with_pre_entry_command_change": len(improving) >= MIN_IMPROVING_BACKGROUNDS,
        "every_single_background_omission_improves": all(v is not None and v < 0 for v in omission_means.values()),
        "primary_stock_competent": primary["passes"],
    }
    return {"passes": all(criteria.values()), "criteria": criteria, "shared_original_landings": len(centers),
            "command_supported_improving_backgrounds": improving,
            "half_mean_center_deltas_m": {h: float(v) if v is not None else None for h, v in half_means.items()},
            "omit_one_background_mean_center_deltas_m": {b: float(v) if v is not None else None for b, v in omission_means.items()}}


def analyze(results):
    rows = sorted(results, key=lambda r: r["id"])
    validate(rows)
    families = {}
    qualified = {}
    qualified_cells = {}
    for family in FAMILIES:
        group = [r for r in rows if r["family"] == family]
        stats = group_summary(group, True)
        cells = {}
        for distance, motion in product(OFFSETS[family], MOTIONS[family]):
            cell = [r for r in group if (r["distance"], r["motion"]) == (distance, motion)]
            s = group_summary(cell, True)
            s["replication_halves"] = {h: group_summary([r for r in cell if r["half"] == h], False) for h in HALVES}
            s["gates"] = {a: cell_gate(cell, a, c, s["comparisons"][PRIMARY][a])
                          for a, c in LATERAL_PAIRS}
            cells[f"{distance}_{motion}"] = s
        qualified_cells[family] = {a: [k for k, s in cells.items() if s["gates"][a]["passes"]] for a in ASSISTED}
        qualified[family] = [a for a in ASSISTED if len(qualified_cells[family][a]) == len(cells)]
        families[family] = {**stats, "cells": cells}
    return {
        "schema": "entry-lateral-analysis-v1",
        "design": {
            "primary_reference": PRIMARY, "secondary_reference": "ordinary",
            "stock_bands": {"lost_reference_landings": 0, "mean_fuel_pct": 5, "mean_time_s": 1,
                            "mean_absolute_center_error_m": 0.25},
            "placement_gain_required_m": float(MIN_PLACEMENT_GAIN),
            "min_individually_improving_backgrounds_with_pre_entry_command_change": MIN_IMPROVING_BACKGROUNDS,
            "advance_rule": "One assisted fixed target must pass every affected cell of its family for independent confirmation. "
                            "Each cell preserves every original landing, gains at least 0.25 m on mean shared touchdown error, "
                            "improves in each half and after every single omission, has at least five command-supported improving "
                            "backgrounds, and meets the same-terminal stock bands.",
            "denominators": "Fuel percent is the paired fuel difference divided by the summed reference fuel on shared verified "
                            "landings. Time and touchdown error use those pairs. Landmark contrasts use all jointly reached "
                            "observations, including flights that eventually failed. Non-arrivals remain counted separately.",
            "interpretation": "Fresh inference-only development sample. The 16 backgrounds are the independent units. "
                              "The six cells and two correlated target comparisons are exposed together. "
                              "Leave-one-background-out ranges and two replication halves describe sample sensitivity. "
                              "Policy fitting and fleet-level reliability are outside the design.",
            "proof_basis": "The flight runner checks capture integrity, replay, mission and physical outcomes. "
                           "Independent capture and intervention readback is a prerequisite for interpreting these summaries.",
        },
        "roster": {"starts": len(rows), "backgrounds": len({r["block"] for r in rows}), "captures": len(rows) * len(ARMS)},
        "overall": group_summary(rows, True), "families": families,
        "verdict": {"passing_cells": qualified_cells, "fixed_arms_for_independent_family_confirmation": qualified,
                    "advance_any_family": any(qualified.values())},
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
    with args.output.open("x", encoding="utf-8") as handle:
        handle.write(payload)


if __name__ == "__main__":
    main()
