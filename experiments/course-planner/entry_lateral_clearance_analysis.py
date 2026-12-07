"""Score the registered matched initial foot-clearance experiment in the flat lander game."""

import json
from argparse import ArgumentParser
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import product
from pathlib import Path

import entry_lateral_analysis as lateral
from entry_approach_policy import FEATURES
from entry_crossed_analysis import exact, landed, metrics, read_input, require
from entry_lateral_student_analysis import teacher_retention

HEIGHTS = {"low": 94, "high": 140}
CANDIDATES = ("student", "lateral14")
REFERENCES = ("common_stock", "14", "ordinary")
ARMS = (*CANDIDATES, *REFERENCES)
WARM = "first_warm_descending_at_or_below_24m_grid"
MARGIN = Fraction(1, 4)
CLEARANCE_TOLERANCE_M = Fraction(1, 1_000_000)

DESIGN = {
    "initial_foot_clearance_m": HEIGHTS,
    "initial_foot_clearance_tolerance_m": float(CLEARANCE_TOLERANCE_M),
    "independent_backgrounds": 16,
    "allocation": "Two backgrounds per half (A/B), pad side (east/west) and targetward speed band (4–6/8–10 m/s) combination.",
    "population": "Fresh flat, descending, 50–65 m offset, moving toward the landing pad.",
    "estimand": "Per background, take the candidate minus reference absolute touchdown error at 94 m and subtract the same gap at 140 m. A positive result means reduced clearance worsens relative placement.",
    "primary_reference": "common_stock",
    "corroborating_reference": "14",
    "descriptive_reference": "ordinary",
    "material_relative_penalty": {
        "mean_low_minus_high_gap_m_at_least": float(MARGIN),
        "strictly_positive_backgrounds_at_least": 9,
        "both_half_means_strictly_positive": True,
        "every_single_background_omission_mean_strictly_positive": True,
        "complete_four_landings_required_per_background": True,
    },
    "teacher_replication": "A shared-pilot effect requires the student and teacher to meet the same interaction criteria against the same reference and the student to retain the teacher at both heights.",
    "teacher_retention_by_height": {
        "lost_landings": 0,
        "center_m": 0.1,
        "fuel_pct": 5,
        "time_s": 1,
    },
    "same_terminal_competence_by_height": {
        "lost_landings": 0,
        "center_m": 0.25,
        "fuel_pct": 5,
        "time_s": 1,
    },
    "costs": "Use shared verified landings within each height. Fuel percentage divides the sum of paired differences by total reference fuel. Time and placement use paired means.",
    "sensitivity": "Block signs and omissions describe this panel. Falling short of the positive-direction criteria does not establish equivalence.",
    "position_conventions": "Crossing tracks the spacecraft body center through the final state. Signed body offset is body x minus pad center. The absolute placement used by the decision is the simulator touchdown-footprint midpoint error.",
    "mechanism": "Compare paired takeover time, arrival position and velocity at the first warm descending 24 m grid observation, and subsequent center crossing. These are observations after the clearance intervention and do not independently identify its mechanism.",
}


def validate_arm(row, arm):
    ident = f"{row['id']}/{arm}"
    run = row["arms"][arm]
    is_touchdown = (run["physical"], run["mission"], run["end_reason"]) == (
        "landed_on_target",
        "success",
        "touchdown_on_target",
    )
    require(
        run["verified_target_landing"] is is_touchdown,
        f"inconsistent landing tuple on {ident}",
    )
    signed = row["post_warm"][arm]["signed_touchdown_offset_m"]
    if is_touchdown:
        fuel, time, error = metrics(row, arm)
        require(
            run["center_error_basis"] == "touchdown_center_offset_m"
            and fuel > 0
            and time >= 0
            and error >= 0,
            f"invalid landed metrics on {ident}",
        )
        exact(signed)
    else:
        require(
            signed is None, f"touchdown position without a verified landing on {ident}"
        )
    require(
        run.get("action") == ("14" if arm in (*CANDIDATES, "14") else None),
        f"wrong pilot action on {ident}",
    )
    for landmark in lateral.LANDMARKS:
        point = row["boundaries"][arm][landmark]
        if point is not None:
            dx, vx = exact(point["target_dx_m"]), exact(point["vx_mps"])
            require(
                exact(point["targetward_speed_mps"]) == vx * ((dx > 0) - (dx < 0)),
                f"inconsistent landmark velocity on {ident}",
            )
    warm = row["boundaries"][arm][WARM]
    crossed = row["post_warm"][arm]["crossed_center"]
    if warm is None or warm["target_dx_m"] == 0:
        require(crossed is None, f"unobservable center crossing on {ident}")
    else:
        require(type(crossed) is bool, f"missing center crossing on {ident}")
        # The signed touchdown offset has the opposite coordinate convention to target_dx.
        if is_touchdown and exact(warm["target_dx_m"]) * exact(signed) > 0:
            require(
                crossed,
                f"touchdown on opposite side without a center crossing on {ident}",
            )


def matched_backgrounds(rows):
    require(
        len(rows) == len({r["id"] for r in rows}) == 32, "expected 32 unique starts"
    )
    require(
        len({r["initial_observation_sha256"] for r in rows}) == 32,
        "repeated initial observation",
    )
    pairs = defaultdict(dict)
    for row in rows:
        ident, block, height = row["id"], row["block"], row["clearance_band"]
        require(
            (row["family"], row["distance"], row["motion"], row["shift"])
            == ("descending", "far", "toward", "lateral_clearance"),
            f"wrong study cell on {ident}",
        )
        require(
            row["half"] == row["split"] and row["vertical_target_mps"] == 14,
            f"wrong half or vertical target on {ident}",
        )
        require(
            height in HEIGHTS and row["clearance_m"] == HEIGHTS[height],
            f"wrong clearance label on {ident}",
        )
        require(height not in pairs[block], f"repeated clearance on {block}")
        require(
            set(row["arms"])
            == set(row["boundaries"])
            == set(row["post_warm"])
            == set(ARMS),
            f"wrong five-arm matrix on {ident}",
        )
        require(
            set(row["interventions"]) == set(CANDIDATES),
            f"wrong interventions on {ident}",
        )
        initial = {key: exact(row["initial_features"][key]) for key in FEATURES}
        require(
            abs(initial["clearance_m"] - HEIGHTS[height]) <= CLEARANCE_TOLERANCE_M,
            f"observed clearance differs from assignment on {ident}",
        )
        speed_lo, speed_hi = lateral.SPEEDS[row["speed_band"]]
        require(
            50 - 1e-9 <= float(initial["abs_offset_m"]) <= 65 + 1e-9
            and speed_lo <= initial["targetward_speed_mps"] <= speed_hi
            and initial["downward_speed_mps"] > 0,
            f"start outside far-descending envelope on {ident}",
        )
        for arm in ARMS:
            validate_arm(row, arm)
        lateral.validate_intervention(row, "lateral14", "14")
        counts = dict(row["interventions"]["student"])
        require(
            "script_powered_requests" not in counts
            and type(counts.get("model_requests")) is int
            and counts["model_requests"] == counts["eligible_requests"],
            f"wrong model request count on {ident}",
        )
        counts["script_powered_requests"] = counts.pop("model_requests")
        lateral.validate_intervention(
            {**row, "interventions": {"student": counts}}, "student", "14"
        )
        pairs[block][height] = row

    balance = Counter()
    for block, pair in pairs.items():
        require(pair.keys() == HEIGHTS.keys(), f"unmatched clearance pair on {block}")
        low, high = pair["low"], pair["high"]
        require(
            all(low[k] == high[k] for k in ("half", "side", "speed_band")),
            f"background labels differ on {block}",
        )
        require(
            all(
                low["initial_features"][k] == high["initial_features"][k]
                for k in FEATURES
                if k != "clearance_m"
            ),
            f"unmatched initial features on {block}",
        )
        balance[low["half"], low["side"], low["speed_band"]] += 1
    require(
        balance
        == {
            cell: 2
            for cell in product(lateral.HALVES, ("east", "west"), lateral.SPEEDS)
        },
        "unbalanced independent backgrounds",
    )
    return dict(sorted(pairs.items()))


def average(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def as_float(value):
    return float(value) if value is not None else None


def interaction(pairs, candidate, reference):
    # All five contrasts below use the very same four-way complete backgrounds.
    per_block = {}
    for block, pair in pairs.items():
        if not all(
            landed(row, arm) for row in pair.values() for arm in (candidate, reference)
        ):
            continue
        low, high = pair["low"], pair["high"]
        cl, rl = (metrics(low, arm)[2] for arm in (candidate, reference))
        ch, rh = (metrics(high, arm)[2] for arm in (candidate, reference))
        per_block[block] = {
            "low_gap_m": cl - rl,
            "high_gap_m": ch - rh,
            "candidate_low_minus_high_m": cl - ch,
            "reference_low_minus_high_m": rl - rh,
            "interaction_m": (cl - rl) - (ch - rh),
        }

    contrasts = {
        b: measurements["interaction_m"] for b, measurements in per_block.items()
    }
    overall = average(contrasts.values())
    by_half = {
        h: average(v for b, v in contrasts.items() if pairs[b]["low"]["half"] == h)
        for h in lateral.HALVES
    }
    omitted = {
        omit: average(v for b, v in contrasts.items() if b != omit) for omit in pairs
    }
    positives = sum(v > 0 for v in contrasts.values())
    criteria = {
        "all_backgrounds_have_four_verified_landings": len(contrasts) == len(pairs),
        "mean_interaction_at_least_0_25m": overall is not None and overall >= MARGIN,
        "positive_on_at_least_nine_backgrounds": positives >= 9,
        "both_half_means_positive": all(
            v is not None and v > 0 for v in by_half.values()
        ),
        "every_omission_mean_positive": all(
            v is not None and v > 0 for v in omitted.values()
        ),
    }
    passed = all(criteria.values())
    if not criteria["all_backgrounds_have_four_verified_landings"]:
        status = "incomplete_four_way_landings"
    elif passed:
        status = "robust_material_relative_penalty"
    else:
        status = "registered_positive_effect_not_established"
    fields = (
        "low_gap_m",
        "high_gap_m",
        "candidate_low_minus_high_m",
        "reference_low_minus_high_m",
        "interaction_m",
    )
    return {
        "candidate": candidate,
        "reference": reference,
        "complete_backgrounds": len(contrasts),
        "incomplete_backgrounds": sorted(pairs.keys() - contrasts.keys()),
        **{k: as_float(average(m[k] for m in per_block.values())) for k in fields},
        "positive_backgrounds": positives,
        "tied_backgrounds": sum(v == 0 for v in contrasts.values()),
        "by_background": {
            b: {k: float(v) for k, v in m.items()} for b, m in per_block.items()
        },
        "half_mean_interaction_m": {h: as_float(v) for h, v in by_half.items()},
        "omit_one_mean_interaction_m": {b: as_float(v) for b, v in omitted.items()},
        "criteria": criteria,
        "passes": passed,
        "status": status,
    }


def mechanism(pairs, arm):
    observations = {}
    for block, pair in pairs.items():
        observations[block] = {}
        for height, row in pair.items():
            boundaries = row["boundaries"][arm]
            native, warm = boundaries["native_takeover"], boundaries[WARM]
            point = row["post_warm"][arm]
            side = 1 if row["side"] == "east" else -1
            observations[block][height] = {
                "time_to_native_takeover_s": exact(native["time_s"])
                if native
                else None,
                # Positive is short of center along the original approach direction.
                "warm_distance_remaining_on_initial_axis_m": side
                * exact(warm["target_dx_m"])
                if warm
                else None,
                "warm_target_dx_m": exact(warm["target_dx_m"]) if warm else None,
                "warm_absolute_offset_m": abs(exact(warm["target_dx_m"]))
                if warm
                else None,
                "warm_targetward_speed_mps": exact(warm["targetward_speed_mps"])
                if warm
                else None,
                "crossed_center": point["crossed_center"],
                "signed_body_offset_at_touchdown_m": exact(
                    point["signed_touchdown_offset_m"]
                )
                if landed(row, arm)
                else None,
                "absolute_touchdown_error_m": metrics(row, arm)[2]
                if landed(row, arm)
                else None,
            }
    crossings = {}
    for height in HEIGHTS:
        cases = [pair[height]["crossed_center"] for pair in observations.values()]
        crossings[height] = {
            "crossed": sum(v is True for v in cases),
            "observable": sum(v is not None for v in cases),
            "missing": cases.count(None),
        }
    crossings["complete_pairs"] = sum(
        all(h["crossed_center"] is not None for h in pair.values())
        for pair in observations.values()
    )
    for direction, low, high in (("low_only", True, False), ("high_only", False, True)):
        crossings[direction] = sum(
            pair["low"]["crossed_center"] is low
            and pair["high"]["crossed_center"] is high
            for pair in observations.values()
        )
    measurements = {}
    for key in next(iter(observations.values()))["low"]:
        if key == "crossed_center":
            continue
        shared = [
            pair
            for pair in observations.values()
            if all(h[key] is not None for h in pair.values())
        ]
        measurements[key] = {
            "reached": {
                h: sum(p[h][key] is not None for p in observations.values())
                for h in HEIGHTS
            },
            "shared": len(shared),
            "low_on_shared": as_float(average(p["low"][key] for p in shared)),
            "high_on_shared": as_float(average(p["high"][key] for p in shared)),
            "paired_low_minus_high": as_float(
                average(p["low"][key] - p["high"][key] for p in shared)
            ),
        }
    return {"measurements": measurements, "crossing": crossings}


def analyze(results):
    rows = sorted(results, key=lambda r: r["id"])
    pairs = matched_backgrounds(rows)
    by_height = {}
    for height in HEIGHTS:
        members = [p[height] for p in pairs.values()]
        by_height[height] = {
            "arm_magnitudes": {arm: lateral.arm_means(members, arm) for arm in ARMS},
            "student_comparisons": {
                "lateral14": teacher_retention(members, "lateral14"),
                **{
                    ref: lateral.compare(members, "student", ref, False)
                    for ref in REFERENCES
                },
            },
        }
    interactions = {
        arm: {ref: interaction(pairs, arm, ref) for ref in REFERENCES}
        for arm in CANDIDATES
    }
    retained = all(
        d["student_comparisons"]["lateral14"]["passes"] for d in by_height.values()
    )
    verdict = {}
    for name, ref in (("primary", "common_stock"), ("corroborating", "14")):
        student, teacher = (interactions[k][ref] for k in CANDIDATES)
        verdict[name] = {
            "reference": ref,
            "student_status": student["status"],
            "teacher_status": teacher["status"],
            "shared_pilot_relative_penalty": retained
            and student["passes"]
            and teacher["passes"],
        }
    verdict["teacher_retained_at_both_heights"] = retained
    verdict["same_terminal_competent_at_height"] = {
        height: stats["student_comparisons"]["common_stock"]["passes"]
        for height, stats in by_height.items()
    }
    return {
        "schema": "entry-lateral-clearance-analysis-v1",
        "design": DESIGN,
        "roster": {
            "starts": len(rows),
            "backgrounds": len(pairs),
            "captures": len(rows) * len(ARMS),
        },
        "by_height": by_height,
        "interactions": interactions,
        "mechanism": {arm: mechanism(pairs, arm) for arm in ARMS},
        "verdict": verdict,
    }


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("flights", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    flights, receipt = read_input(args.flights)
    require(
        flights["cases"] == 32 and flights["captures"] == 160,
        "wrong registered flight counts",
    )
    result = analyze(flights["results"])
    result["inputs"] = {"flights": receipt}
    payload = json.dumps(result, indent=2, allow_nan=False) + "\n"
    with args.output.open("x", encoding="utf-8") as handle:
        handle.write(payload)


if __name__ == "__main__":
    main()
