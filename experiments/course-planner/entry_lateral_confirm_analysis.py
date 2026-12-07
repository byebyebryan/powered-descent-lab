"""Score the frozen lateral-request choices on the held-out flat game starts."""

import json
from argparse import ArgumentParser
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

import entry_lateral_analysis as screen
from entry_approach_policy import FEATURES
from entry_crossed_analysis import exact, landed, metrics, read_input, require

TARGETS = {"apex": 20, "descending": 14}


def validate(rows):
    require(len(rows) == len({r["id"] for r in rows}) == 48, "expected 48 unique starts")
    require(len({r["initial_observation_sha256"] for r in rows}) == 48,
            "repeated initial observation")
    blocks = defaultdict(list)
    for row in rows:
        ident, family = row["id"], row["family"]
        require(family in TARGETS and row["motion"] in screen.MOTIONS[family], f"wrong family/motion on {ident}")
        require(row["shift"] == "lateral_confirmation" and row["split"] == row["half"],
                f"wrong confirmation shift or half on {ident}")
        require(type(row["vertical_target_mps"]) is int and row["vertical_target_mps"] == TARGETS[family],
                f"wrong frozen target on {ident}")
        control = str(TARGETS[family])
        assisted = f"lateral{control}"
        expected = {control, assisted, *screen.REFERENCES}
        require(set(row["arms"]) == set(row["boundaries"]) == expected, f"wrong four-arm matrix on {ident}")
        require(set(row["interventions"]) == {assisted}, f"wrong intervention on {ident}")
        require(all(row["arms"][arm]["action"] == control for arm in (control, assisted)),
                f"pilot action disagrees with frozen target on {ident}")
        require(all("action" not in row["arms"][arm] for arm in screen.REFERENCES), f"stock action on {ident}")

        require(row["distance"] in screen.OFFSETS[family] and row["speed_band"] in screen.SPEEDS,
                f"wrong distance/speed cell on {ident}")
        features = {key: exact(row["initial_features"][key]) for key in FEATURES}
        low, high = screen.OFFSETS[family][row["distance"]]
        require(low - 1e-9 <= float(features["abs_offset_m"]) <= high + 1e-9, f"offset outside cell on {ident}")
        low, high = screen.SPEEDS[row["speed_band"]]
        toward = features["targetward_speed_mps"]
        require(low <= abs(toward) <= high and (toward > 0) == (row["motion"] == "toward"),
                f"speed outside cell on {ident}")
        down = features["downward_speed_mps"]
        require((-2 < down < 0) if family == "apex" else (8 <= down <= 18),
                f"wrong initial vertical velocity on {ident}")
        for arm, run in row["arms"].items():
            touchdown = (run["physical"], run["mission"], run["end_reason"]) == (
                "landed_on_target", "success", "touchdown_on_target")
            require(run["verified_target_landing"] is touchdown, f"invalid landing tuple on {ident}/{arm}")
            if touchdown:
                require(run["center_error_basis"] == "touchdown_center_offset_m", f"missing touchdown error on {ident}/{arm}")
                fuel, time, error = metrics(row, arm)
                require(fuel > 0 and time >= 0 and error >= 0, f"invalid landed measurements on {ident}/{arm}")
            for landmark in screen.LANDMARKS:
                point = row["boundaries"][arm][landmark]
                if point is not None:
                    dx, vx, targetward = (exact(point[k]) for k in ("target_dx_m", "vx_mps", "targetward_speed_mps"))
                    require(targetward == vx * ((dx > 0) - (dx < 0)), f"wrong landmark direction on {ident}/{arm}")
        screen.validate_intervention(row, assisted, control)
        blocks[row["block"]].append(row)

    balance = Counter()
    for block, members in blocks.items():
        labels = {(r["family"], r["half"], r["side"], r["speed_band"]) for r in members}
        require(len(labels) == 1, f"background labels changed on {block}")
        label, = labels
        balance[label] += 1
        family = label[0]
        require(Counter((r["distance"], r["motion"]) for r in members)
                == Counter(product(screen.OFFSETS[family], screen.MOTIONS[family])), f"missing or repeated sibling on {block}")
        fixed = [k for k in FEATURES if k not in ("abs_offset_m", "targetward_speed_mps")]
        require(len({tuple(r["initial_features"][k] for k in fixed) for r in members}) == 1
                and len({abs(r["initial_features"]["targetward_speed_mps"]) for r in members}) == 1,
                f"unmatched initial features on {block}")
        for distance in screen.OFFSETS[family]:
            require(len({r["initial_features"]["abs_offset_m"] for r in members if r["distance"] == distance}) == 1,
                    f"unmatched direction sibling offsets on {block}")
    require(balance == Counter(product(TARGETS, screen.HALVES, ("east", "west"), screen.SPEEDS)),
            "unbalanced independent backgrounds")


def stock_rescue_diagnostic(rows, assisted, control):
    """Expose original-discordant outcomes and their effect on the primary stock comparison."""
    discordant, shared_original, excluding_rescues = [], [], []
    total_error = rescued_error = 0
    for row in rows:
        ca, orig = landed(row, assisted), landed(row, control)
        if ca:
            error = metrics(row, assisted)[2]
            total_error += error
            if not orig:
                rescued_error += error
        if ca and orig:
            shared_original.append(row)
        if orig or not ca:
            excluding_rescues.append(row)
        if ca != orig:
            discordant.append({
                "id": row["id"], "block": row["block"], "half": row["half"],
                "outcome": "rescued" if ca else "lost",
                "touchdown_center_error_m": {
                    arm: float(metrics(row, arm)[2]) if landed(row, arm) else None
                    for arm in (assisted, control, *screen.REFERENCES)
                },
            })
    return {
        "discordant_with_original": discordant,
        "rescued_fraction_of_assisted_total_touchdown_error": float(rescued_error / total_error) if total_error else None,
        "same_terminal_stock_on_shared_original_landings": screen.compare(shared_original, assisted, screen.PRIMARY, False),
        "same_terminal_stock_excluding_original_rescues": screen.compare(excluding_rescues, assisted, screen.PRIMARY, False),
    }


def group_summary(rows, assisted, control, sensitivity):
    pilots = (control, assisted)
    comparisons = {
        ref: {p: screen.compare(rows, p, ref, sensitivity) for p in pilots}
        for ref in screen.REFERENCES
    }
    contrast = screen.compare(rows, assisted, control, sensitivity)
    contrast["landmarks"] = screen.boundary_contrasts(rows, assisted, control)
    audits = [r["interventions"][assisted] for r in rows]
    return {
        "arm_magnitudes": {a: screen.arm_means(rows, a) for a in (*pilots, *screen.REFERENCES)},
        "comparisons": comparisons, "contrasts": {f"{assisted}_minus_{control}": contrast},
        "interventions": {assisted: {
            **{k: sum(a[k] for a in audits) for k in screen.COUNTS},
            "starts_with_x_change": sum(a["changed_x_requests"] > 0 for a in audits),
            "starts_with_command_change": sum(a["command_tape_changed"] for a in audits),
            "starts_with_pre_entry_command_change": sum(screen.pre_entry_change(r, assisted, control) for r in rows),
        }},
        "stock_rescue_diagnostic": stock_rescue_diagnostic(rows, assisted, control),
    }


def analyze(results):
    rows = sorted(results, key=lambda r: r["id"])
    validate(rows)
    families, passing_cells, confirmed = {}, {}, {}
    for family, target in TARGETS.items():
        control, assisted = str(target), f"lateral{target}"
        members = [r for r in rows if r["family"] == family]
        cells = {}
        passing_cells[family] = []
        for distance, motion in product(screen.OFFSETS[family], screen.MOTIONS[family]):
            group = [r for r in members if (r["distance"], r["motion"]) == (distance, motion)]
            stats = group_summary(group, assisted, control, True)
            gate = screen.cell_gate(group, assisted, control, stats["comparisons"][screen.PRIMARY][assisted])
            stats["gates"] = {assisted: gate}
            stats["replication_halves"] = {
                half: group_summary([r for r in group if r["half"] == half], assisted, control, False)
                for half in screen.HALVES
            }
            name = f"{distance}_{motion}"
            cells[name] = stats
            if gate["passes"]:
                passing_cells[family].append(name)
        confirmed[family] = len(passing_cells[family]) == len(cells)
        families[family] = {**group_summary(members, assisted, control, True), "cells": cells}
    return {
        "schema": "entry-lateral-confirmation-analysis-v1",
        "design": {
            "vertical_target_mps_by_family": TARGETS, "primary_reference": screen.PRIMARY,
            "secondary_reference": "ordinary",
            "stock_bands": {"lost_reference_landings": 0, "fuel_pct": 5, "time_s": 1, "center_m": 0.25},
            "cell_rule": "Preserve every original landing. Improve mean absolute touchdown error by at least "
                         "0.25 m on shared landings, with improvement in each half and after every single "
                         "background omission. At least five backgrounds must improve with a command change "
                         "before either native takeover. Preserve every same-terminal stock landing and meet "
                         "all three stock bands on shared stock landings.",
            "family_rule": "Every registered cell of a family must pass independently at its frozen target.",
            "diagnostics": "Ordinary stock, half-specific stock bands, stock omissions and rescue-excluded "
                           "stock comparisons describe sensitivity. Only the full-cell primary stock comparison "
                           "enters the decision. Fuel percent divides the paired fuel difference sum by the "
                           "reference fuel sum. Time and touchdown error use means on shared landings.",
            "scope": "Eight fresh independent backgrounds per family each supply matched siblings. The "
                     "family verdict covers the registered flat starts, vehicle, controller and target.",
            "proof_basis": "Interpret only with independent input, capture integrity, complete episode replay, "
                           "mission, physical outcome and intervention readback on all 192 flights.",
        },
        "roster": {"starts": len(rows), "backgrounds": len({r["block"] for r in rows}), "captures": 4 * len(rows)},
        "families": families,
        "verdict": {"passing_cells": passing_cells, "confirmed_by_family": confirmed,
                    "all_families_confirmed": all(confirmed.values())},
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("flights", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    flights, receipt = read_input(args.flights)
    require(flights["cases"] == 48 and flights["captures"] == 192, "wrong confirmation flight counts")
    result = analyze(flights["results"])
    result["inputs"] = {"flights": receipt}
    payload = json.dumps(result, indent=2, allow_nan=False) + "\n"
    with args.output.open("x", encoding="utf-8") as target:
        target.write(payload)


if __name__ == "__main__":
    main()
