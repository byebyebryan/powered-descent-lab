"""Aggregate and audit the matched live terminal-handoff experiment."""

import argparse
import hashlib
import json
import math
import statistics
import struct
from collections import Counter
from pathlib import Path


SEEDS = (419, 773, 947)
CLOCK_TICKS = {
    "pad": 2940,
    "rising": 3060,
    "apex": 3300,
    "descending": 840,
    "contact": 60,
}
STRATEGIES = ("learned", "live", "clock", "guarded_clock", "native")
COMPARISONS = (
    ("live", "learned"),
    ("live", "clock"),
    ("live", "guarded_clock"),
    ("live", "native"),
    ("clock", "learned"),
    ("clock", "guarded_clock"),
    ("clock", "native"),
    ("guarded_clock", "learned"),
    ("guarded_clock", "native"),
    ("native", "learned"),
)
METRICS = (
    "fuel_used_kg",
    "fuel_remaining_kg",
    "sim_time_s",
    "absolute_center_error_m",
)


class AuditError(ValueError):
    """The supplied study is incomplete or fails an evidence invariant."""


def require(condition, message):
    if not condition:
        raise AuditError(message)


def read_json(path):
    try:
        return json.loads(path.read_bytes())
    except (OSError, json.JSONDecodeError) as error:
        raise AuditError(f"cannot read JSON {path}: {error}") from error


def digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def digest_file(path):
    try:
        return digest_bytes(path.read_bytes())
    except OSError as error:
        raise AuditError(f"cannot read {path}: {error}") from error


def finite_number(value, label):
    require(
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value),
        f"{label} must be a finite number",
    )
    return float(value)


def integer(value, label):
    require(isinstance(value, int) and not isinstance(value, bool), f"{label} must be an integer")
    return value


def close(left, right, tolerance=1e-8):
    return abs(float(left) - float(right)) <= tolerance


def episode(document):
    try:
        return document["evaluation"]["execution"]["episode"]
    except (KeyError, TypeError) as error:
        raise AuditError(f"capture has no evaluated episode: {error}") from error


def command_hash(actions):
    digest = hashlib.sha256()
    for index, item in enumerate(actions):
        tick = integer(item["physics_step"], f"actions[{index}].physics_step")
        command = item["command"]
        throttle = finite_number(command["throttle_frac"], f"actions[{index}].throttle_frac")
        attitude = finite_number(
            command["target_attitude_rad"], f"actions[{index}].target_attitude_rad"
        )
        digest.update(struct.pack("<Qdd", tick, throttle, attitude))
    return digest.hexdigest()


def gate_passes(observation):
    return (
        finite_number(observation["velocity_mps"]["y"], "observation.velocity_mps.y") < 0.0
        and 12.0 <= finite_number(
            observation["touchdown_clearance_m"], "observation.touchdown_clearance_m"
        ) <= 60.0
        and abs(finite_number(observation["target_dx_m"], "observation.target_dx_m")) <= 60.0
        and finite_number(
            observation["height_above_target_m"], "observation.height_above_target_m"
        ) > 8.0
    )


def first_eligible_tick(trace):
    """Scan the learned trace independently at 60-tick policy boundaries."""
    for row in trace:
        tick = integer(row["tick"], "trace.tick")
        if tick >= 60 and tick % 60 == 0 and gate_passes(row["obs"]):
            return tick
    return None


def trace_row_at(trace, tick):
    return next((row for row in trace if row["tick"] == tick), None)


def boundary_tick(document):
    try:
        boundary = document["handoff"]["boundary"]
    except (KeyError, TypeError) as error:
        raise AuditError(f"capture is missing handoff evidence: {error}") from error
    if boundary is None:
        return None
    try:
        return integer(
            boundary["observation"]["physics_step"],
            "handoff.boundary.observation.physics_step",
        )
    except (KeyError, TypeError) as error:
        raise AuditError(f"invalid handoff boundary observation: {error}") from error


def boundary_observation(document):
    boundary = document["handoff"]["boundary"]
    return None if boundary is None else boundary["observation"]


def compact_observation(observation):
    if observation is None:
        return None
    return {
        "physics_step": observation["physics_step"],
        "sim_time_s": observation["sim_time_s"],
        "position_m": observation["position_m"],
        "velocity_mps": observation["velocity_mps"],
        "attitude_rad": observation["attitude_rad"],
        "fuel_kg": observation["fuel_kg"],
        "target_dx_m": observation["target_dx_m"],
        "height_above_target_m": observation["height_above_target_m"],
        "touchdown_clearance_m": observation["touchdown_clearance_m"],
    }


def validate_boundary(document, label):
    """Validate the capture's branch against its own command and observation tapes."""
    tick = boundary_tick(document)
    if tick is None:
        return None

    trace = document["trace"]
    row = trace_row_at(trace, tick)
    require(row is not None, f"{label}: boundary tick {tick} is absent from trace")
    boundary = document["handoff"]["boundary"]
    observation = boundary["observation"]
    state = boundary["state"]
    require(row["obs"] == observation, f"{label}: boundary observation differs from trace")
    require(state["physics_step"] == tick, f"{label}: boundary state has wrong physics step")

    for field in (
        "sim_time_s",
        "position_m",
        "velocity_mps",
        "attitude_rad",
        "fuel_kg",
    ):
        require(
            state[field] == observation[field],
            f"{label}: boundary state {field} differs from its observation",
        )

    actions = episode(document)["run"]["actions"]
    prefix = [item for item in actions if item["physics_step"] < tick]
    require(
        boundary["prefix_command_sha256"] == command_hash(prefix),
        f"{label}: branch prefix command hash does not match saved actions",
    )
    if tick > 0:
        previous = next(
            (item for item in reversed(prefix) if item["physics_step"] == tick - 2),
            None,
        )
        require(previous is not None, f"{label}: boundary has no preceding control command")
        require(
            state["held_command"] == previous["command"],
            f"{label}: boundary held command differs from the preceding action",
        )
    return {
        "tick": tick,
        "prefix_action_count": len(prefix),
        "prefix_observation_count_inclusive": len(prefix) + 1,
        "prefix_command_sha256": boundary["prefix_command_sha256"],
        "boundary_observation_matches_trace": True,
        "boundary_state_matches_observation": True,
        "held_command_matches_previous_action": tick > 0,
    }


def validate_capture(document, arm, label):
    require(isinstance(document, dict), f"{label}: capture root must be an object")
    proof = document.get("proof")
    require(isinstance(proof, dict), f"{label}: missing proof record")
    expected_proof = {
        "integrity": True,
        "complete_replay": True,
        "reconstruction": True,
        "neutral_replays": [True, True, True],
    }
    require(proof == expected_proof, f"{label}: proof tuple is incomplete or false")

    evaluation = document.get("evaluation")
    require(isinstance(evaluation, dict), f"{label}: missing evaluation")
    require(evaluation.get("integrity_passed") is True, f"{label}: integrity check failed")
    replay = evaluation.get("replay", {})
    require(
        replay.get("physical_prefix_verified") is True
        and replay.get("complete_episode_verified") is True,
        f"{label}: complete replay verification failed",
    )

    evidence = evaluation.get("evidence_before", {})
    binary_sha256 = evidence.get("executable_sha256")
    require(
        isinstance(binary_sha256, str)
        and len(binary_sha256) == 64
        and all(char in "0123456789abcdef" for char in binary_sha256),
        f"{label}: missing executable SHA-256 evidence",
    )
    require(
        evidence == evaluation.get("evidence_after"),
        f"{label}: before/after provenance evidence differs",
    )

    ep = episode(document)
    require(ep.get("failure") is None, f"{label}: episode records a failure")
    require(
        ep.get("stop") in ("mission_terminal", "scenario_horizon_reached"),
        f"{label}: episode has an unaccepted stop reason {ep.get('stop')!r}",
    )
    final = ep.get("final_state")
    run = ep.get("run", {})
    manifest = run.get("manifest", {})
    require(isinstance(final, dict) and isinstance(manifest, dict), f"{label}: missing final manifest")
    for field in ("physical_outcome", "mission_outcome", "end_reason"):
        require(
            final.get(field) == manifest.get(field),
            f"{label}: final {field} disagrees with the run manifest",
        )
    require(
        close(final["sim_time_s"], manifest["sim_time_s"]),
        f"{label}: final time disagrees with the run manifest",
    )
    require(
        final["physics_step"] == manifest["physics_steps"],
        f"{label}: final physics step disagrees with the run manifest",
    )

    landed = (
        ep["stop"] == "mission_terminal"
        and final["physical_outcome"] == "landed_on_target"
        and final["mission_outcome"] == "success"
        and final["end_reason"] == "touchdown_on_target"
    )
    require(
        evaluation.get("verified_target_landing") is landed,
        f"{label}: verified target landing disagrees with the physical and mission outcomes",
    )

    trace = document.get("trace")
    actions = run.get("actions")
    updates = evaluation.get("execution", {}).get("controller_updates")
    require(isinstance(trace, list) and trace, f"{label}: trace is empty or missing")
    require(isinstance(actions, list) and isinstance(updates, list), f"{label}: command tape is missing")
    require(
        len(trace) == len(actions) == len(updates) == manifest.get("controller_updates"),
        f"{label}: trace, action and controller-update counts differ",
    )
    for index, (row, action, update) in enumerate(zip(trace, actions, updates, strict=True)):
        tick = 2 * index
        require(
            row.get("tick") == row.get("obs", {}).get("physics_step") == tick,
            f"{label}: trace cadence or observation tick differs at row {index}",
        )
        require(
            action.get("physics_step") == update.get("physics_step") == tick,
            f"{label}: action/update tick differs at row {index}",
        )
        require(
            row.get("command") == action.get("command") == update.get("frame", {}).get("command"),
            f"{label}: trace/action/update command differs at row {index}",
        )
        require(
            close(row["obs"]["sim_time_s"], action["sim_time_s"]),
            f"{label}: observation/action time differs at row {index}",
        )
    require(
        document.get("command_sha256") == command_hash(actions),
        f"{label}: full command SHA-256 does not match saved actions",
    )

    scenario = document.get("scenario")
    require(isinstance(scenario, dict), f"{label}: scenario is missing")
    initial_fuel = finite_number(
        scenario["vehicle"]["initial_fuel_kg"], f"{label}: scenario initial fuel"
    )
    final_fuel = finite_number(final["fuel_kg"], f"{label}: final fuel")
    summary = manifest.get("summary", {})
    fuel_used = finite_number(summary["fuel_used_kg"], f"{label}: fuel used")
    fuel_remaining = finite_number(summary["fuel_remaining_kg"], f"{label}: fuel remaining")
    require(close(initial_fuel - final_fuel, fuel_used), f"{label}: fuel used does not reconcile")
    require(close(final_fuel, fuel_remaining), f"{label}: fuel remaining does not reconcile")

    landing = summary.get("landing")
    center_error = None
    if isinstance(landing, dict) and landing.get("touchdown_center_offset_m") is not None:
        center_error = abs(
            finite_number(
                landing["touchdown_center_offset_m"], f"{label}: touchdown center offset"
            )
        )
    if landed:
        require(center_error is not None, f"{label}: verified landing has no center offset")

    handoff = document.get("handoff")
    require(isinstance(handoff, dict), f"{label}: missing handoff record")
    expected_arm = {"learned": "learner", "live": "terminal", "clock": "terminal"}.get(
        arm, arm
    )
    require(
        handoff.get("spec", {}).get("arm") == expected_arm,
        f"{label}: unexpected handoff arm",
    )
    boundary_audit = validate_boundary(document, label)
    return {
        "landed": landed,
        "physical_outcome": final["physical_outcome"],
        "mission_outcome": final["mission_outcome"],
        "end_reason": final["end_reason"],
        "stop": ep["stop"],
        "fuel_used_kg": fuel_used,
        "fuel_remaining_kg": fuel_remaining,
        "sim_time_s": finite_number(final["sim_time_s"], f"{label}: final time"),
        "absolute_center_error_m": center_error,
        "boundary_audit": boundary_audit,
        "binary_sha256": binary_sha256,
    }


def validate_handoff_spec(document, *, arm, branch_tick, live=False, label):
    spec = document["handoff"]["spec"]
    require(isinstance(spec, dict), f"{label}: invalid handoff spec")
    require(set(spec) <= {"branch_tick", "arm", "live"}, f"{label}: unexpected handoff spec fields")
    require(spec.get("arm") == arm, f"{label}: handoff spec arm is not {arm}")
    require(spec.get("branch_tick") == branch_tick, f"{label}: wrong handoff spec branch tick")
    require(spec.get("live", False) is live, f"{label}: wrong live handoff flag")
    actual = boundary_tick(document)
    if not live:
        if branch_tick is None:
            require(actual is None, f"{label}: learner unexpectedly switched")
        elif arm in ("native", "transfer"):
            require(actual == 0, f"{label}: transfer arm did not switch at tick zero")
        else:
            require(actual in (None, branch_tick), f"{label}: fixed arm switched at the wrong tick")
    return actual


def validate_receipt(run_root, capture_path, capture_sha256, actual_tick):
    path = capture_path.with_name("receipt.json")
    receipt = read_json(path)
    require(
        isinstance(receipt, dict) and set(receipt) == {"capture_sha256", "native_start_tick"},
        f"{path}: receipt must contain only capture_sha256 and native_start_tick",
    )
    require(
        receipt.get("capture_sha256") == capture_sha256,
        f"{path}: capture SHA-256 does not match the capture bytes",
    )
    require(
        receipt.get("native_start_tick") == actual_tick,
        f"{path}: native_start_tick does not match the observed branch",
    )
    return {
        "path": capture_path.relative_to(run_root).with_name("receipt.json").as_posix(),
        "sha256": digest_file(path),
    }


def validate_capture_inputs(document, capture_path, label):
    """Bind the raw handoff spec and scenario digest to the capture evidence."""
    evidence = document["evaluation"]["evidence_before"]
    input_files = evidence.get("input_files")
    require(isinstance(input_files, list), f"{label}: missing input-file provenance")
    handoff_rows = [
        item for item in input_files if Path(item.get("path", "")).name == "handoff.json"
    ]
    require(len(handoff_rows) == 1, f"{label}: expected one handoff input provenance row")
    handoff_path = capture_path.with_name("handoff.json")
    require(handoff_path.is_file(), f"{label}: saved handoff.json is missing")
    handoff_digest = digest_file(handoff_path)
    require(
        handoff_rows[0].get("sha256") == handoff_digest,
        f"{label}: handoff.json digest differs from captured provenance",
    )
    require(
        read_json(handoff_path) == document["handoff"]["spec"],
        f"{label}: saved handoff.json differs from captured handoff spec",
    )
    scenario_rows = [item for item in input_files if item is not handoff_rows[0]]
    require(len(scenario_rows) == 1, f"{label}: expected one scenario input provenance row")
    require(
        scenario_rows[0].get("sha256") == document.get("scenario_sha256"),
        f"{label}: scenario digest differs from captured input provenance",
    )
    return {
        "before_after_equal": True,
        "handoff_spec_matches_saved_input": True,
        "handoff_input_sha256": handoff_digest,
        "scenario_sha256_matches_input_provenance": True,
    }


def audit_prefix(reference, candidate, tick, label):
    ref_trace = reference["trace"]
    candidate_trace = candidate["trace"]
    ref_actions = episode(reference)["run"]["actions"]
    candidate_actions = episode(candidate)["run"]["actions"]
    if tick is None:
        require(candidate_trace == ref_trace, f"{label}: no-switch trace differs from learned")
        require(candidate_actions == ref_actions, f"{label}: no-switch commands differ from learned")
        require(episode(candidate) == episode(reference), f"{label}: no-switch episode differs from learned")
        return {
            "boundary_tick": None,
            "full_trace_matches_learned": True,
            "full_commands_match_learned": True,
            "boundary_observation_matches_learned": None,
        }

    ref_row = trace_row_at(ref_trace, tick)
    candidate_row = trace_row_at(candidate_trace, tick)
    require(ref_row is not None, f"{label}: learned trace has no row at branch tick {tick}")
    require(candidate_row is not None, f"{label}: arm trace has no row at branch tick {tick}")
    ref_prefix = [row for row in ref_trace if row["tick"] < tick]
    candidate_prefix = [row for row in candidate_trace if row["tick"] < tick]
    require(
        candidate_prefix == ref_prefix,
        f"{label}: trace prefix before branch differs from learned",
    )
    ref_action_prefix = [item for item in ref_actions if item["physics_step"] < tick]
    candidate_action_prefix = [item for item in candidate_actions if item["physics_step"] < tick]
    require(
        candidate_action_prefix == ref_action_prefix,
        f"{label}: command prefix before branch differs from learned",
    )
    require(
        candidate_row["obs"] == ref_row["obs"],
        f"{label}: branch observation differs from learned at tick {tick}",
    )
    return {
        "boundary_tick": tick,
        "prefix_action_count": len(ref_action_prefix),
        "prefix_observation_count_inclusive": len(ref_prefix) + 1,
        "prefix_commands_match_learned": True,
        "prefix_observations_match_learned": True,
        "boundary_observation_matches_learned": True,
        "prefix_command_sha256": command_hash(candidate_action_prefix),
    }


def canonical_physical_scenario(scenario):
    normalized = json.loads(json.dumps(scenario))
    mission = normalized.get("mission", {})
    mission.pop("transfer_route", None)
    return normalized


def load_case_manifest(path):
    raw = read_json(path)
    rows = raw if isinstance(raw, list) else raw.get("cases") if isinstance(raw, dict) else None
    require(isinstance(rows, list), f"{path}: expected a cases array")
    require(len(rows) == 80, f"manifest has {len(rows)} cases; expected 80")
    seen = set()
    normalized = []
    for index, row in enumerate(rows):
        require(isinstance(row, dict), f"manifest cases[{index}] must be an object")
        ident = row.get("id")
        family = row.get("family")
        shift = row.get("shift")
        require(isinstance(ident, str) and ident not in ("", ".", ".."), f"invalid case id at row {index}")
        require("/" not in ident and "\\" not in ident, f"case id is not a single path component: {ident!r}")
        require(ident not in seen, f"duplicate case id {ident!r}")
        seen.add(ident)
        require(family in CLOCK_TICKS, f"{ident}: unsupported family {family!r}")
        require(shift in ("nominal", "shifted"), f"{ident}: shift must be nominal or shifted")
        normalized.append({**row, "id": ident, "family": family, "shift": shift})
    require(
        Counter((row["family"], row["shift"]) for row in normalized)
        == Counter({(family, shift): 8 for family in CLOCK_TICKS for shift in ("nominal", "shifted")}),
        "manifest must contain eight nominal and eight shifted parents per family",
    )
    return normalized


def verify_run_seals(run_root, manifest_path, manifest_sha256, manifest_rows):
    seal_path = run_root / "input-seal.json"
    complete_path = run_root / "flight-complete.json"
    status = {"input_seal": None, "flight_complete": None, "pinned_binary_sha256": None}
    if seal_path.is_file():
        seal = read_json(seal_path)
        recorded_manifest = seal.get("manifest", {})
        require(
            recorded_manifest.get("sha256") == manifest_sha256,
            "input-seal.json manifest SHA-256 does not match --manifest",
        )
        binary_sha256 = seal.get("binary_sha256")
        require(
            isinstance(binary_sha256, str)
            and len(binary_sha256) == 64
            and all(char in "0123456789abcdef" for char in binary_sha256),
            "input-seal.json has no pinned binary SHA-256",
        )
        status["pinned_binary_sha256"] = binary_sha256
        require(seal.get("clock_ticks") == CLOCK_TICKS, "input-seal.json clock ticks differ from protocol")
        require(
            seal.get("physics_hz") == 120
            and seal.get("control_hz") == 60
            and seal.get("request_ticks") == 60,
            "input-seal.json cadence differs from protocol",
        )
        sealed_rows = seal.get("cases")
        require(isinstance(sealed_rows, list) and len(sealed_rows) == 80, "input-seal.json has no 80-case roster")
        sealed_identity = {
            row.get("id"): (row.get("family"), row.get("shift")) for row in sealed_rows
        }
        manifest_identity = {
            row["id"]: (row["family"], row["shift"]) for row in manifest_rows
        }
        require(sealed_identity == manifest_identity, "input-seal.json roster differs from --manifest")
        status["input_seal"] = {
            "path": seal_path.name,
            "sha256": digest_file(seal_path),
            "manifest_sha256_matches": True,
            "roster_matches": True,
        }
    if complete_path.is_file():
        complete = read_json(complete_path)
        require(complete.get("captures") == 800, "flight-complete.json does not seal 800 captures")
        if seal_path.is_file():
            require(
                complete.get("input_seal_sha256") == status["input_seal"]["sha256"],
                "flight-complete.json input-seal digest does not match",
            )
        status["flight_complete"] = {
            "path": complete_path.name,
            "sha256": digest_file(complete_path),
            "captures": complete["captures"],
        }
    return status


def distribution(values):
    values = [finite_number(value, "metric") for value in values if value is not None]
    return {
        "n": len(values),
        "mean": statistics.mean(values) if values else None,
        "median": statistics.median(values) if values else None,
    }


def source_key(unit, strategy):
    if strategy == "native":
        return (unit["id"], "native")
    if strategy == "guarded_clock":
        return (unit["id"], unit["seed"], unit["guarded_choice"])
    return (unit["id"], unit["seed"], strategy)


def strategy_outcome(unit, strategy):
    if strategy == "guarded_clock":
        return unit["outcomes"][unit["guarded_choice"]]
    return unit["outcomes"][strategy]


def strategy_summary(units, strategy):
    rows = units
    if strategy == "native":
        first_by_parent = {}
        for unit in units:
            first_by_parent.setdefault(unit["id"], unit)
        rows = list(first_by_parent.values())
    outcomes = [strategy_outcome(unit, strategy) for unit in rows]
    captures = {source_key(unit, strategy) for unit in units}
    return {
        "sample_n": len(outcomes),
        "source_capture_n": len(captures),
        "matched_seed_rows": len(units),
        "landings": sum(outcome["landed"] for outcome in outcomes),
        "non_landings": sum(not outcome["landed"] for outcome in outcomes),
        "landing_rate": (
            sum(outcome["landed"] for outcome in outcomes) / len(outcomes)
            if outcomes
            else None
        ),
        "metrics": {
            metric: distribution(outcome[metric] for outcome in outcomes)
            for metric in METRICS
        },
        "native_capture_reused_across_seed_rows": strategy == "native" and len(units) > len(outcomes),
    }


def paired_metric_block(candidate_values, baseline_values):
    require(len(candidate_values) == len(baseline_values), "paired metric rows differ in length")
    metrics = {}
    for metric in METRICS:
        pairs = [
            (after[metric], before[metric])
            for before, after in zip(baseline_values, candidate_values, strict=True)
            if after[metric] is not None and before[metric] is not None
        ]
        deltas = [candidate_value - baseline_value for candidate_value, baseline_value in pairs]
        metrics[metric] = {
            "paired_n": len(pairs),
            "candidate_mean": distribution(candidate for candidate, _ in pairs)["mean"],
            "baseline_mean": distribution(baseline for _, baseline in pairs)["mean"],
            "mean_delta_candidate_minus_baseline": statistics.mean(deltas) if deltas else None,
            "median_delta_candidate_minus_baseline": statistics.median(deltas) if deltas else None,
        }
    return {"paired_rows": len(candidate_values), "metrics": metrics}


def compare(units, candidate, baseline):
    candidate_values = [strategy_outcome(unit, candidate) for unit in units]
    baseline_values = [strategy_outcome(unit, baseline) for unit in units]
    recoveries = sum(
        (not before["landed"]) and after["landed"]
        for before, after in zip(baseline_values, candidate_values, strict=True)
    )
    regressions = sum(
        before["landed"] and (not after["landed"])
        for before, after in zip(baseline_values, candidate_values, strict=True)
    )
    shared = [
        (before, after)
        for before, after in zip(baseline_values, candidate_values, strict=True)
        if before["landed"] and after["landed"]
    ]
    metrics = {
        "all_pairs": paired_metric_block(candidate_values, baseline_values),
        "shared_verified_landings": paired_metric_block(
            [after for _, after in shared], [before for before, _ in shared]
        ),
    }
    result = {
        "candidate": candidate,
        "baseline": baseline,
        "delta_convention": "candidate minus baseline",
        "paired_seed_rows": len(units),
        "unique_parents": len({unit["id"] for unit in units}),
        "candidate_source_capture_n": len({source_key(unit, candidate) for unit in units}),
        "baseline_source_capture_n": len({source_key(unit, baseline) for unit in units}),
        "candidate_landings": sum(outcome["landed"] for outcome in candidate_values),
        "baseline_landings": sum(outcome["landed"] for outcome in baseline_values),
        "recoveries": recoveries,
        "regressions": regressions,
        "both_landed": len(shared),
        "metrics": metrics,
    }
    if (candidate, baseline) == ("live", "clock"):
        both_switched = [
            unit["clock_actual_tick"] - unit["live_actual_tick"]
            for unit in units
            if unit["clock_actual_tick"] is not None and unit["live_actual_tick"] is not None
        ]
        result["handoff_timing"] = {
            "both_switched": len(both_switched),
            "live_earlier": sum(delta > 0 for delta in both_switched),
            "clock_earlier": sum(delta < 0 for delta in both_switched),
            "same_tick": sum(delta == 0 for delta in both_switched),
            "clock_minus_live_tick": distribution(both_switched),
        }
    return result


def group_statistics(units):
    parent_ids = {unit["id"] for unit in units}
    return {
        "parents": len(parent_ids),
        "seed_pairs": len(units),
        "live_switches": sum(unit["live_actual_tick"] is not None for unit in units),
        "live_no_switches": sum(unit["live_actual_tick"] is None for unit in units),
        "live_expected_matches": sum(unit["live_expectation_matches"] for unit in units),
        "live_expected_mismatches": sum(not unit["live_expectation_matches"] for unit in units),
        "clock_switches": sum(unit["clock_actual_tick"] is not None for unit in units),
        "clock_no_switches": sum(unit["clock_actual_tick"] is None for unit in units),
        "clock_expected_switches": sum(unit["clock_expected_tick"] is not None for unit in units),
        "clock_expected_matches": sum(unit["clock_expectation_matches"] for unit in units),
        "clock_expected_mismatches": sum(not unit["clock_expectation_matches"] for unit in units),
        "guarded_clock_uses_clock": sum(unit["guarded_choice"] == "clock" for unit in units),
        "guarded_clock_falls_back_to_learned": sum(
            unit["guarded_choice"] == "learned" for unit in units
        ),
        "strategies": {
            strategy: strategy_summary(units, strategy) for strategy in STRATEGIES
        },
        "outcome_flips": {
            f"{candidate}_vs_{baseline}": {
                "recoveries": compare(units, candidate, baseline)["recoveries"],
                "regressions": compare(units, candidate, baseline)["regressions"],
            }
            for candidate, baseline in COMPARISONS
        },
    }


def build_groups(units):
    return {
        "whole": units,
        "nominal": [unit for unit in units if unit["shift"] == "nominal"],
        "shifted": [unit for unit in units if unit["shift"] == "shifted"],
        "families": {
            family: [unit for unit in units if unit["family"] == family]
            for family in CLOCK_TICKS
        },
        "seeds": {
            str(seed): [unit for unit in units if unit["seed"] == seed]
            for seed in SEEDS
        },
    }


def map_groups(groups, summarize):
    """Apply a row summarizer across flat and nested population dimensions."""
    result = {}
    for name, group in groups.items():
        if isinstance(group, dict):
            result[name] = {key: summarize(rows) for key, rows in group.items()}
        else:
            result[name] = summarize(group)
    return result


def audit(run_root, manifest_path):
    run_root = run_root.resolve(strict=True)
    manifest_path = manifest_path.resolve(strict=True)
    manifest_rows = load_case_manifest(manifest_path)
    manifest_sha256 = digest_file(manifest_path)
    results_root = run_root / "results"
    require(results_root.is_dir(), f"run directory has no results/: {run_root}")

    expected_paths = set()
    for row in manifest_rows:
        ident = row["id"]
        for seed in SEEDS:
            for arm in ("learned", "live", "clock"):
                expected_paths.add(f"{ident}/{seed}/{arm}/capture.json")
        expected_paths.add(f"{ident}/native/capture.json")
    actual_paths = {
        path.relative_to(results_root).as_posix()
        for path in results_root.rglob("capture.json")
        if path.is_file()
    }
    require(
        actual_paths == expected_paths,
        "capture matrix differs from 80 parents × (3 seeds × 3 arms + one native); "
        f"missing={sorted(expected_paths - actual_paths)[:8]}, "
        f"unexpected={sorted(actual_paths - expected_paths)[:8]}",
    )

    seals = verify_run_seals(run_root, manifest_path, manifest_sha256, manifest_rows)
    units = []
    parent_records = []
    binary_hashes = set()
    proof_counts = Counter()
    receipt_count = 0
    prefix_counts = Counter()

    for roster_row in manifest_rows:
        ident = roster_row["id"]
        family = roster_row["family"]
        shift = roster_row["shift"]
        clock_tick = CLOCK_TICKS[family]
        parent_docs = {}
        parent_info = {}

        for seed in SEEDS:
            seed_docs = {}
            seed_info = {}
            for arm in ("learned", "live", "clock"):
                path = results_root / ident / str(seed) / arm / "capture.json"
                relative = path.relative_to(run_root).as_posix()
                try:
                    raw = path.read_bytes()
                except OSError as error:
                    raise AuditError(f"cannot read {relative}: {error}") from error
                document = json.loads(raw)
                capture_sha256 = digest_bytes(raw)
                outcome = validate_capture(document, arm, relative)
                provenance = validate_capture_inputs(document, path, relative)
                binary_hashes.add(outcome["binary_sha256"])
                proof_counts["captures"] += 1
                proof_counts["integrity"] += 1
                proof_counts["complete_replay"] += 1
                proof_counts["reconstruction"] += 1
                proof_counts["neutral_replays"] += 3
                if outcome["landed"]:
                    proof_counts["verified_landings"] += 1
                actual_tick = validate_handoff_spec(
                    document,
                    arm=("learner" if arm == "learned" else "terminal"),
                    branch_tick=(None if arm in ("learned", "live") else clock_tick),
                    live=(arm == "live"),
                    label=relative,
                )
                receipt = validate_receipt(run_root, path, capture_sha256, actual_tick)
                receipt_count += 1
                seed_docs[arm] = document
                seed_info[arm] = {
                    "outcome": outcome,
                    "provenance": provenance,
                    "capture": {
                        "path": relative,
                        "sha256": capture_sha256,
                        "receipt": receipt,
                        "scenario_sha256": document["scenario_sha256"],
                        "command_sha256": document["command_sha256"],
                        "binary_sha256": outcome["binary_sha256"],
                        "proof": document["proof"],
                        "provenance": provenance,
                        "boundary_tick": actual_tick,
                        "boundary_observation": compact_observation(
                            boundary_observation(document)
                        ),
                    },
                }
            parent_docs[seed] = seed_docs
            parent_info[seed] = seed_info

        native_path = results_root / ident / "native" / "capture.json"
        native_relative = native_path.relative_to(run_root).as_posix()
        try:
            native_raw = native_path.read_bytes()
        except OSError as error:
            raise AuditError(f"cannot read {native_relative}: {error}") from error
        native_doc = json.loads(native_raw)
        native_sha256 = digest_bytes(native_raw)
        native_arm = "transfer" if family == "pad" else "terminal"
        native_outcome = validate_capture(native_doc, native_arm, native_relative)
        native_provenance = validate_capture_inputs(native_doc, native_path, native_relative)
        binary_hashes.add(native_outcome["binary_sha256"])
        proof_counts["captures"] += 1
        proof_counts["integrity"] += 1
        proof_counts["complete_replay"] += 1
        proof_counts["reconstruction"] += 1
        proof_counts["neutral_replays"] += 3
        if native_outcome["landed"]:
            proof_counts["verified_landings"] += 1
        native_actual_tick = validate_handoff_spec(
            native_doc,
            arm=native_arm,
            branch_tick=0,
            label=native_relative,
        )
        require(native_actual_tick == 0, f"{native_relative}: native arm did not switch at tick zero")
        native_receipt = validate_receipt(
            run_root, native_path, native_sha256, native_actual_tick
        )
        receipt_count += 1

        first_scenario = parent_docs[SEEDS[0]]["learned"]["scenario"]
        require(first_scenario.get("id") == ident, f"{ident}: capture scenario id differs from manifest")
        declared_scenario_sha256 = roster_row.get("sha256")
        for seed in SEEDS:
            learned = parent_docs[seed]["learned"]
            require(
                learned["scenario"] == first_scenario,
                f"{ident}/{seed}: learned physical parent differs across seeds",
            )
            if declared_scenario_sha256 is not None:
                require(
                    learned["scenario_sha256"] == declared_scenario_sha256,
                    f"{ident}/{seed}: learned scenario SHA-256 differs from manifest",
                )
        if first_scenario.get("metadata", {}).get("roster_family") is not None:
            require(
                first_scenario["metadata"]["roster_family"] == family,
                f"{ident}: scenario roster family differs from manifest",
            )
        for seed in SEEDS:
            learned = parent_docs[seed]["learned"]
            for arm in ("live", "clock"):
                require(
                    learned["scenario"] == parent_docs[seed][arm]["scenario"],
                    f"{ident}/{seed}/{arm}: scenario differs from learned parent",
                )
                require(
                    learned["scenario_sha256"] == parent_docs[seed][arm]["scenario_sha256"],
                    f"{ident}/{seed}/{arm}: scenario SHA-256 differs from learned parent",
                )
            require(
                canonical_physical_scenario(learned["scenario"])
                == canonical_physical_scenario(native_doc["scenario"]),
                f"{ident}: native scenario does not preserve the physical parent",
            )
            require(
                trace_row_at(learned["trace"], 0)["obs"]
                == trace_row_at(native_doc["trace"], 0)["obs"],
                f"{ident}/{seed}: native tick-zero observation differs from the parent",
            )
        if family != "pad":
            require(
                native_doc["scenario_sha256"]
                == parent_docs[SEEDS[0]]["learned"]["scenario_sha256"],
                f"{ident}: native scenario digest differs outside the declared pad transfer",
            )
            require(
                native_doc["scenario"] == first_scenario,
                f"{ident}: non-pad native scenario differs from its physical parent",
            )
        else:
            require(
                native_doc["scenario"].get("mission", {}).get("transfer_route") is not None,
                f"{ident}: pad native transfer scenario has no route",
            )

        per_seed_records = []
        parent_units = []
        for seed in SEEDS:
            docs = parent_docs[seed]
            infos = parent_info[seed]
            learned = docs["learned"]
            learned_trace = learned["trace"]
            expected_live_tick = first_eligible_tick(learned_trace)
            live_actual_tick = boundary_tick(docs["live"])
            expected_clock_row = trace_row_at(learned_trace, clock_tick)
            expected_clock_tick = clock_tick if expected_clock_row is not None else None
            clock_actual_tick = boundary_tick(docs["clock"])
            gate_at_clock = (
                gate_passes(expected_clock_row["obs"]) if expected_clock_row is not None else None
            )
            guarded_choice = "clock" if gate_at_clock is True else "learned"

            live_prefix = audit_prefix(
                learned,
                docs["live"],
                live_actual_tick,
                f"{ident}/{seed}/live",
            )
            prefix_counts["live"] += 1
            clock_prefix = audit_prefix(
                learned,
                docs["clock"],
                clock_actual_tick,
                f"{ident}/{seed}/clock",
            )
            prefix_counts["clock"] += 1
            native_prefix = audit_prefix(
                learned,
                native_doc,
                0,
                f"{ident}/{seed}/native",
            )
            prefix_counts["native"] += 1

            outcomes = {
                "learned": infos["learned"]["outcome"],
                "live": infos["live"]["outcome"],
                "clock": infos["clock"]["outcome"],
                "native": native_outcome,
            }
            unit = {
                "id": ident,
                "family": family,
                "shift": shift,
                "seed": seed,
                "outcomes": outcomes,
                "guarded_choice": guarded_choice,
                "expected_live_tick": expected_live_tick,
                "live_actual_tick": live_actual_tick,
                "live_expectation_matches": live_actual_tick == expected_live_tick,
                "clock_expected_tick": expected_clock_tick,
                "clock_actual_tick": clock_actual_tick,
                "clock_expectation_matches": clock_actual_tick == expected_clock_tick,
            }
            parent_units.append(unit)
            units.append(unit)

            per_seed_records.append(
                {
                    "seed": seed,
                    "clock_tick": clock_tick,
                    "expected_live_tick": expected_live_tick,
                    "actual_live_tick": live_actual_tick,
                    "live_expectation_matches": live_actual_tick == expected_live_tick,
                    "live_actual_gate_passes": (
                        gate_passes(boundary_observation(docs["live"]))
                        if live_actual_tick is not None
                        else None
                    ),
                    "live_boundary_observation": compact_observation(
                        boundary_observation(docs["live"])
                    ),
                    "live_prefix_audit": live_prefix,
                    "clock_expected_tick": expected_clock_tick,
                    "clock_actual_tick": clock_actual_tick,
                    "clock_expected_when_learned_ongoing": expected_clock_tick is not None,
                    "clock_expectation_matches": clock_actual_tick == expected_clock_tick,
                    "clock_gate_at_tick": gate_at_clock,
                    "clock_boundary_observation": compact_observation(
                        boundary_observation(docs["clock"])
                    ),
                    "clock_prefix_audit": clock_prefix,
                    "guarded_clock_choice": guarded_choice,
                    "native_boundary_tick": native_actual_tick,
                    "native_boundary_observation": compact_observation(
                        boundary_observation(native_doc)
                    ),
                    "native_prefix_audit": native_prefix,
                    "outcomes": {
                        strategy: {
                            key: strategy_outcome(unit, strategy)[key]
                            for key in (
                                "landed",
                                "physical_outcome",
                                "mission_outcome",
                                "end_reason",
                                "fuel_used_kg",
                                "fuel_remaining_kg",
                                "sim_time_s",
                                "absolute_center_error_m",
                            )
                        }
                        for strategy in STRATEGIES
                    },
                    "captures": {
                        **{
                            arm: infos[arm]["capture"]
                            for arm in ("learned", "live", "clock")
                        },
                        "native": {
                            "path": native_relative,
                            "sha256": native_sha256,
                            "receipt": native_receipt,
                            "scenario_sha256": native_doc["scenario_sha256"],
                            "command_sha256": native_doc["command_sha256"],
                            "binary_sha256": native_outcome["binary_sha256"],
                            "proof": native_doc["proof"],
                            "provenance": native_provenance,
                            "boundary_tick": native_actual_tick,
                        },
                    },
                    "comparisons": {
                        f"{candidate}_vs_{baseline}": compare(
                            [unit], candidate, baseline
                        )
                        for candidate, baseline in COMPARISONS
                    },
                }
            )

        parent_records.append(
            {
                "id": ident,
                "family": family,
                "shift": shift,
                "clock_tick": clock_tick,
                "metrics": {
                    strategy: strategy_summary(parent_units, strategy)
                    for strategy in STRATEGIES
                },
                "comparisons": {
                    f"{candidate}_vs_{baseline}": compare(
                        parent_units, candidate, baseline
                    )
                    for candidate, baseline in COMPARISONS
                },
                "seeds": per_seed_records,
            }
        )

    require(len(binary_hashes) == 1, f"captures use {len(binary_hashes)} different executable hashes")
    if seals["pinned_binary_sha256"] is not None:
        require(
            binary_hashes == {seals["pinned_binary_sha256"]},
            "capture executable SHA-256 differs from the input-seal pin",
        )
    require(receipt_count == 800, f"validated {receipt_count} capture receipts; expected 800")
    require(len(units) == 240, f"aggregated {len(units)} seed pairs; expected 240")
    groups = build_groups(units)
    counts = map_groups(groups, group_statistics)
    comparison_results = {
        f"{candidate}_vs_{baseline}": map_groups(
            groups, lambda group: compare(group, candidate, baseline)
        )
        for candidate, baseline in COMPARISONS
    }
    live_expected_matches = sum(unit["live_expectation_matches"] for unit in units)
    clock_expected_matches = sum(unit["clock_expectation_matches"] for unit in units)
    return {
        "schema": "live-handoff-results-v1",
        "input": {
            "run_directory": str(run_root),
            "manifest": str(manifest_path),
            "manifest_sha256": manifest_sha256,
            "expected_cases": 80,
            "expected_capture_count": 800,
            "capture_matrix": "80 parents × (3 seeds × learned/live/clock + one native)",
            "seeds": list(SEEDS),
            "clock_ticks": CLOCK_TICKS,
            "run_seals": seals,
        },
        "audit": {
            "complete": True,
            "parents": 80,
            "seed_pairs": 240,
            "captures": 800,
            "receipts": receipt_count,
            "unique_executable_sha256": next(iter(binary_hashes)),
            "acceptance_tuple": {
                "captures_with_integrity": proof_counts["integrity"],
                "captures_with_complete_replay": proof_counts["complete_replay"],
                "captures_with_reconstruction": proof_counts["reconstruction"],
                "neutral_replays_passed": proof_counts["neutral_replays"],
                "neutral_replays_expected": 800 * 3,
                "verified_target_landings": proof_counts["verified_landings"],
                "command_hashes_verified": proof_counts["captures"],
                "receipts_hash_matched": receipt_count,
            },
            "prefixes": {
                "live_arms_verified": prefix_counts["live"],
                "clock_arms_verified": prefix_counts["clock"],
                "native_parent_seed_prefixes_verified": prefix_counts["native"],
            },
            "boundary_expectations": {
                "live_expected_switches": sum(
                    unit["expected_live_tick"] is not None for unit in units
                ),
                "live_actual_switches": sum(
                    unit["live_actual_tick"] is not None for unit in units
                ),
                "live_matches": live_expected_matches,
                "live_mismatches": len(units) - live_expected_matches,
                "clock_expected_switches": sum(
                    unit["clock_expected_tick"] is not None for unit in units
                ),
                "clock_actual_switches": sum(
                    unit["clock_actual_tick"] is not None for unit in units
                ),
                "clock_matches": clock_expected_matches,
                "clock_mismatches": len(units) - clock_expected_matches,
                "native_switches_at_tick_zero": 80,
            },
        },
        "counts": counts,
        "comparisons": comparison_results,
        "parents": parent_records,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True, help="raw study output directory")
    parser.add_argument("--manifest", type=Path, required=True, help="sealed 80-case roster JSON")
    parser.add_argument("--output", type=Path, required=True, help="new JSON result path")
    args = parser.parse_args()
    try:
        result = audit(args.run, args.manifest)
        payload = json.dumps(result, indent=2, allow_nan=False) + "\n"
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(payload)
    except (AuditError, OSError, KeyError, TypeError, AssertionError, struct.error) as error:
        parser.exit(2, f"live_handoff_results: {error}\n")


if __name__ == "__main__":
    main()
