#!/usr/bin/env python3
"""Run and audit the matched settled-centering Terminal PDG candidate."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from typing import Any

import late_braking_study as late
from terminal_handoff_audit import episode, read


FIXED_SIX = {
    ("handoff-contact-nominal-006", 419, "native"),
    ("handoff-contact-nominal-005", 419, "live"),
    ("handoff-apex-shifted-004", 773, "clock"),
    ("handoff-apex-shifted-004", 947, "live"),
    ("handoff-apex-shifted-000", 773, "clock"),
    ("handoff-descending-shifted-005", 419, "live"),
}
STAGES = ("anchors", "extend")
MODES = ("measure", "suppress_centerward", "settled_centering")
SAMPLE_KEYS = {
    "tick",
    "time_budget_s",
    "reference_inward_speed_mps",
    "requested_ax_mps2",
    "requested_ay_mps2",
}


def require(ok: bool, message: str) -> None:
    late.require(ok, message)


def key_of(row: dict[str, Any]) -> tuple[str, int, str]:
    return row["id"], row["seed"], row["arm"]


def finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def first_descending_tick(
    document: dict[str, Any],
    clearance_m: float,
    *,
    after_tick: int,
) -> int:
    initial = document["handoff"]["boundary"]
    require(initial is not None, "retained parent has no initial native takeover")
    initial_tick = initial["observation"]["physics_step"]
    for row in document["trace"]:
        tick = row["tick"]
        obs = row["obs"]
        if (
            tick >= initial_tick
            and tick > after_tick
            and tick % 60 == 0
            and row["owner"] == "terminal_pdg"
            and obs["velocity_mps"]["y"] < 0.0
            and 0.0 < obs["touchdown_clearance_m"] <= clearance_m
        ):
            return tick
    raise late.StudyError(f"no descending positive-clearance tick <= {clearance_m:g} m after {after_tick}")


def outcome_metrics(document: dict[str, Any]) -> dict[str, Any]:
    e = episode(document)
    final = e["final_state"]
    manifest = e["run"]["manifest"]
    summary = manifest["summary"]
    landing = summary.get("landing") or {}
    touchdown_offset = landing.get("touchdown_center_offset_m")
    if finite_number(touchdown_offset):
        center_error = abs(touchdown_offset)
        basis = "touchdown_center_offset_m"
    else:
        require(document["trace"], "capture trace is empty")
        target_dx = document["trace"][-1]["obs"].get("target_dx_m")
        center_error = abs(target_dx) if finite_number(target_dx) else None
        basis = "last_observed_target_dx_m" if center_error is not None else "unavailable"
    performance = document["evaluation"]["execution"].get("performance", {})
    updates = document["evaluation"]["execution"]["controller_updates"]
    return {
        "physical": final["physical_outcome"],
        "mission": final["mission_outcome"],
        "end_reason": final["end_reason"],
        "verified_target_landing": (
            document["evaluation"]["verified_target_landing"]
            and e["stop"] == "mission_terminal"
            and final["physical_outcome"] == "landed_on_target"
            and final["mission_outcome"] == "success"
            and final["end_reason"] == "touchdown_on_target"
        ),
        "time_s": final["sim_time_s"],
        "fuel_used_kg": summary["fuel_used_kg"],
        "absolute_center_error_m": center_error,
        "center_error_basis": basis,
        "cost": {
            "wall_time_us": performance.get("wall_time_us"),
            "thread_cpu_time_us": performance.get("thread_cpu_time_us"),
            "controller_compute_time_us": sum(row.get("compute_time_us", 0) for row in updates),
        },
    }


def load_stage_plan(retained: Path, roster: dict[str, Any]) -> list[dict[str, Any]]:
    plan: list[dict[str, Any]] = []
    for stage in STAGES:
        rows = late.build_plan(retained, stage, roster, earlier=False)
        for row in rows:
            parent = row["parent"]
            initial_tick = parent["handoff"]["boundary"]["observation"]["physics_step"]
            branch_tick = first_descending_tick(parent, 24.0, after_tick=initial_tick)
            require(branch_tick > initial_tick, f"B24 is not strictly after initial takeover: {row['id']}/{row['seed']}/{row['arm']}")
            require(branch_tick <= row["tick"], f"B24 occurs after the retained B8 tick: {row['id']}/{row['seed']}/{row['arm']}")
            row["stage"] = stage
            row["b24_tick"] = branch_tick
            row["b8_tick"] = row["tick"]
            plan.append(row)
    require(len(plan) == 13, f"registered cohort must contain 13 rows, got {len(plan)}")
    keys = [key_of(row) for row in plan]
    require(len(set(keys)) == 13, "registered cohort contains duplicate rows")
    successful_parent_keys = {key_of(row) for row in plan if row["raw_outcome"]["physical"] == "landed_on_target"}
    require(successful_parent_keys == FIXED_SIX, "retained ordinary measure successes differ from the fixed six")
    return plan


def old_stage_inputs(
    stage: str,
    rows: list[dict[str, Any]],
    late_evidence: Path,
    retained: Path,
    retained_seal_sha: str,
    teacher: Path,
) -> tuple[dict[str, Any], dict[tuple[str, int, str], dict[str, Any]]]:
    root = late_evidence / f"runner-final-{stage}"
    seal_path = root / "study-seal.json"
    summary_path = root / "summary.json"
    require(seal_path.is_file() and summary_path.is_file(), f"retained late-braking stage is incomplete: {root}")
    old_seal = late.load_json(seal_path)
    old_summary = late.load_json(summary_path)
    require(old_seal.get("stage") == stage and old_summary.get("stage") == stage, f"retained late-braking stage identity differs: {stage}")
    require(Path(old_seal["retained_root"]).resolve() == retained, f"retained root differs in late-braking seal: {stage}")
    require(old_seal["retained_input_seal_sha256"] == retained_seal_sha, f"retained input seal differs in late-braking stage: {stage}")
    require(Path(old_seal["teacher"]["path"]).resolve() == teacher, f"frozen teacher path differs in late-braking stage: {stage}")

    expected_cohort = [
        {
            "id": row["id"],
            "seed": row["seed"],
            "arm": row["arm"],
            "capture": str(row["capture"]),
            "capture_sha256": late.digest(row["capture"]),
            "protocol": str(row["protocol"]),
            "protocol_sha256": late.digest(row["protocol"]),
            "scenario": str(row["scenario"]),
            "scenario_sha256": row["scenario_sha256"],
            "branch_tick": row["b8_tick"],
        }
        for row in rows
    ]
    require(old_seal.get("cohort") == expected_cohort, f"retained late-braking cohort differs: {stage}")
    expected_run_count = len(rows) * 2
    require(old_summary.get("run_count") == expected_run_count, f"retained late-braking run count differs: {stage}")
    require(len(old_summary.get("runs", [])) == expected_run_count, f"retained late-braking run list differs: {stage}")
    run_index = {
        (run["id"], run["seed"], run["arm"], run["mode"]): run
        for run in old_summary["runs"]
    }
    require(len(run_index) == expected_run_count, f"retained late-braking runs are duplicated: {stage}")
    retained_rows: dict[tuple[str, int, str], dict[str, Any]] = {}
    for row in rows:
        ident, seed, arm = key_of(row)
        pair = {}
        for mode in ("measure", "suppress_centerward"):
            run = run_index.get((ident, seed, arm, mode))
            require(run is not None, f"retained {mode} run is missing: {ident}/{seed}/{arm}")
            capture_path = late.row_path(root, ident, seed, arm) / mode / "capture.json"
            require(Path(run["capture"]).resolve() == capture_path.resolve(), f"retained capture path differs: {capture_path}")
            require(late.digest(capture_path) == run["capture_sha256"], f"retained capture hash differs: {capture_path}")
            document = read(capture_path)
            receipt = late.load_json(capture_path.parent / "receipt.json")
            late.capture_proof(
                document,
                receipt["handoff_spec"],
                old_seal["binary"]["sha256"],
                old_seal["native_source_fingerprints"],
            )
            require(receipt["parent_capture_sha256"] == late.digest(row["capture"]), f"retained parent hash differs: {capture_path}")
            require(receipt["parent_protocol_sha256"] == late.digest(row["protocol"]), f"retained protocol hash differs: {capture_path}")
            require(receipt["scenario_sha256"] == row["scenario_sha256"], f"retained scenario hash differs: {capture_path}")
            require(receipt["branch_tick"] == row["b8_tick"], f"retained B8 tick differs: {capture_path}")
            require(late.validate_frames(document, mode, row["b8_tick"]) == receipt["result"]["frames"], f"retained frame audit differs: {capture_path}")
            require(run["result"] == receipt["result"], f"retained run receipt differs from summary: {capture_path}")
            pair[mode] = {"path": capture_path, "document": document, "receipt": receipt, "summary": run}
        late.compare_measure(pair["measure"]["document"], row["parent"], row["b8_tick"], full=True)
        late.compare_measure(pair["suppress_centerward"]["document"], pair["measure"]["document"], row["b8_tick"], full=False)
        retained_rows[key_of(row)] = pair
    return {
        "root": root,
        "seal_path": seal_path,
        "seal_sha256": late.digest(seal_path),
        "summary_path": summary_path,
        "summary_sha256": late.digest(summary_path),
        "seal": old_seal,
    }, retained_rows


def validate_settled_record(
    document: dict[str, Any],
    measure: dict[str, Any],
    b24_tick: int,
) -> dict[str, Any]:
    record = document.get("settled_centering")
    require(isinstance(record, dict) and set(record) == {"late_suppression_tick", "samples"}, "settled_centering record shape differs")
    suppression_tick = record["late_suppression_tick"]
    require(isinstance(suppression_tick, int) and not isinstance(suppression_tick, bool), "late suppression tick must be an integer")
    require(suppression_tick >= b24_tick and suppression_tick % 60 == 0, "late suppression tick is off the registered half-second cadence")
    expected_late_tick = first_descending_tick(document, 8.0, after_tick=b24_tick - 1)
    require(suppression_tick == expected_late_tick, "late suppression is not at the first eligible own-state tick")

    frames = document["late_braking"]["frames"]
    trace_by_tick = {row["tick"]: row for row in document["trace"]}
    suppressed = [row for row in frames if row["suppressed"]]
    require(all(frame["tick"] >= suppression_tick for frame in suppressed),
            "suppression started before the registered late tick")

    vehicle = document["scenario"]["vehicle"]

    def issued_acceleration(row):
        obs, cmd = row["obs"], row["command"]
        minimum = vehicle["min_throttle_frac"]
        raw = cmd["throttle_frac"]
        applied = minimum + (1 - minimum) * raw if raw > 0.0 else 0.0
        magnitude = vehicle["max_thrust_n"] / obs["mass_kg"] * applied
        angle = cmd["target_attitude_rad"]
        return magnitude * math.sin(angle), magnitude * math.cos(angle)

    samples = record["samples"]
    require(isinstance(samples, list), "settled_centering.samples must be an array")
    sample_ticks: list[int] = []
    for sample in samples:
        require(isinstance(sample, dict) and set(sample) == SAMPLE_KEYS, "settled-centering sample shape differs")
        tick = sample["tick"]
        require(isinstance(tick, int) and not isinstance(tick, bool) and tick % 2 == 0, "settled-centering sample tick is off controller cadence")
        require(b24_tick <= tick < suppression_tick, "settled-centering sample is outside its pre-suppression window")
        require(tick in trace_by_tick, f"settled-centering sample is absent from trace: {tick}")
        for name in ("time_budget_s", "reference_inward_speed_mps", "requested_ax_mps2", "requested_ay_mps2"):
            require(finite_number(sample[name]), f"settled-centering sample {name} must be finite")
        require(sample["time_budget_s"] > 0.0, "settled-centering time budget must be positive")
        trace = trace_by_tick[tick]
        obs = trace["obs"]
        require(trace["owner"] == "terminal_pdg" and obs["velocity_mps"]["y"] < 0.0
                and 8.0 < obs["touchdown_clearance_m"] <= 24.0,
                "settled-centering sample is outside eligible native descent")
        ax, ay = issued_acceleration(trace)
        require(math.isclose(ax, sample["requested_ax_mps2"], abs_tol=1e-9, rel_tol=0),
                "sample lateral request differs from the issued command")
        require(math.isclose(ay, sample["requested_ay_mps2"], abs_tol=1e-9, rel_tol=0),
                "sample vertical request differs from the issued command")
        sample_ticks.append(tick)
    require(sample_ticks == sorted(set(sample_ticks)), "settled-centering samples are not unique and ordered")
    changes = sample_ticks + [frame["tick"] for frame in suppressed]
    if not changes:
        require(document["trace"] == measure["trace"] and episode(document) == episode(measure),
                "a candidate with no altered commands differs from the ordinary execution")
        return {"late_suppression_tick": suppression_tick, "sample_count": 0, "first_changed_tick": None}
    first_tick = min(changes)
    index = first_tick // 2
    require(document["trace"][:index] == measure["trace"][:index], "candidate trace prefix differs before first altered command")
    candidate_trace_row = document["trace"][index]
    measure_trace_row = measure["trace"][index]
    require(candidate_trace_row["tick"] == first_tick and measure_trace_row["tick"] == first_tick, "first changed command index differs")
    require(candidate_trace_row["obs"] == measure_trace_row["obs"], "first changed command observation differs from measure")
    require(candidate_trace_row["owner"] == measure_trace_row["owner"] == "terminal_pdg", "first changed command is not native owned")
    candidate_ax, candidate_ay = issued_acceleration(candidate_trace_row)
    measure_ax, measure_ay = issued_acceleration(measure_trace_row)
    require(math.isclose(candidate_ay, measure_ay, abs_tol=1e-9, rel_tol=0),
            "vertical request changed on the first altered command")
    require(candidate_ax != measure_ax, "first activation did not change the lateral request")
    require(candidate_trace_row["command"] != measure_trace_row["command"], "first activation did not change the issued command")
    return {
        "late_suppression_tick": suppression_tick,
        "sample_count": len(samples),
        "first_changed_tick": first_tick,
        "first_changed_observation": candidate_trace_row["obs"],
        "first_changed_vertical_request_mps2": candidate_ay,
        "first_changed_lateral_request_mps2": candidate_ax,
        "measure_lateral_request_mps2": measure_ax,
    }


def validate_b8_replay(
    replay: dict[str, Any],
    replay_protocol: Path,
    retained_ablation: dict[str, Any],
    b24_boundary: dict[str, Any],
    row: dict[str, Any],
) -> None:
    old = retained_ablation["document"]
    require(replay.get("settled_centering") is None, "B8 control unexpectedly has settled-centering evidence")
    require(replay["handoff"]["boundary"] == old["handoff"]["boundary"], "B8 replay changed the original takeover")
    require({k: v for k, v in replay["handoff"]["spec"].items() if k != "comparison_tick"} == old["handoff"]["spec"], "B8 replay changed the old handoff spec beyond comparison_tick")
    require(replay["trace"] == old["trace"], "B8 replay trace differs from retained ablation")
    require(late.stable_updates(replay) == late.stable_updates(old), "B8 replay frames differ from retained ablation")
    require(episode(replay) == episode(old), "B8 replay episode differs from retained ablation")
    require(replay["late_braking"] == old["late_braking"], "B8 replay late-braking record differs from retained ablation")
    require(replay["late_braking"]["boundary"]["observation"]["physics_step"] == row["b8_tick"], "B8 replay did not retain the old ablation boundary")
    boundary = replay.get("comparison_boundary")
    require(isinstance(boundary, dict) and set(boundary) == {"observation", "prefix_command_sha256", "state"}, "B24 comparison boundary shape differs")
    require(boundary == b24_boundary, "B8 replay B24 boundary differs from B24 measure/candidate")
    retained_protocol = retained_ablation["path"].parent / "protocol.jsonl"
    protocol = lambda path: [json.loads(line) for line in path.read_text().splitlines()]
    require(protocol(replay_protocol) == protocol(retained_protocol), "B8 replay wire prefix differs from retained ablation")


def verify_case(
    row: dict[str, Any],
    new_root: Path,
    retained_pair: dict[str, Any],
    current_source_seal: dict[str, Any],
    binary_sha: str,
) -> dict[str, Any]:
    case_root = late.row_path(new_root, row["id"], row["seed"], row["arm"])
    measure_path = case_root / "measure" / "capture.json"
    candidate_path = case_root / "settled_centering" / "capture.json"
    b8_path = case_root / "suppress_centerward" / "capture.json"
    measure = read(measure_path)
    candidate = read(candidate_path)
    b8_replay = read(b8_path)
    for path, document in ((measure_path, measure), (candidate_path, candidate), (b8_path, b8_replay)):
        receipt = late.load_json(path.parent / "receipt.json")
        late.capture_proof(document, receipt["handoff_spec"], binary_sha, current_source_seal["native_source_fingerprints"])
        require(late.validate_frames(document, receipt["mode"], receipt["branch_tick"]) == receipt["result"]["frames"], f"frame summary differs: {path}")
    late.compare_measure(measure, row["parent"], row["b24_tick"], full=True)
    late.compare_measure(candidate, measure, row["b24_tick"], full=False)
    current_b8_receipt = late.load_json(b8_path.parent / "receipt.json")
    require(current_b8_receipt["branch_tick"] == row["b8_tick"] and current_b8_receipt.get("comparison_tick") in (None, row["b24_tick"]), "B8 replay boundary ticks differ")
    late.compare_measure(b8_replay, retained_pair["measure"]["document"], row["b8_tick"], full=False)
    validate_b8_replay(
        b8_replay,
        b8_path.parent / "protocol.jsonl",
        retained_pair["suppress_centerward"],
        measure["late_braking"]["boundary"],
        row,
    )
    require(measure["late_braking"]["boundary"] == candidate["late_braking"]["boundary"], "candidate B24 boundary differs from warm measure")
    require(measure["late_braking"]["boundary"] == b8_replay["comparison_boundary"], "B8 replay B24 boundary differs from warm measure")
    require(measure["handoff"]["boundary"] == row["parent"]["handoff"]["boundary"], "warm measure changed original native takeover")
    require(candidate.get("settled_centering") is not None, "candidate lacks settled-centering record")
    activation = validate_settled_record(candidate, measure, row["b24_tick"])

    positive_control = key_of(row) == ("handoff-apex-shifted-004", 947, "live")
    control_exact_no_change = False
    if positive_control:
        control_exact_no_change = (
            candidate["trace"] == measure["trace"]
            and episode(candidate) == episode(measure)
            and not candidate["settled_centering"]["samples"]
        )

    artifacts = {}
    documents = {"measure": measure_path, "ablation_replay": b8_path, "candidate": candidate_path}
    for name, path in documents.items():
        artifacts[name] = {
            "capture": str(path),
            "capture_sha256": late.digest(path),
            "protocol": str(path.parent / "protocol.jsonl"),
            "protocol_sha256": late.digest(path.parent / "protocol.jsonl"),
            "metrics": outcome_metrics(read(path)),
        }
    return {
        "stage": row["stage"],
        "id": row["id"],
        "seed": row["seed"],
        "arm": row["arm"],
        "ordinary_parent": row["raw_outcome"],
        "b24_tick": row["b24_tick"],
        "retained_b8_tick": row["b8_tick"],
        "incoming_takeover_tick": row["parent"]["handoff"]["boundary"]["observation"]["physics_step"],
        "activation": activation,
        "positive_control": positive_control,
        "positive_control_exact_no_change": control_exact_no_change,
        "artifacts": artifacts,
    }


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def advancement(cases: list[dict[str, Any]]) -> dict[str, Any]:
    by_key = {(row["id"], row["seed"], row["arm"]): row for row in cases}
    fixed = [by_key[key] for key in sorted(FIXED_SIX)]
    candidate_offsets = [row["artifacts"]["candidate"]["metrics"]["absolute_center_error_m"] for row in fixed]
    ablation_offsets = [row["artifacts"]["ablation_replay"]["metrics"]["absolute_center_error_m"] for row in fixed]
    fixed_touchdowns = all(
        row["artifacts"]["candidate"]["metrics"]["physical"] == "landed_on_target"
        and row["artifacts"]["candidate"]["metrics"]["center_error_basis"] == "touchdown_center_offset_m"
        and row["artifacts"]["ablation_replay"]["metrics"]["physical"] == "landed_on_target"
        and row["artifacts"]["ablation_replay"]["metrics"]["center_error_basis"] == "touchdown_center_offset_m"
        for row in fixed
    )
    candidate_fuel = [row["artifacts"]["candidate"]["metrics"]["fuel_used_kg"] for row in fixed]
    ablation_fuel = [row["artifacts"]["ablation_replay"]["metrics"]["fuel_used_kg"] for row in fixed]
    candidate_time = [row["artifacts"]["candidate"]["metrics"]["time_s"] for row in fixed]
    ablation_time = [row["artifacts"]["ablation_replay"]["metrics"]["time_s"] for row in fixed]
    fuel_denominator = mean(ablation_fuel)
    fuel_regression_pct = (
        100.0 * (mean(candidate_fuel) - fuel_denominator) / fuel_denominator
        if fuel_denominator not in (None, 0.0)
        else None
    )
    center_improvement = (
        mean(ablation_offsets) - mean(candidate_offsets)
        if all(finite_number(v) for v in candidate_offsets + ablation_offsets)
        else None
    )
    time_regression_s = mean(candidate_time) - mean(ablation_time)
    positive_control = next((row for row in cases if row["positive_control"]), None)
    complete = len(cases) == 13 and all(
        all(artifact["capture_sha256"] and artifact["protocol_sha256"] for artifact in row["artifacts"].values())
        for row in cases
    )
    recovered = sum(row["artifacts"]["candidate"]["metrics"]["verified_target_landing"]
                    for row in cases if key_of(row) not in FIXED_SIX)
    preserved = sum(row["artifacts"]["candidate"]["metrics"]["verified_target_landing"] for row in fixed)
    placement_pass = fixed_touchdowns and center_improvement is not None and center_improvement >= 0.75
    cost_pass = fuel_regression_pct is not None and fuel_regression_pct <= 5.0 and time_regression_s <= 1.0
    control_pass = positive_control is not None and positive_control["positive_control_exact_no_change"]
    return {
        "cohort_verified_n": len(cases),
        "cohort_n": 13,
        "all_case_artifacts_verified": complete,
        "recovered": recovered,
        "preserved": preserved,
        "fixed_six_original_successes": [list(key) for key in sorted(FIXED_SIX)],
        "fixed_six_n": len(fixed),
        "fixed_six_touchdown_denominator_n": sum(row["artifacts"]["candidate"]["metrics"]["center_error_basis"] == "touchdown_center_offset_m" for row in fixed),
        "fixed_six_mean_absolute_center_error_improvement_m": center_improvement,
        "minimum_improvement_m": 0.75,
        "fixed_six_landed_for_comparison": fixed_touchdowns,
        "fixed_six_mean_fuel_regression_pct": fuel_regression_pct,
        "maximum_mean_fuel_regression_pct": 5.0,
        "fixed_six_mean_time_regression_s": time_regression_s,
        "maximum_mean_time_regression_s": 1.0,
        "positive_control_key": ["handoff-apex-shifted-004", 947, "live"],
        "positive_control_exact_no_change": control_pass,
        "eligible_for_next_stage": (
            complete and recovered == 7 and preserved == 6 and placement_pass and cost_pass and control_pass
        ),
    }


def deltas(cases: list[dict[str, Any]], baseline_name: str) -> dict[str, Any]:
    pairs = []
    for row in cases:
        candidate = row["artifacts"]["candidate"]["metrics"]
        baseline = row["artifacts"][baseline_name]["metrics"]
        pairs.append({
            "key": [row["id"], row["seed"], row["arm"]],
            "physical": {"candidate": candidate["physical"], "baseline": baseline["physical"]},
            "absolute_center_error_m": {
                "candidate": candidate["absolute_center_error_m"],
                "baseline": baseline["absolute_center_error_m"],
                "candidate_minus_baseline": (
                    candidate["absolute_center_error_m"] - baseline["absolute_center_error_m"]
                    if finite_number(candidate["absolute_center_error_m"]) and finite_number(baseline["absolute_center_error_m"])
                    else None
                ),
                "candidate_basis": candidate["center_error_basis"],
                "baseline_basis": baseline["center_error_basis"],
            },
            "fuel_used_kg": {
                "candidate": candidate["fuel_used_kg"],
                "baseline": baseline["fuel_used_kg"],
                "candidate_minus_baseline": candidate["fuel_used_kg"] - baseline["fuel_used_kg"],
            },
            "time_s": {
                "candidate": candidate["time_s"],
                "baseline": baseline["time_s"],
                "candidate_minus_baseline": candidate["time_s"] - baseline["time_s"],
            },
        })
    candidate_fuel = [row["artifacts"]["candidate"]["metrics"]["fuel_used_kg"] for row in cases]
    baseline_fuel = [row["artifacts"][baseline_name]["metrics"]["fuel_used_kg"] for row in cases]
    fuel_mean = mean(baseline_fuel)
    return {
        "n": len(pairs),
        "candidate_minus_baseline_mean_fuel_kg": mean(candidate_fuel) - mean(baseline_fuel),
        "candidate_minus_baseline_mean_fuel_pct": 100.0 * (mean(candidate_fuel) - fuel_mean) / fuel_mean if fuel_mean else None,
        "candidate_minus_baseline_mean_time_s": mean([row["artifacts"]["candidate"]["metrics"]["time_s"] for row in cases]) - mean([row["artifacts"][baseline_name]["metrics"]["time_s"] for row in cases]),
        "cases": pairs,
    }


def run_stage(args: argparse.Namespace) -> None:
    retained = args.retained.resolve()
    late_evidence = args.late_evidence.resolve()
    binary = args.binary.resolve()
    teacher = args.teacher.resolve()
    output = args.output.resolve()
    require(retained.is_dir() and late_evidence.is_dir() and binary.is_file() and teacher.is_file(), "retained evidence, late evidence, binary, or teacher is missing")
    require(not output.exists(), f"output must be new: {output}")
    retained_seal_path = retained / "input-seal.json"
    roster = late.load_json(retained_seal_path)
    retained_seal_sha = late.digest(retained_seal_path)
    teacher_sha = late.digest(teacher)
    sealed_sources = {Path(path).resolve(): sha for path, sha in roster["sources"].items()}
    require(sealed_sources.get(teacher) == teacher_sha, "frozen teacher differs from retained input seal")
    plan = load_stage_plan(retained, roster)
    rows_by_stage = {stage: [row for row in plan if row["stage"] == stage] for stage in STAGES}
    old_stage_info = {}
    old_rows: dict[tuple[str, int, str], dict[str, Any]] = {}
    for stage in STAGES:
        info, stage_rows = old_stage_inputs(stage, rows_by_stage[stage], late_evidence, retained, retained_seal_sha, teacher)
        old_stage_info[stage] = info
        old_rows.update(stage_rows)
    require(len(old_rows) == 13, "retained late evidence does not cover all 13 parents")

    binary_sha = late.digest(binary)
    fingerprints = late.source_fingerprints(roster, teacher, Path(late.__file__))
    fingerprints[str(Path(__file__).resolve())] = late.digest(Path(__file__))
    native_sources = late.native_fingerprints(roster)
    old_seals = {
        stage: {
            "study_seal": str(info["seal_path"]),
            "study_seal_sha256": info["seal_sha256"],
            "summary": str(info["summary_path"]),
            "summary_sha256": info["summary_sha256"],
            "old_binary": info["seal"]["binary"],
            "old_native_source_fingerprints": info["seal"]["native_source_fingerprints"],
        }
        for stage, info in old_stage_info.items()
    }
    cohort = []
    for row in plan:
        old = old_rows[key_of(row)]
        cohort.append({
            "stage": row["stage"],
            "id": row["id"],
            "seed": row["seed"],
            "arm": row["arm"],
            "parent_capture": str(row["capture"]),
            "parent_capture_sha256": late.digest(row["capture"]),
            "parent_protocol": str(row["protocol"]),
            "parent_protocol_sha256": late.digest(row["protocol"]),
            "scenario": str(row["scenario"]),
            "scenario_sha256": row["scenario_sha256"],
            "b24_tick": row["b24_tick"],
            "b8_tick": row["b8_tick"],
            "retained_measure": str(old["measure"]["path"]),
            "retained_measure_sha256": late.digest(old["measure"]["path"]),
            "retained_ablation": str(old["suppress_centerward"]["path"]),
            "retained_ablation_sha256": late.digest(old["suppress_centerward"]["path"]),
        })
    seal = {
        "schema": 1,
        "retained_root": str(retained),
        "retained_input_seal": str(retained_seal_path),
        "retained_input_seal_sha256": retained_seal_sha,
        "late_evidence_root": str(late_evidence),
        "late_evidence_stages": old_seals,
        "binary": {"path": str(binary), "sha256": binary_sha},
        "teacher": {"path": str(teacher), "sha256": teacher_sha},
        "input_source_fingerprints": fingerprints,
        "native_source_fingerprints": native_sources,
        "cohort": cohort,
        "fixed_six": [list(key) for key in sorted(FIXED_SIX)],
        "mode_branch_ticks": {
            "measure": "B24",
            "settled_centering": "B24",
            "suppress_centerward": "retained original B8, with comparison_tick=B24",
        },
    }
    output.mkdir(parents=True, exist_ok=False)
    late.write_new(output / "study-seal.json", seal)
    late.write_new(output / "stage-plan.json", {"modes": list(MODES), "cohort": cohort})

    teacher_fn = late.load_teacher(teacher)
    case_rows = []
    for row in plan:
        out_root = late.row_path(output, row["id"], row["seed"], row["arm"])
        measure_run = late.run_one(
            binary, binary_sha, row["scenario"], row["scenario_sha256"], row["capture"], row["protocol"],
            out_root / "measure", "measure", row["b24_tick"], teacher_fn, fingerprints, native_sources,
        )
        late.compare_measure(measure_run["document"], row["parent"], row["b24_tick"], full=True)
        candidate_run = late.run_one(
            binary, binary_sha, row["scenario"], row["scenario_sha256"], row["capture"], row["protocol"],
            out_root / "settled_centering", "settled_centering", row["b24_tick"], teacher_fn, fingerprints, native_sources,
        )
        late.compare_measure(candidate_run["document"], measure_run["document"], row["b24_tick"], full=False)
        b8_run = late.run_one(
            binary, binary_sha, row["scenario"], row["scenario_sha256"], row["capture"], row["protocol"],
            out_root / "suppress_centerward", "suppress_centerward", row["b8_tick"], teacher_fn, fingerprints, native_sources,
            comparison_tick=row["b24_tick"],
        )
        old = old_rows[key_of(row)]
        validate_b8_replay(
            b8_run["document"],
            out_root / "suppress_centerward" / "protocol.jsonl",
            old["suppress_centerward"],
            measure_run["document"]["late_braking"]["boundary"],
            row,
        )
        require(b8_run["document"]["comparison_boundary"] == candidate_run["document"]["late_braking"]["boundary"], "B8 replay comparison boundary differs from candidate")
        print(f"{row['id']} seed {row['seed']} {row['arm']} B24={row['b24_tick']} B8={row['b8_tick']}: candidate {late.outcome(candidate_run['document'])['physical']}", flush=True)
    for path, expected in fingerprints.items():
        require(late.digest(Path(path)) == expected, f"source changed during study: {path}")
    require(late.digest(binary) == binary_sha and late.digest(teacher) == teacher_sha, "binary or teacher changed during study")
    require(late.digest(retained_seal_path) == retained_seal_sha, "retained input seal changed during study")

    # Read back the create-only artifacts to produce a single audited summary.
    case_rows = [verify_case(row, output, old_rows[key_of(row)], seal, binary_sha) for row in plan]
    placement = {
        arm: {
            "case_n": len(case_rows),
            "landed_on_target_n": sum(row["artifacts"][arm]["metrics"]["physical"] == "landed_on_target" for row in case_rows),
            "touchdown_center_error_n": sum(row["artifacts"][arm]["metrics"]["center_error_basis"] == "touchdown_center_offset_m" for row in case_rows),
            "mean_touchdown_center_error_m": mean([
                row["artifacts"][arm]["metrics"]["absolute_center_error_m"]
                for row in case_rows
                if row["artifacts"][arm]["metrics"]["center_error_basis"] == "touchdown_center_offset_m"
            ]),
        }
        for arm in ("measure", "ablation_replay", "candidate")
    }
    summary = {
        "schema": 1,
        "cohort_n": len(case_rows),
        "run_count": len(case_rows) * len(MODES),
        "proofs": "pass",
        "placement_by_arm": placement,
        "candidate_minus_measure": deltas(case_rows, "measure"),
        "candidate_minus_ablation_replay": deltas(case_rows, "ablation_replay"),
        "advancement": advancement(case_rows),
        "cases": case_rows,
    }
    late.write_new(output / "summary.json", summary)
    audit = audit_stage(output)
    late.write_new(output / "audit.json", audit)
    print(json.dumps(audit, indent=2))


def audit_stage(output: Path) -> dict[str, Any]:
    seal = late.load_json(output / "study-seal.json")
    plan = late.load_json(output / "stage-plan.json")
    summary = late.load_json(output / "summary.json")
    retained = Path(seal["retained_root"])
    retained_seal = Path(seal["retained_input_seal"])
    binary = Path(seal["binary"]["path"])
    teacher = Path(seal["teacher"]["path"])
    require(retained.resolve() == Path(seal["retained_root"]).resolve(), "retained root differs from seal")
    require(late.digest(retained_seal) == seal["retained_input_seal_sha256"], "retained input seal changed")
    require(late.digest(binary) == seal["binary"]["sha256"], "binary changed since seal")
    require(late.digest(teacher) == seal["teacher"]["sha256"], "teacher changed since seal")
    for path, expected in seal["input_source_fingerprints"].items():
        require(late.digest(Path(path)) == expected, f"source changed since seal: {path}")
    for stage, old in seal["late_evidence_stages"].items():
        require(late.digest(Path(old["study_seal"])) == old["study_seal_sha256"], f"retained late-braking seal changed: {stage}")
        require(late.digest(Path(old["summary"])) == old["summary_sha256"], f"retained late-braking summary changed: {stage}")
    roster = late.load_json(retained_seal)
    plan_rows = load_stage_plan(retained, roster)
    require(plan.get("modes") == list(MODES) and len(plan.get("cohort", [])) == 13, "stage plan differs")
    require(summary.get("run_count") == 39 and summary.get("cohort_n") == 13, "study summary count differs")
    old_rows: dict[tuple[str, int, str], dict[str, Any]] = {}
    late_root = Path(seal["late_evidence_root"])
    for stage in STAGES:
        _, stage_old_rows = old_stage_inputs(
            stage,
            [row for row in plan_rows if row["stage"] == stage],
            late_root,
            retained,
            seal["retained_input_seal_sha256"],
            teacher,
        )
        old_rows.update(stage_old_rows)
    require(len(summary.get("cases", [])) == 13, "study summary case count differs")
    by_key = {(row["id"], row["seed"], row["arm"]): row for row in summary["cases"]}
    require(len(by_key) == 13, "study summary case identities are duplicated")
    require(set(by_key) == {key_of(row) for row in plan_rows}, "study summary cohort differs")
    for row in plan_rows:
        recorded = by_key[key_of(row)]
        require(recorded["b24_tick"] == row["b24_tick"] and recorded["retained_b8_tick"] == row["b8_tick"], "recorded branch ticks differ")
        verified = verify_case(row, output, old_rows[key_of(row)], seal, seal["binary"]["sha256"])
        require(recorded == verified, f"summary case differs from capture readback: {key_of(row)}")
    require(summary["placement_by_arm"] == {
        arm: {
            "case_n": 13,
            "landed_on_target_n": sum(row["artifacts"][arm]["metrics"]["physical"] == "landed_on_target" for row in summary["cases"]),
            "touchdown_center_error_n": sum(row["artifacts"][arm]["metrics"]["center_error_basis"] == "touchdown_center_offset_m" for row in summary["cases"]),
            "mean_touchdown_center_error_m": mean([
                row["artifacts"][arm]["metrics"]["absolute_center_error_m"]
                for row in summary["cases"]
                if row["artifacts"][arm]["metrics"]["center_error_basis"] == "touchdown_center_offset_m"
            ]),
        }
        for arm in ("measure", "ablation_replay", "candidate")
    }, "placement summary differs from readback")
    require(summary["advancement"] == advancement(summary["cases"]), "advancement gate differs from readback")
    require(summary["candidate_minus_measure"] == deltas(summary["cases"], "measure"), "ordinary comparison differs from readback")
    require(summary["candidate_minus_ablation_replay"] == deltas(summary["cases"], "ablation_replay"), "ablation comparison differs from readback")
    return {
        "cohort_n": 13,
        "run_count": 39,
        "proofs": "pass",
        "advancement": summary["advancement"],
        "output": str(output.resolve()),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path)
    parser.add_argument("--late-evidence", type=Path)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--teacher", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--audit-only", action="store_true", help="read back an existing candidate stage without launching flights")
    args = parser.parse_args()
    if args.audit_only:
        result = audit_stage(args.output.resolve())
        print(json.dumps(result, indent=2))
        return
    require(args.retained is not None and args.late_evidence is not None and args.binary is not None and args.teacher is not None, "--retained, --late-evidence, --binary and --teacher are required for a run")
    run_stage(args)


if __name__ == "__main__":
    try:
        main()
    except (late.StudyError, OSError, KeyError, TypeError, ValueError) as exc:
        raise SystemExit(f"terminal centering study failed: {exc}") from exc
