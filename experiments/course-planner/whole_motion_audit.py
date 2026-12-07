#!/usr/bin/env python3
"""Audit a native whole-motion flight against its scenario and decisions."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
from pathlib import Path
from typing import Any


DECISION_INTERVAL_PHYSICS_STEPS = 60
COMMAND_HZ = 60
IDLE_COMMAND = {"throttle_frac": 0.0, "target_attitude_rad": 0.0}


class AuditError(ValueError):
    """The captured evidence is absent, malformed, or internally inconsistent."""


def _fail(message: str) -> None:
    raise AuditError(message)


def _require(condition: bool, message: str) -> None:
    if not condition:
        _fail(message)


def _reject_constant(value: str) -> None:
    _fail(f"non-standard JSON numeric constant {value}")


def _read_json(path: Path) -> tuple[Any, bytes]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        _fail(f"cannot read {path}: {exc}")
    try:
        value = json.loads(raw, parse_constant=_reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, AuditError) as exc:
        _fail(f"invalid JSON in {path}: {exc}")
    return value, raw


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(f"{label} must be a JSON number")
    result = float(value)
    if not math.isfinite(result):
        _fail(f"{label} must be finite")
    return result


def _integer(value: Any, label: str, *, minimum: int = 0) -> int:
    if not _is_int(value) or value < minimum:
        _fail(f"{label} must be an integer >= {minimum}")
    return value


def _mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        _fail(f"{label} must be a JSON object")
    return value


def _sequence(value: Any, label: str) -> list[Any]:
    if not isinstance(value, list):
        _fail(f"{label} must be a JSON array")
    return value


def _same_json(left: Any, right: Any) -> bool:
    """JSON equality that does not confuse booleans with numeric 0 and 1."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return (
            left.keys() == right.keys()
            and all(_same_json(left[key], right[key]) for key in left)
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _same_json(a, b) for a, b in zip(left, right)
        )
    return left == right


def _normalize_scenario_defaults(scenario: Any, label: str) -> dict[str, Any]:
    """Apply ScenarioSpec's serde defaults before comparing serialized values."""
    result = json.loads(json.dumps(_mapping(scenario, label)))
    vehicle = _mapping(result.get("vehicle"), f"{label}.vehicle")
    vehicle.setdefault("min_throttle_frac", 0.0)

    mission = _mapping(result.get("mission"), f"{label}.mission")
    mission.setdefault("transfer_route", None)
    route = mission.get("transfer_route")
    if route is not None:
        route = _mapping(route, f"{label}.mission.transfer_route")
        route.setdefault("waypoints", [])
        waypoints = _sequence(route["waypoints"], f"{label}.mission.transfer_route.waypoints")
        for index, waypoint in enumerate(waypoints):
            waypoint = _mapping(waypoint, f"{label}.mission.transfer_route.waypoints[{index}]")
            waypoint.setdefault("handoff_tangent_unit", None)
            waypoint.setdefault("max_outbound_cross_speed_mps", None)
            waypoint.setdefault("min_vertical_speed_mps", None)
            waypoint.setdefault("max_vertical_speed_mps", None)
    return result


def _json_object(value: Any, label: str) -> dict[str, Any]:
    return _mapping(value, label)


def _near(actual: Any, expected: float, label: str, *, abs_tol: float = 1e-9) -> float:
    number = _number(actual, label)
    if not math.isclose(number, expected, rel_tol=1e-10, abs_tol=abs_tol):
        _fail(f"{label} differs: captured {number!r}, expected {expected!r}")
    return number


def _parse_request(value: Any, label: str) -> list[float] | None:
    if value is None:
        return None
    _require(isinstance(value, list) and len(value) == 2, f"{label} must be null or [vx, vy]")
    return [_number(value[0], f"{label}[0]"), _number(value[1], f"{label}[1]")]


def _request_equal(left: list[float] | None, right: list[float] | None) -> bool:
    return left is None and right is None or (
        left is not None and right is not None and left == right
    )


def _command(value: Any, label: str) -> dict[str, float]:
    command = _mapping(value, label)
    _require(
        set(command) == {"throttle_frac", "target_attitude_rad"},
        f"{label} must contain throttle_frac and target_attitude_rad only",
    )
    throttle = _number(command["throttle_frac"], f"{label}.throttle_frac")
    attitude = _number(command["target_attitude_rad"], f"{label}.target_attitude_rad")
    _require(0.0 <= throttle <= 1.0, f"{label}.throttle_frac is outside [0, 1]")
    _require(abs(attitude) <= math.pi, f"{label}.target_attitude_rad is outside [-pi, pi]")
    return {"throttle_frac": throttle, "target_attitude_rad": attitude}


def _digest_actions(actions: list[Any]) -> str:
    digest = hashlib.sha256()
    for index, item in enumerate(actions):
        action = _mapping(item, f"evaluation actions[{index}]")
        step = _integer(action.get("physics_step"), f"evaluation actions[{index}].physics_step")
        cmd = _command(action.get("command"), f"evaluation actions[{index}].command")
        digest.update(struct.pack("<Qdd", step, cmd["throttle_frac"], cmd["target_attitude_rad"]))
    return digest.hexdigest()


def _check_observation(
    row: dict[str, Any],
    scenario: dict[str, Any],
    target_pad: dict[str, Any],
    tick: int,
    physics_hz: int,
    label: str,
) -> dict[str, Any]:
    observation = _mapping(row.get("obs"), f"{label}.obs")
    required = {
        "sim_time_s", "physics_step", "position_m", "velocity_mps", "attitude_rad",
        "angular_rate_radps", "mass_kg", "fuel_kg", "gravity_mps2", "target_dx_m",
        "height_above_target_m", "target_surface_y_m", "target_pad_half_width_m",
        "touchdown_clearance_m", "min_hull_clearance_m",
    }
    _require(required <= observation.keys(), f"{label}.obs is missing native Observation fields")
    _require(
        _integer(observation["physics_step"], f"{label}.obs.physics_step") == tick,
        f"{label}.obs.physics_step differs from trace tick {tick}",
    )
    _near(observation["sim_time_s"], tick / physics_hz, f"{label}.obs.sim_time_s")
    position = _mapping(observation["position_m"], f"{label}.obs.position_m")
    velocity = _mapping(observation["velocity_mps"], f"{label}.obs.velocity_mps")
    x = _number(position.get("x"), f"{label}.obs.position_m.x")
    y = _number(position.get("y"), f"{label}.obs.position_m.y")
    _number(velocity.get("x"), f"{label}.obs.velocity_mps.x")
    _number(velocity.get("y"), f"{label}.obs.velocity_mps.y")
    for name in (
        "attitude_rad", "angular_rate_radps", "mass_kg", "fuel_kg", "gravity_mps2",
        "target_dx_m", "height_above_target_m", "target_surface_y_m",
        "target_pad_half_width_m", "touchdown_clearance_m", "min_hull_clearance_m",
    ):
        _number(observation[name], f"{label}.obs.{name}")

    scenario_world = _mapping(scenario.get("world"), "scenario.world")
    vehicle = _mapping(scenario.get("vehicle"), "scenario.vehicle")
    gravity = _number(scenario_world.get("gravity_mps2"), "scenario.world.gravity_mps2")
    dry_mass = _number(vehicle.get("dry_mass_kg"), "scenario.vehicle.dry_mass_kg")
    pad_x = _number(target_pad.get("center_x_m"), "target pad center_x_m")
    pad_y = _number(target_pad.get("surface_y_m"), "target pad surface_y_m")
    pad_half_width = _number(target_pad.get("width_m"), "target pad width_m") * 0.5
    fuel = _number(observation["fuel_kg"], f"{label}.obs.fuel_kg")
    _near(observation["mass_kg"], dry_mass + fuel, f"{label}.obs.mass_kg")
    _near(observation["gravity_mps2"], gravity, f"{label}.obs.gravity_mps2")
    _near(observation["target_dx_m"], pad_x - x, f"{label}.obs.target_dx_m")
    _near(observation["height_above_target_m"], y - pad_y, f"{label}.obs.height_above_target_m")
    _near(observation["target_surface_y_m"], pad_y, f"{label}.obs.target_surface_y_m")
    _near(observation["target_pad_half_width_m"], pad_half_width, f"{label}.obs.target_pad_half_width_m")
    return observation


def _maneuvers(trace: list[dict[str, Any]], interval: int, physics_hz: int, final_step: int) -> dict[str, Any]:
    segments: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    coast_sample_runs: list[dict[str, int | float]] = []
    request_changes: list[dict[str, Any]] = []
    thrust_samples = 0
    thrust_seen = False
    previous_throttle = 0.0
    previous_request: list[float] | None = None
    have_previous_request = False

    active_segment: dict[str, Any] | None = None
    active_key: tuple[Any, ...] | None = None
    active_coast_start: int | None = None
    active_coast_count = 0

    def finish_segment(end_physics_step: int) -> None:
        nonlocal active_segment
        if active_segment is not None:
            active_segment["end_physics_step"] = end_physics_step
            active_segment["duration_s"] = (end_physics_step - active_segment["start_tick"]) / physics_hz
            segments.append(active_segment)
            active_segment = None

    def finish_coast_run(end_physics_step: int) -> None:
        nonlocal active_coast_start, active_coast_count
        if active_coast_start is not None:
            coast_sample_runs.append(
                {
                    "start_tick": active_coast_start,
                    "end_physics_step": end_physics_step,
                    "samples": active_coast_count,
                    "duration_s": (end_physics_step - active_coast_start) / physics_hz,
                }
            )
            active_coast_start = None
            active_coast_count = 0

    for index, row in enumerate(trace):
        tick = row["tick"]
        request = row["_parsed_request"]
        command = row["_parsed_command"]
        throttle = command["throttle_frac"]
        owner = row["owner"]
        applied_steps = min(interval, max(0, final_step - tick))
        row_end = tick + applied_steps
        request_key = None if request is None else tuple(request)
        key = (owner, request_key, throttle > 0.0)

        if not have_previous_request or not _request_equal(previous_request, request):
            request_changes.append({"tick": tick, "request": request})
        previous_request = request
        have_previous_request = True

        if throttle > 0.0:
            thrust_samples += 1
            if previous_throttle == 0.0:
                events.append(
                    {
                        "kind": "thrust_started" if not thrust_seen else "thrust_resumed",
                        "tick": tick,
                        "request": request,
                        "throttle_frac": throttle,
                    }
                )
            thrust_seen = True
        elif previous_throttle > 0.0:
            events.append({"kind": "thrust_stopped", "tick": tick, "request": request})
        previous_throttle = throttle

        if throttle == 0.0:
            if active_coast_start is None:
                active_coast_start = tick
            active_coast_count += 1
        else:
            finish_coast_run(tick)

        if active_segment is None:
            active_key = key
            active_segment = {
                "kind": "coast" if request is None else ("tracker_thrust" if throttle > 0.0 else "tracker_coast"),
                "owner": owner,
                "request": request,
                "engine": "thrust" if throttle > 0.0 else "off",
                "start_tick": tick,
                "samples": 0,
                "throttle_min_frac": throttle,
                "throttle_max_frac": throttle,
            }
        elif key != active_key:
            finish_segment(tick)
            active_key = key
            active_segment = {
                "kind": "coast" if request is None else ("tracker_thrust" if throttle > 0.0 else "tracker_coast"),
                "owner": owner,
                "request": request,
                "engine": "thrust" if throttle > 0.0 else "off",
                "start_tick": tick,
                "samples": 0,
                "throttle_min_frac": throttle,
                "throttle_max_frac": throttle,
            }
        if active_segment is not None:
            active_segment["samples"] += 1
            active_segment["throttle_min_frac"] = min(active_segment["throttle_min_frac"], throttle)
            active_segment["throttle_max_frac"] = max(active_segment["throttle_max_frac"], throttle)

        if index == len(trace) - 1:
            finish_coast_run(row_end)
            finish_segment(row_end)

    return {
        "segments": segments,
        "events": events,
        "request_changes": request_changes,
        "consecutive_engine_off_runs": coast_sample_runs,
        "trace_samples": len(trace),
        "thrust_samples": thrust_samples,
        "engine_off_samples": len(trace) - thrust_samples,
    }


def audit(scenario_path: Path, capture_path: Path, decisions_path: Path) -> dict[str, Any]:
    source_scenario, scenario_bytes = _read_json(scenario_path)
    capture_value, _ = _read_json(capture_path)
    decisions_value, _ = _read_json(decisions_path)
    capture = _mapping(capture_value, "capture")
    _require(
        {"scenario", "evaluation", "trace", "proof", "command_sha256", "scenario_sha256"} <= capture.keys(),
        "capture is missing required whole-motion evidence fields",
    )

    raw_scenario_sha256 = hashlib.sha256(scenario_bytes).hexdigest()
    scenario_sha256 = capture["scenario_sha256"]
    _require(
        isinstance(scenario_sha256, str) and len(scenario_sha256) == 64
        and all(char in "0123456789abcdef" for char in scenario_sha256.lower()),
        "capture.scenario_sha256 must be a SHA-256 digest",
    )
    _require(scenario_sha256.lower() == raw_scenario_sha256, "scenario input byte digest differs from capture")

    normalized_source = _normalize_scenario_defaults(source_scenario, "input scenario")
    captured_scenario = _normalize_scenario_defaults(capture["scenario"], "capture.scenario")
    _require(_same_json(normalized_source, captured_scenario), "input scenario differs from capture.scenario")

    evaluation = _mapping(capture["evaluation"], "capture.evaluation")
    _require(evaluation.get("schema_version") == 1, "unsupported evaluation schema_version")
    evaluation_scenario = _normalize_scenario_defaults(evaluation.get("scenario"), "evaluation.scenario")
    _require(_same_json(captured_scenario, evaluation_scenario), "capture.scenario differs from evaluation.scenario")

    scenario = normalized_source
    sim = _mapping(scenario.get("sim"), "scenario.sim")
    physics_hz = _integer(sim.get("physics_hz"), "scenario.sim.physics_hz", minimum=1)
    controller_hz = _integer(sim.get("controller_hz"), "scenario.sim.controller_hz", minimum=1)
    _require(controller_hz == COMMAND_HZ, f"native command clock must be {COMMAND_HZ} Hz")
    _require(physics_hz % controller_hz == 0, "physics_hz must be divisible by controller_hz")
    interval = physics_hz // controller_hz

    mission = _mapping(scenario.get("mission"), "scenario.mission")
    goal = _mapping(mission.get("goal"), "scenario.mission.goal")
    target_id = goal.get("target_pad_id")
    _require(isinstance(target_id, str) and target_id, "scenario goal must identify target_pad_id")
    world = _mapping(scenario.get("world"), "scenario.world")
    pads = _sequence(world.get("landing_pads"), "scenario.world.landing_pads")
    target_pads = [
        _mapping(pad, f"scenario.world.landing_pads[{index}]")
        for index, pad in enumerate(pads)
        if isinstance(pad, dict) and pad.get("id") == target_id
    ]
    _require(len(target_pads) == 1, "scenario goal target pad is absent or ambiguous")
    target_pad = target_pads[0]

    proof = _mapping(capture["proof"], "capture.proof")
    required_proofs = {"integrity", "complete_replay", "reconstruction", "neutral_replays"}
    _require(required_proofs <= proof.keys(), "capture proof is missing required proof fields")
    for name in ("integrity", "complete_replay", "reconstruction"):
        _require(_is_bool(proof[name]), f"capture.proof.{name} must be boolean")
    neutral_replays = _sequence(proof["neutral_replays"], "capture.proof.neutral_replays")
    _require(len(neutral_replays) == 3 and all(_is_bool(value) for value in neutral_replays),
             "capture.proof.neutral_replays must contain exactly three booleans")

    before = _mapping(evaluation.get("evidence_before"), "evaluation.evidence_before")
    after = _mapping(evaluation.get("evidence_after"), "evaluation.evidence_after")
    descriptor_unchanged = evaluation.get("agent_descriptor_unchanged")
    integrity_passed = evaluation.get("integrity_passed")
    _require(_is_bool(descriptor_unchanged) and _is_bool(integrity_passed),
             "evaluation integrity dispositions must be booleans")
    computed_integrity = _same_json(before, after) and descriptor_unchanged
    _require(integrity_passed == computed_integrity, "evaluation integrity flag contradicts evidence snapshots")
    _require(proof["integrity"] == integrity_passed, "capture integrity proof contradicts evaluation")

    replay = _mapping(evaluation.get("replay"), "evaluation.replay")
    prefix_verified = replay.get("physical_prefix_verified")
    complete_replay = replay.get("complete_episode_verified")
    _require(_is_bool(prefix_verified) and _is_bool(complete_replay),
             "evaluation replay dispositions must be booleans")
    _require(not complete_replay or prefix_verified, "complete replay cannot pass when physical prefix replay fails")
    _require(proof["complete_replay"] == complete_replay,
             "capture complete-replay proof contradicts evaluation")

    execution = _mapping(evaluation.get("execution"), "evaluation.execution")
    episode = _mapping(execution.get("episode"), "evaluation.execution.episode")
    run = _mapping(episode.get("run"), "evaluation.execution.episode.run")
    manifest = _mapping(run.get("manifest"), "evaluation.execution.episode.run.manifest")
    final_state = _mapping(episode.get("final_state"), "evaluation.execution.episode.final_state")
    actions = _sequence(run.get("actions"), "evaluation.execution.episode.run.actions")
    updates = _sequence(execution.get("controller_updates"), "evaluation.execution.controller_updates")
    trace_source = _sequence(capture.get("trace"), "capture.trace")
    decisions = _sequence(decisions_value, "decisions input")

    final_step = _integer(final_state.get("physics_step"), "episode.final_state.physics_step")
    expected_steps = list(range(0, final_step, interval))
    _require(len(actions) == len(expected_steps), "action tape does not completely cover the terminal control prefix")
    _require(len(updates) == len(expected_steps), "native controller updates do not completely cover the terminal control prefix")
    _require(len(trace_source) == len(expected_steps), "trace does not completely cover the terminal control prefix")

    final_time = _near(final_state.get("sim_time_s"), final_step / physics_hz, "episode.final_state.sim_time_s")
    _near(manifest.get("sim_time_s"), final_time, "run.manifest.sim_time_s")
    _require(_integer(manifest.get("physics_hz"), "run.manifest.physics_hz", minimum=1) == physics_hz,
             "manifest physics_hz differs from scenario")
    _require(_integer(manifest.get("controller_hz"), "run.manifest.controller_hz", minimum=1) == controller_hz,
             "manifest controller_hz differs from scenario")
    _require(_integer(manifest.get("physics_steps"), "run.manifest.physics_steps") == final_step,
             "manifest physics_steps differs from final state")
    _require(_integer(manifest.get("controller_updates"), "run.manifest.controller_updates") == len(actions),
             "manifest controller_updates differs from action tape")
    _require(_integer(final_state.get("physics_step"), "episode.final_state.physics_step") == final_step,
             "final state clock is inconsistent")

    limits = _mapping(episode.get("limits"), "evaluation.execution.episode.limits")
    hard_end = math.ceil(_number(sim.get("max_time_s"), "scenario.sim.max_time_s") * physics_hz)
    coverage_end = math.ceil(hard_end / interval) * interval
    _require(_integer(limits.get("hard_end_physics_step"), "episode.limits.hard_end_physics_step") == hard_end,
             "native hard-end clock differs from scenario")
    _require(_integer(limits.get("command_coverage_end_physics_step"), "episode.limits.command_coverage_end_physics_step") == coverage_end,
             "native command-coverage clock differs from scenario")
    _require(episode.get("coverage_reached") is (final_step >= coverage_end),
             "episode coverage_reached flag contradicts final clock")
    _require(episode.get("hard_end_reached") is (final_step >= hard_end),
             "episode hard_end_reached flag contradicts final clock")

    samples_by_step: dict[int, dict[str, Any]] = {}
    for index, sample_value in enumerate(_sequence(run.get("samples"), "run.samples")):
        sample = _mapping(sample_value, f"run.samples[{index}]")
        sample_step = _integer(sample.get("physics_step"), f"run.samples[{index}].physics_step")
        _require(sample_step not in samples_by_step, f"duplicate captured sample at physics_step {sample_step}")
        samples_by_step[sample_step] = sample

    command_hash = capture.get("command_sha256")
    _require(isinstance(command_hash, str) and len(command_hash) == 64,
             "capture.command_sha256 must be a SHA-256 digest")
    actual_command_hash = _digest_actions(actions)
    _require(command_hash.lower() == actual_command_hash, "actual native command tape digest differs from capture")

    initial = _mapping(scenario.get("initial_state"), "scenario.initial_state")
    initial_position = _mapping(initial.get("position_m"), "scenario.initial_state.position_m")
    initial_velocity = _mapping(initial.get("velocity_mps"), "scenario.initial_state.velocity_mps")
    vehicle = _mapping(scenario.get("vehicle"), "scenario.vehicle")
    initial_fuel = _number(vehicle.get("initial_fuel_kg"), "scenario.vehicle.initial_fuel_kg")
    trace: list[dict[str, Any]] = []
    for index, (step, action_value, update_value, trace_value) in enumerate(
        zip(expected_steps, actions, updates, trace_source)
    ):
        action = _mapping(action_value, f"actions[{index}]")
        update = _mapping(update_value, f"controller_updates[{index}]")
        row = _mapping(trace_value, f"trace[{index}]")
        label = f"trace[{index}]"
        _require(_integer(action.get("physics_step"), f"{label}.action.physics_step") == step,
                 f"action clock has a gap or duplicate at index {index}")
        _near(action.get("sim_time_s"), step / physics_hz, f"{label}.action.sim_time_s")
        action_command = _command(action.get("command"), f"{label}.action.command")
        trace_tick = _integer(row.get("tick"), f"{label}.tick")
        _require(trace_tick == step, f"{label}.tick differs from native action clock")
        trace_command = _command(row.get("command"), f"{label}.command")
        _require(_same_json(trace_command, action_command), f"{label}.command differs from actual action")

        _require(_integer(update.get("physics_step"), f"{label}.update.physics_step") == step,
                 f"{label}.controller_update clock differs from action")
        _require(_integer(update.get("controller_update_index"), f"{label}.update.controller_update_index") == index,
                 f"{label}.controller_update_index is not contiguous")
        _near(update.get("sim_time_s"), step / physics_hz, f"{label}.update.sim_time_s")
        frame = _mapping(update.get("frame"), f"{label}.update.frame")
        frame_command = _command(frame.get("command"), f"{label}.update.frame.command")
        _require(_same_json(frame_command, action_command), f"{label}.controller update differs from actual action")

        request = _parse_request(row.get("request"), f"{label}.request")
        _require(row.get("owner") in ("coast", "tracker"), f"{label}.owner must be coast or tracker")
        _require(row.get("owner") == ("coast" if request is None else "tracker"),
                 f"{label}.owner disagrees with request ownership")
        for limited in ("geometry_limited", "fuel_limited"):
            _require(_is_bool(row.get(limited)), f"{label}.{limited} must be boolean")
            if request is None:
                _require(not row[limited], f"{label}.{limited} cannot apply to a coast request")
        if request is None:
            _require(_same_json(trace_command, IDLE_COMMAND), f"{label} coast request must issue upright idle command")

        observation = _check_observation(row, scenario, target_pad, step, physics_hz, label)
        if step == 0:
            _require(_near(observation["sim_time_s"], 0.0, f"{label}.obs.sim_time_s") == 0.0,
                     "initial observation clock must begin at zero")
            _require(_same_json(observation["position_m"], initial_position), "initial observation position differs from scenario")
            _require(_same_json(observation["velocity_mps"], initial_velocity), "initial observation velocity differs from scenario")
            _near(observation["attitude_rad"], _number(initial.get("attitude_rad"), "scenario.initial_state.attitude_rad"),
                  f"{label}.obs.attitude_rad")
            _near(observation["angular_rate_radps"], _number(initial.get("angular_rate_radps"), "scenario.initial_state.angular_rate_radps"),
                  f"{label}.obs.angular_rate_radps")
            _near(observation["fuel_kg"], initial_fuel, f"{label}.obs.fuel_kg")
        if step in samples_by_step:
            sample = samples_by_step[step]
            _require(_same_json(observation, sample.get("observation")),
                     f"{label}.obs differs from saved native sample")

        row["_parsed_request"] = request
        row["_parsed_command"] = trace_command
        row["_observation"] = observation
        trace.append(row)

    _require(bool(trace), "whole-motion capture has no native command rows")
    last_tick = trace[-1]["tick"]
    expected_decision_ticks = list(range(0, last_tick + 1, DECISION_INTERVAL_PHYSICS_STEPS))
    parsed_decisions: list[tuple[int, list[float] | None]] = []
    for index, decision_value in enumerate(decisions):
        decision = _mapping(decision_value, f"decisions[{index}]")
        tick = _integer(decision.get("tick"), f"decisions[{index}].tick")
        _require(set(decision) == {"tick", "request"}, f"decisions[{index}] must contain tick and request only")
        _require(tick % DECISION_INTERVAL_PHYSICS_STEPS == 0,
                 f"decisions[{index}].tick is not on the 60-physics-step decision clock")
        parsed_decisions.append((tick, _parse_request(decision.get("request"), f"decisions[{index}].request")))
    _require([tick for tick, _ in parsed_decisions] == expected_decision_ticks,
             "decision file does not completely cover the native decision clock")
    decision_map = {tick: request for tick, request in parsed_decisions}
    active_request: list[float] | None = None
    for row in trace:
        tick = row["tick"]
        if tick in decision_map:
            active_request = decision_map[tick]
        _require(_request_equal(row["_parsed_request"], active_request),
                 f"trace request at physics_step {tick} differs from held decision")

    terminal_step = final_step
    stop = episode.get("stop")
    end_reason = final_state.get("end_reason")
    failure = episode.get("failure")
    failure_is_none = failure is None
    terminal_clean = (
        failure_is_none
        and stop in ("mission_terminal", "scenario_horizon_reached")
        and end_reason != "running"
    )
    _require(stop in ("mission_terminal", "scenario_horizon_reached", "execution_invalid", "safety_rejected"),
             "episode has an unknown native stop disposition")
    if stop == "mission_terminal":
        _require(end_reason not in (None, "running", "max_time_reached"),
                 "mission_terminal stop disagrees with end_reason")
    if stop == "scenario_horizon_reached":
        _require(end_reason == "max_time_reached" and terminal_step >= hard_end,
                 "scenario-horizon stop disagrees with terminal state or clock")

    physical_outcome = manifest.get("physical_outcome")
    mission_outcome = manifest.get("mission_outcome")
    _require(final_state.get("physical_outcome") == physical_outcome,
             "manifest physical outcome differs from final state")
    _require(final_state.get("mission_outcome") == mission_outcome,
             "manifest mission outcome differs from final state")
    _require(final_state.get("end_reason") == end_reason,
             "final-state end reason differs from manifest")
    _require(_integer(manifest.get("physics_steps"), "run.manifest.physics_steps") == terminal_step,
             "manifest terminal step differs from final state")

    run_summary = _mapping(manifest.get("summary"), "run.manifest.summary")
    final_fuel = _number(final_state.get("fuel_kg"), "episode.final_state.fuel_kg")
    fuel_used = initial_fuel - final_fuel
    _require(fuel_used >= -1e-9, "terminal fuel exceeds scenario initial fuel")
    _near(run_summary.get("fuel_remaining_kg"), final_fuel, "run.summary.fuel_remaining_kg")
    _near(run_summary.get("fuel_used_kg"), fuel_used, "run.summary.fuel_used_kg")
    final_position = _mapping(final_state.get("position_m"), "episode.final_state.position_m")
    geometry = _mapping(vehicle.get("geometry"), "scenario.vehicle.geometry")
    # The native landing offset is the center of the two rotated touchdown feet,
    # which can differ from the vehicle's position.x when it is tilted.
    touchdown_base_offset = _number(geometry.get("touchdown_base_offset_m"),
                                    "scenario.vehicle.geometry.touchdown_base_offset_m")
    final_attitude = _number(final_state.get("attitude_rad"), "episode.final_state.attitude_rad")
    signed_center_error = (
        _number(final_position.get("x"), "episode.final_state.position_m.x")
        + touchdown_base_offset * math.sin(final_attitude)
        - _number(target_pad.get("center_x_m"), "target pad center_x_m")
    )
    landing_summary = run_summary.get("landing")
    if landing_summary is not None:
        landing_summary = _mapping(landing_summary, "run.summary.landing")
        _near(landing_summary.get("touchdown_center_offset_m"), signed_center_error,
              "run.summary.landing.touchdown_center_offset_m")
        _require(_is_bool(landing_summary.get("on_target")), "landing summary on_target must be boolean")
        if physical_outcome == "landed_on_target":
            _require(landing_summary["on_target"], "landed_on_target outcome has an off-target landing summary")
        elif physical_outcome == "landed_off_target":
            _require(not landing_summary["on_target"], "landed_off_target outcome has an on-target landing summary")
    elif physical_outcome in ("landed_on_target", "landed_off_target"):
        _fail("landed physical outcome is missing its native landing summary")

    native_verified = (
        integrity_passed
        and complete_replay
        and failure_is_none
        and stop == "mission_terminal"
        and physical_outcome == "landed_on_target"
        and mission_outcome == "success"
        and end_reason == "touchdown_on_target"
    )
    evaluation_verified = evaluation.get("verified_target_landing")
    _require(_is_bool(evaluation_verified), "evaluation.verified_target_landing must be boolean")
    _require(evaluation_verified == native_verified,
             "evaluation verified_target_landing contradicts physical, mission, integrity, or replay evidence")

    proof_complete = proof["integrity"] and proof["complete_replay"] and proof["reconstruction"] and all(neutral_replays)
    goal_is_landing = goal.get("kind") == "landing_on_pad"
    verified_landing = native_verified and goal_is_landing and proof_complete
    blockers: list[str] = []
    if not goal_is_landing:
        blockers.append("goal_is_not_landing_on_pad")
    if physical_outcome != "landed_on_target":
        blockers.append("physical_outcome_not_landed_on_target")
    if mission_outcome != "success":
        blockers.append("mission_outcome_not_success")
    if not terminal_clean:
        blockers.append("terminal_execution_not_clean")
    if not proof["integrity"]:
        blockers.append("integrity_not_proven")
    if not proof["complete_replay"]:
        blockers.append("complete_replay_not_proven")
    if not proof["reconstruction"]:
        blockers.append("reconstruction_not_proven")
    for index, passed in enumerate(neutral_replays, start=1):
        if not passed:
            blockers.append(f"neutral_replay_{index}_not_proven")

    maneuver_summary = _maneuvers(trace, interval, physics_hz, final_step)
    outcome = {
        "flight_time_s": final_time,
        "fuel_used_kg": fuel_used,
        "fuel_remaining_kg": final_fuel,
        "signed_center_error_m": signed_center_error,
        "absolute_center_error_m": abs(signed_center_error),
        "physical_outcome": physical_outcome,
        "mission_outcome": mission_outcome,
        "end_reason": end_reason,
    }

    return {
        "schema_version": "whole-motion-audit-v1",
        "scenario": {
            "id": scenario.get("id"),
            "goal": goal,
            "target_pad_id": target_id,
            "input_sha256": raw_scenario_sha256,
            "matches_capture": True,
        },
        "clock": {
            "physics_hz": physics_hz,
            "command_hz": controller_hz,
            "command_interval_physics_steps": interval,
            "decision_interval_physics_steps": DECISION_INTERVAL_PHYSICS_STEPS,
            "trace_rows": len(trace),
            "decision_rows": len(decisions),
            "terminal_physics_step": final_step,
            "contiguous_control_coverage": True,
            "contiguous_decision_coverage": True,
        },
        "evidence": {
            "command_sha256": {"recorded": command_hash, "computed": actual_command_hash, "matches": True},
            "trace_matches_native_actions": True,
            "decisions_match_held_requests": True,
            "replay_prefix_verified": prefix_verified,
        },
        "proof": {
            "integrity": proof["integrity"],
            "complete_replay": proof["complete_replay"],
            "reconstruction": proof["reconstruction"],
            "neutral_replays": neutral_replays,
            "complete": proof_complete,
        },
        "mission": {
            "physical_outcome": physical_outcome,
            "mission_outcome": mission_outcome,
            "stop": stop,
            "end_reason": end_reason,
            "terminal_clean": terminal_clean,
            "native_verified_target_landing": native_verified,
            "verified_landing": verified_landing,
        },
        "outcome": outcome,
        "maneuvers": maneuver_summary,
        "blockers": blockers,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", type=Path, help="source ScenarioSpec JSON")
    parser.add_argument("capture", type=Path, help="native whole-motion capture JSON")
    parser.add_argument("decisions", type=Path, help="list of {tick, request} JSON decisions")
    args = parser.parse_args(argv)
    summary = audit(args.scenario, args.capture, args.decisions)
    json.dump(summary, sys.stdout, sort_keys=True, separators=(",", ":"), allow_nan=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AuditError as exc:
        sys.stderr.write(f"whole-motion audit failed: {exc}\n")
        raise SystemExit(2)
