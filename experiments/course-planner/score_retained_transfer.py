"""Apply retrospective competence margins to the audited native flat-transfer capture."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from executor import digest, read, write
from landing_objective import GATE_MARGINS
from paired_landing_metrics import score_pairs
from transfer_update_analysis import index_heldout
from transfer_update_study import verified_receipt


def read_audit(root, protocol, qualification):
    audit = read(root / "independent-audit/result.json")
    frozen = read(root / "frozen.json")["sha256"]
    provenance = audit["provenance"]
    replay = audit["policy_behavior_replay"]
    if (
        protocol["version"] != 2
        or protocol["terminal_backend"] != "native"
        or qualification["use_intact"] is not True
        or audit["schema"] != "native-transfer-rl-independent-audit-v1"
        or audit["terminal_backend"] != "native"
        or audit["audit_status"] != "pass"
        or audit["failure_count"] != 0
        or replay["decision_count"] <= 0
        or replay["mismatch_count"] != 0
    ):
        raise ValueError(
            "requires a native v2 capture with successful policy reconstruction"
        )

    for name in ("protocol", "qualification"):
        actual = digest(root / f"{name}.json")
        if actual != frozen[f"{name}.json"] or actual != provenance[f"{name}_sha256"]:
            raise ValueError(f"{name} differs from the frozen or audited version")
    arms = [
        f"{mode}-{seed}" for mode in protocol["modes"] for seed in protocol["seeds"]
    ]
    for arm in arms:
        binding = provenance["frozen_policy_hashes_and_bindings"][arm]
        name = f"{arm}.json"
        if not (
            binding["protocol_bound"]
            and binding["qualification_bound"]
            and digest(root / name)
            == frozen[name]
            == binding["expected"]
            == binding["actual"]
        ):
            raise ValueError(f"{arm} differs from the reconstructed checkpoint")
    return audit


def metric_row(row, audited, expected_inputs):
    """The archive reader has already checked hashes, reconstruction and replay proofs."""
    out = row["outcome"]
    proof = row["proof"]
    landed = out["physical"] == "landed_on_target" and out["mission"] == "success"
    if out["landed"] is not landed or proof["verified_target_landing"] is not landed:
        raise ValueError(f"inconsistent landing evidence for {row['archive']}")
    if (
        row["intact"] is not True
        or row["mirror"]
        or row["prepare"] is not None
        or out["poly_work"] != 0
        or out["first_poly_command"] is not None
        or (
            out["handoff"] is not None
            and out["first_terminal_transfer_command_applied"] is not True
        )
    ):
        raise ValueError(f"unexpected backend or preparation in {row['archive']}")

    # Use the audit's exact request-trace encoding to bind this receipt to the
    # saved independent reconstruction. No policy needs to be loaded or flown.
    trace = [
        {"tick": step["tick"], "request": step["request"]} for step in row["trace"]
    ]
    payload = (
        json.dumps(trace, allow_nan=False, sort_keys=True, separators=(",", ":")) + "\n"
    )
    route = str(row["distance"])
    if (
        audited["request_trace_digest_by_distance"][route]
        != sha256(payload.encode()).hexdigest()
        or audited["command_digest_by_distance"][route] != out["commands_sha256"]
    ):
        raise ValueError(f"receipt differs from audited flight for {row['archive']}")
    inputs = {
        (Path(item["path"]).name, item["sha256"]) for item in proof["input_files"]
    }
    if not expected_inputs.issubset(inputs):
        raise ValueError(f"flight lacks a frozen input binding in {row['archive']}")
    return {
        "verified_landing": landed,
        "fuel_kg": out["fuel_kg"],
        "time_s": out["flight_time_s"],
        "abs_center_m": out["touchdown_error_m"],
    }


def score_panel(root, stage, design, audit, frozen, frozen_hash):
    declaration = read(root / f"{stage}.json")
    receipts = []
    for path in sorted((root / "receipts").glob(f"{stage}-*.json")):
        row = verified_receipt(root, path)
        if row["stage"] != stage or row["archive"] != f"{path.stem}.tar.gz":
            raise ValueError(f"wrong flight identity for {path.name}")
        receipts.append(row)
    indexed, arms = index_heldout(receipts, declaration, design, use_intact=True)
    routes = [str(d) for d in indexed]
    if len(routes) != len(design["interior"]) + len(design["outer"]):
        raise ValueError(f"repeated route in {stage} manifest")
    metrics = {arm: {} for arm in arms}
    for distance, entry in indexed.items():
        scenario_name = f"{distance}.json"
        scenario_hash = design["scenarios"][scenario_name]
        if digest(root / "scenarios" / scenario_name) != scenario_hash:
            raise ValueError(f"route differs from protocol for {stage}/{distance}")
        strategies = entry["strategies"]
        ordinary = strategies["fixed-1.0"]
        for arm, row in strategies.items():
            if row["proof"]["scenario_sha256"] != ordinary["proof"]["scenario_sha256"]:
                raise ValueError(
                    f"comparison uses different physical scenarios at {distance}"
                )
            inputs = {
                ("protocol.json", frozen["protocol.json"]),
                (scenario_name, scenario_hash),
            }
            if not arm.startswith("fixed-"):
                inputs.add(("frozen.json", frozen_hash))
                inputs.add((f"{arm}.json", frozen[f"{arm}.json"]))
            metrics[arm][str(distance)] = metric_row(row, audit["arms"][arm], inputs)

    scores = {
        arm: score_pairs(routes, outcomes, metrics["fixed-1.0"])
        for arm, outcomes in metrics.items()
        if arm != "fixed-1.0"
    }
    families = {}
    for mode in design["modes"]:
        passing = [
            seed for seed in design["seeds"] if scores[f"{mode}-{seed}"]["passed"]
        ]
        families[mode] = {
            "passing_seeds": passing,
            "reproducible": design["primary_seed"] in passing and len(passing) >= 2,
        }
    return {
        "routes": routes,
        "archive_count": len(receipts),
        "scores": scores,
        "families": families,
    }


def score_capture(root):
    protocol = read(root / "protocol.json")
    qualification = read(root / "qualification.json")
    audit = read_audit(root, protocol, qualification)
    frozen_path = root / "frozen.json"
    frozen = read(frozen_path)["sha256"]
    panels = {}
    for stage in ("heldout", "confirmation"):
        design = (
            protocol if stage == "heldout" else {**protocol, **protocol["confirmation"]}
        )
        panels[stage] = score_panel(
            root, stage, design, audit["panels"][stage], frozen, digest(frozen_path)
        )
    if set(panels["heldout"]["routes"]) & set(panels["confirmation"]["routes"]):
        raise ValueError("the two scored panels overlap")
    return {
        "schema": "retrospective-native-transfer-competence-v1",
        "source": str(root),
        "reference": "fixed-1.0",
        "audit_sha256": digest(root / "independent-audit/result.json"),
        "protocol_sha256": frozen["protocol.json"],
        "primary_seed": protocol["primary_seed"],
        "margins": {k: v for k, v in GATE_MARGINS.items() if k.startswith("max_mean_")},
        "panels": panels,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument(
        "--output", type=Path, help="new JSON file (defaults to stdout)"
    )
    args = parser.parse_args()
    result = score_capture(args.capture.resolve())
    if args.output is None:
        print(json.dumps(result, indent=2, allow_nan=False))
    else:
        write(args.output, result)
