"""Score normalized outcomes after capture verification for the reserved transfer panel."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from paired_landing_metrics import score_pairs

PANEL = Path(__file__).resolve().parents[2] / "docs/transfer_generalization_panel.json"
PANEL_SHA256 = "43c7a0b43fe688302d93e4da6361476f91920b151bbdb7b2702d100fd97ed660"
SEEDS = (419, 773, 947)
SIGNS = ("flat", "uphill", "downhill")


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"duplicate JSON key: {key}")
        fields[key] = value
    return fields


def score_panel(arms):
    """Return metric verdicts conditional on externally verified input rows."""
    raw = PANEL.read_bytes()
    if sha256(raw).hexdigest() != PANEL_SHA256:
        raise ValueError("reserved evaluation panel checksum differs")
    rows = json.loads(raw)["rows"]
    route_ids = {row["id"] for row in rows}
    checkpoints = [f"{stage}-{seed}" for stage in ("A", "B", "C") for seed in SEEDS]
    if not isinstance(arms, dict) or set(arms) != {
        "ordinary",
        "constant",
        *checkpoints,
    }:
        raise ValueError("panel requires both controls and all nine named checkpoints")
    for arm, outcomes in arms.items():
        if not isinstance(outcomes, dict) or set(outcomes) != route_ids:
            raise ValueError(f"{arm} must contain exactly the 72 reserved route IDs")

    groups = {s: [r["id"] for r in rows if r["elevation_group"] == s] for s in SIGNS}
    for row in rows:
        if row["withhold_cell_from_fit"]:
            group = f"{row['distance_band']}/{row['elevation_group']}"
            groups.setdefault(group, []).append(row["id"])

    def compare(routes, candidate, reference):
        return score_pairs(
            routes,
            {r: arms[candidate][r] for r in routes},
            {r: arms[reference][r] for r in routes},
        )

    scores = {
        arm: {
            group: compare(routes, arm, "ordinary") for group, routes in groups.items()
        }
        for arm in ["constant", *checkpoints]
    }
    verdicts = {}
    claims = [
        ("A_flat", "A", ("flat",)),
        ("A_all_signs", "A", SIGNS),
        ("B_all_signs", "B", SIGNS),
        ("C_all_signs", "C", SIGNS),
    ]
    for claim, stage, required in claims:
        passing = [
            seed
            for seed in SEEDS
            if all(scores[f"{stage}-{seed}"][sign]["passed"] for sign in required)
        ]
        verdicts[claim] = {
            "required_strata": list(required),
            "passing_seeds": passing,
            "reproducible": SEEDS[0] in passing and len(passing) >= 2,
        }

    contrasts = {}
    for seed in SEEDS:
        for reference in ("A", "C"):
            by_sign = {}
            for sign in SIGNS:
                pair = compare(groups[sign], f"B-{seed}", f"{reference}-{seed}")
                metrics = pair["comparison"]
                by_sign[sign] = {
                    "paired_counts": pair["paired_counts"],
                    "mean_fuel_change_percent": metrics["mean_fuel_change_percent"],
                    "mean_time_delta_s": metrics["mean_time_delta_s"],
                    "mean_abs_center_delta_m": metrics["mean_abs_center_delta_m"],
                }
            contrasts[f"B-{seed}/{reference}-{seed}"] = by_sign
    return {
        "panel_sha256": PANEL_SHA256,
        "evidence_scope": "Metric calculation on caller-verified outcomes",
        "versus_ordinary": scores,
        "competence": verdicts,
        "paired_training_comparisons": contrasts,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "outcomes", type=Path, help="verified outcome rows keyed by arm and route ID"
    )
    args = parser.parse_args()
    result = score_panel(
        json.loads(args.outcomes.read_bytes(), object_pairs_hook=unique_fields)
    )
    print(json.dumps(result, indent=2, allow_nan=False))
