"""Run one interactive whole-motion game flight and retain scored evidence.

The native host owns physics, actuation and replay.  This module supplies one
world-velocity request at each native half-second observation.  Unscored calls
use a private temporary directory; ``keep`` names an exclusive new directory
for the compressed native capture and its independent audit.
"""

from __future__ import annotations

import argparse
import copy
import gzip
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from typing import Any, Callable, Mapping


DECISION_INTERVAL_PHYSICS_STEPS = 60
MAX_ABS_REQUESTED_VELOCITY_MPS = 65.0
FROZEN_AUDIT_SHA256 = "5ddcfbc32f9569e5ec42fae858be7deb19c07b262ddd3ad5c7fa0ed322ea85a6"
FROZEN_AUDIT = Path(
    "/home/bryan/code/powered-descent-lab/outputs/course-planner/"
    "whole-flight-motion.x2rUyGGb/source/accepted-audit.py"
)
LOCAL_AUDIT = Path(__file__).with_name("whole_motion_audit.py")

Request = list[float] | None
Chooser = Callable[[dict[str, Any]], Request]


class FlightError(RuntimeError):
    """The native run or its evidence did not satisfy the flight contract."""


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON numeric constant {value}")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _loads_strict(data: str | bytes, label: str) -> Any:
    try:
        return json.loads(
            data,
            parse_constant=_reject_constant,
            object_pairs_hook=_unique_object,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise FlightError(f"invalid {label}: {exc}") from exc


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n").encode()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _request(value: Any, label: str) -> Request:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"{label} must be null or a two-element list [vx, vy]")
    result: list[float] = []
    for index, component in enumerate(value):
        if isinstance(component, bool) or not isinstance(component, (int, float)):
            raise ValueError(f"{label}[{index}] must be a finite number")
        number = float(component)
        if not math.isfinite(number) or abs(number) > MAX_ABS_REQUESTED_VELOCITY_MPS:
            raise ValueError(
                f"{label}[{index}] must be finite and within ±"
                f"{MAX_ABS_REQUESTED_VELOCITY_MPS} m/s"
            )
        result.append(number)
    return result


def _validate_overrides(override: Mapping[int, Any] | None) -> dict[int, Request]:
    if override is None:
        return {}
    if not isinstance(override, Mapping):
        raise ValueError("override must map physics ticks to requests")
    checked: dict[int, Request] = {}
    for tick, request in override.items():
        if isinstance(tick, bool) or not isinstance(tick, int) or tick < 0:
            raise ValueError("override ticks must be non-negative integer physics ticks")
        if tick % DECISION_INTERVAL_PHYSICS_STEPS:
            raise ValueError(f"override tick {tick} is off the 60-step decision cadence")
        checked[tick] = _request(request, f"override[{tick}]")
    return checked


def _save_new(path: Path, content: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(content)


def _read_capture(path: Path) -> dict[str, Any]:
    try:
        value = _loads_strict(path.read_bytes(), "native capture JSON")
    except OSError as exc:
        raise FlightError(f"cannot read native capture {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise FlightError("native capture root must be an object")
    return value


def _field(value: Any, path: str) -> Any:
    current = value
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            raise FlightError(f"native capture is missing {path}")
        current = current[part]
    return current


def _finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FlightError(f"{label} must be a JSON number")
    number = float(value)
    if not math.isfinite(number):
        raise FlightError(f"{label} must be finite")
    return number


def _integer(value: Any, label: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise FlightError(f"{label} must be an integer >= {minimum}")
    return value


def _same_json(left: Any, right: Any) -> bool:
    """JSON equality that does not treat booleans as numeric zero or one."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _same_json(left[key], right[key]) for key in left
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _same_json(a, b) for a, b in zip(left, right)
        )
    return left == right


def _normalized_scenario(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise FlightError(f"{label} must be a scenario object")
    result = copy.deepcopy(value)
    vehicle = result.get("vehicle")
    mission = result.get("mission")
    if not isinstance(vehicle, dict) or not isinstance(mission, dict):
        raise FlightError(f"{label} must contain vehicle and mission objects")
    vehicle.setdefault("min_throttle_frac", 0.0)
    mission.setdefault("transfer_route", None)
    route = mission.get("transfer_route")
    if route is not None:
        if not isinstance(route, dict):
            raise FlightError(f"{label}.mission.transfer_route must be an object or null")
        route.setdefault("waypoints", [])
        waypoints = route.get("waypoints")
        if not isinstance(waypoints, list):
            raise FlightError(f"{label}.mission.transfer_route.waypoints must be an array")
        for waypoint in waypoints:
            if not isinstance(waypoint, dict):
                raise FlightError(f"{label} contains a non-object transfer waypoint")
            waypoint.setdefault("handoff_tangent_unit", None)
            waypoint.setdefault("max_outbound_cross_speed_mps", None)
            waypoint.setdefault("min_vertical_speed_mps", None)
            waypoint.setdefault("max_vertical_speed_mps", None)
    return result


def _command_digest(actions: list[Any]) -> str:
    digest = hashlib.sha256()
    for index, action in enumerate(actions):
        if not isinstance(action, dict):
            raise FlightError(f"native action {index} must be an object")
        step = action.get("physics_step")
        if isinstance(step, bool) or not isinstance(step, int) or step < 0:
            raise FlightError(f"native action {index} has an invalid physics_step")
        command = action.get("command")
        if not isinstance(command, dict):
            raise FlightError(f"native action {index} has no command object")
        throttle = _finite(command.get("throttle_frac"), f"action[{index}].throttle_frac")
        attitude = _finite(command.get("target_attitude_rad"), f"action[{index}].target_attitude_rad")
        digest.update(struct.pack("<Qdd", step, throttle, attitude))
    return digest.hexdigest()


def _native_metrics(
    scenario: dict[str, Any],
    capture: dict[str, Any],
    observations: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, int]]:
    for key in ("scenario", "evaluation", "trace", "proof", "command_sha256", "scenario_sha256"):
        if key not in capture:
            raise FlightError(f"native capture is missing {key}")

    evaluation = capture["evaluation"]
    if not isinstance(evaluation, dict):
        raise FlightError("native evaluation must be an object")
    source_scenario = _normalized_scenario(scenario, "input scenario")
    if not _same_json(_normalized_scenario(capture["scenario"], "capture scenario"), source_scenario):
        raise FlightError("native capture scenario differs from the supplied scenario")
    if not _same_json(_normalized_scenario(evaluation.get("scenario"), "evaluation scenario"), source_scenario):
        raise FlightError("native evaluation scenario differs from the supplied scenario")
    execution = _field(evaluation, "execution")
    episode = _field(execution, "episode")
    run = _field(episode, "run")
    manifest = _field(run, "manifest")
    final_state = _field(episode, "final_state")
    actions = run.get("actions")
    updates = execution.get("controller_updates")
    trace = capture.get("trace")
    proof = capture.get("proof")
    if not all(isinstance(value, list) for value in (actions, updates, trace, observations, decisions)):
        raise FlightError("native actions, updates, trace, observations and decisions must be arrays")
    if not trace or len(actions) != len(trace) or len(updates) != len(trace):
        raise FlightError("native action, update and trace lengths do not agree")

    sim = scenario.get("sim")
    if not isinstance(sim, dict):
        raise FlightError("scenario.sim must be an object")
    physics_hz = _integer(sim.get("physics_hz"), "scenario.sim.physics_hz", minimum=1)
    controller_hz = _integer(sim.get("controller_hz"), "scenario.sim.controller_hz", minimum=1)
    if physics_hz != 120 or controller_hz != 60:
        raise FlightError("whole-motion bridge requires the frozen 120/60 Hz host contract")

    expected_tick = 0
    for index, (row, action, update) in enumerate(zip(trace, actions, updates)):
        if not all(isinstance(value, dict) for value in (row, action, update)):
            raise FlightError(f"native trace row {index} is not an object")
        tick = expected_tick
        expected_tick += physics_hz // controller_hz
        _integer(row.get("tick"), f"trace[{index}].tick")
        _integer(action.get("physics_step"), f"actions[{index}].physics_step")
        _integer(update.get("physics_step"), f"updates[{index}].physics_step")
        if row.get("tick") != tick or action.get("physics_step") != tick or update.get("physics_step") != tick:
            raise FlightError(f"native trace/action/update clock mismatch at row {index}")
        observation = row.get("obs")
        if not isinstance(observation, dict):
            raise FlightError(f"native trace observation is not an object at row {index}")
        _integer(observation.get("physics_step"), f"trace[{index}].obs.physics_step")
        if observation.get("physics_step") != tick:
            raise FlightError(f"native trace observation clock mismatch at row {index}")
        if _integer(update.get("controller_update_index"), f"updates[{index}].controller_update_index") != index:
            raise FlightError(f"native controller update index is not contiguous at row {index}")
        for label, record in (("action", action), ("update", update), ("observation", observation)):
            if not math.isclose(
                _finite(record.get("sim_time_s"), f"trace[{index}].{label}.sim_time_s"),
                tick / physics_hz,
                rel_tol=1e-10,
                abs_tol=1e-9,
            ):
                raise FlightError(f"native {label} time differs from physics clock at row {index}")
        if not _same_json(row.get("command"), action.get("command")):
            raise FlightError(f"native trace command differs from action at row {index}")
        frame = update.get("frame")
        if not isinstance(frame, dict) or not _same_json(frame.get("command"), action.get("command")):
            raise FlightError(f"native controller update differs from action at row {index}")

    last_trace_tick = trace[-1]["tick"]
    final_step = _integer(final_state.get("physics_step"), "final_state.physics_step", minimum=1)
    if final_step not in (last_trace_tick + 1, last_trace_tick + physics_hz // controller_hz):
        raise FlightError("native trace does not cover the complete terminal control prefix")
    if manifest.get("physics_steps") != final_step:
        raise FlightError("native manifest physics_steps differs from final state")
    if not math.isclose(
        _finite(final_state.get("sim_time_s"), "final_state.sim_time_s"),
        final_step / physics_hz,
        rel_tol=1e-10,
        abs_tol=1e-9,
    ):
        raise FlightError("native final time differs from its physics clock")
    expected_decision_ticks = list(range(0, last_trace_tick + 1, DECISION_INTERVAL_PHYSICS_STEPS))
    if len(observations) != len(expected_decision_ticks) or len(decisions) != len(expected_decision_ticks):
        raise FlightError("live observation/decision count differs from native decision clock")
    actual_by_tick: dict[int, Request] = {}
    for index, tick in enumerate(expected_decision_ticks):
        obs = observations[index]
        decision = decisions[index]
        if obs.get("physics_step") != tick or decision.get("tick") != tick:
            raise FlightError(f"live protocol is missing decision boundary {tick}")
        row_index = tick // (physics_hz // controller_hz)
        if not _same_json(obs, trace[row_index]["obs"]):
            raise FlightError(f"streamed observation differs from native trace at tick {tick}")
        actual_by_tick[tick] = _request(decision.get("request"), f"decision[{index}].request")
    for row in trace:
        tick = row["tick"]
        decision_tick = (tick // DECISION_INTERVAL_PHYSICS_STEPS) * DECISION_INTERVAL_PHYSICS_STEPS
        if row.get("owner") not in ("coast", "tracker"):
            raise FlightError(f"native trace row at {tick} has an unknown request owner")
        if not isinstance(row.get("geometry_limited"), bool) or not isinstance(row.get("fuel_limited"), bool):
            raise FlightError(f"native trace exposure flags are malformed at tick {tick}")
        if row["owner"] != ("coast" if actual_by_tick[decision_tick] is None else "tracker"):
            raise FlightError(f"native request owner disagrees with held decision at tick {tick}")
        if not _same_json(row.get("request"), actual_by_tick[decision_tick]):
            raise FlightError(f"held request differs from decision tape at native tick {tick}")

    recorded_hash = capture["command_sha256"]
    computed_hash = _command_digest(actions)
    if not isinstance(recorded_hash, str) or recorded_hash.lower() != computed_hash:
        raise FlightError("native command_sha256 does not match the captured actuator tape")

    if not isinstance(proof, dict):
        raise FlightError("native proof must be an object")
    neutral = proof.get("neutral_replays")
    if not (
        proof.get("integrity") is True
        and proof.get("complete_replay") is True
        and proof.get("reconstruction") is True
        and isinstance(neutral, list)
        and len(neutral) == 3
        and all(item is True for item in neutral)
    ):
        raise FlightError("native integrity, replay, reconstruction and three neutral replay proofs are required")

    failure = episode.get("failure")
    stop = episode.get("stop")
    end_reason = final_state.get("end_reason")
    if failure is not None:
        raise FlightError(f"native execution failed before a clean game stop: {failure}")
    if stop not in ("mission_terminal", "scenario_horizon_reached"):
        raise FlightError(f"native episode did not reach a clean mission/horizon stop: {stop!r}/{end_reason!r}")
    if stop == "mission_terminal" and end_reason in (None, "running", "max_time_reached"):
        raise FlightError("native mission-terminal stop has a non-terminal end reason")
    max_time = _finite(sim.get("max_time_s"), "scenario.sim.max_time_s")
    hard_end = math.ceil(max_time * physics_hz)
    if stop == "scenario_horizon_reached" and (end_reason != "max_time_reached" or final_step < hard_end):
        raise FlightError("native horizon stop disagrees with final clock or end reason")

    physical = manifest.get("physical_outcome")
    mission = manifest.get("mission_outcome")
    if final_state.get("physical_outcome") != physical or final_state.get("mission_outcome") != mission:
        raise FlightError("native final state and run manifest outcomes disagree")
    if final_state.get("end_reason") != end_reason:
        raise FlightError("native final state end reason is inconsistent")

    world = scenario.get("world")
    vehicle = scenario.get("vehicle")
    mission_spec = scenario.get("mission")
    if not isinstance(world, dict) or not isinstance(vehicle, dict) or not isinstance(mission_spec, dict):
        raise FlightError("scenario world, vehicle and mission must be objects")
    goal = mission_spec.get("goal")
    if not isinstance(goal, dict):
        raise FlightError("scenario mission goal must be an object")
    target_id = goal.get("target_pad_id")
    pads = world.get("landing_pads")
    if not isinstance(pads, list):
        raise FlightError("scenario landing_pads must be an array")
    targets = [pad for pad in pads if isinstance(pad, dict) and pad.get("id") == target_id]
    if len(targets) != 1:
        raise FlightError("scenario target pad is absent or ambiguous")
    target = targets[0]
    center_x = _finite(target.get("center_x_m"), "target.center_x_m")
    surface_y = _finite(target.get("surface_y_m"), "target.surface_y_m")
    goal_half_width = _finite(target.get("width_m"), "target.width_m") / 2.0

    position = final_state.get("position_m")
    velocity = final_state.get("velocity_mps")
    if not isinstance(position, dict) or not isinstance(velocity, dict):
        raise FlightError("native final position and velocity must be objects")
    end_x = _finite(position.get("x"), "final_state.position_m.x")
    end_y = _finite(position.get("y"), "final_state.position_m.y")
    end_vx = _finite(velocity.get("x"), "final_state.velocity_mps.x")
    end_vy = _finite(velocity.get("y"), "final_state.velocity_mps.y")
    end_angle = _finite(final_state.get("attitude_rad"), "final_state.attitude_rad")
    geometry = vehicle.get("geometry")
    if not isinstance(geometry, dict):
        raise FlightError("scenario vehicle.geometry must be an object")
    base_offset = _finite(geometry.get("touchdown_base_offset_m"), "geometry.touchdown_base_offset_m")
    half_span = _finite(geometry.get("touchdown_half_span_m"), "geometry.touchdown_half_span_m")
    high_foot = end_y - base_offset * math.cos(end_angle) + half_span * abs(math.sin(end_angle)) - surface_y

    landed = physical in ("landed_on_target", "landed_off_target")
    signed_error: float | None = None
    if landed:
        signed_error = end_x + base_offset * math.sin(end_angle) - center_x
        summary = _field(run, "manifest.summary")
        landing = summary.get("landing") if isinstance(summary, dict) else None
        if not isinstance(landing, dict):
            raise FlightError("landed native outcome is missing its landing summary")
        recorded_error = _finite(landing.get("touchdown_center_offset_m"), "landing.touchdown_center_offset_m")
        if not math.isclose(signed_error, recorded_error, rel_tol=1e-10, abs_tol=1e-9):
            raise FlightError("computed landing-center error differs from native landing summary")

    native_verified = (
        evaluation.get("integrity_passed") is True
        and _field(evaluation, "replay.complete_episode_verified") is True
        and physical == "landed_on_target"
        and mission == "success"
        and stop == "mission_terminal"
        and end_reason == "touchdown_on_target"
    )
    if evaluation.get("verified_target_landing") is not native_verified:
        raise FlightError("native verified_target_landing flag contradicts outcome and evidence")
    if not (
        _field(evaluation, "replay.physical_prefix_verified") is True
        and evaluation.get("integrity_passed") is True
    ):
        raise FlightError("native evaluation integrity/replay disposition is incomplete")
    verified = native_verified and goal.get("kind") == "landing_on_pad"

    final_time = _finite(final_state.get("sim_time_s"), "final_state.sim_time_s")
    initial_fuel = _finite(vehicle.get("initial_fuel_kg"), "vehicle.initial_fuel_kg")
    final_fuel = _finite(final_state.get("fuel_kg"), "final_state.fuel_kg")
    fuel_used = initial_fuel - final_fuel
    if fuel_used < -1e-9:
        raise FlightError("native final fuel exceeds scenario initial fuel")
    native_summary = manifest.get("summary")
    if not isinstance(native_summary, dict) or not math.isclose(
        _finite(native_summary.get("fuel_used_kg"), "manifest.summary.fuel_used_kg"),
        fuel_used,
        rel_tol=1e-10,
        abs_tol=1e-9,
    ):
        raise FlightError("native fuel summary does not match final state")

    metrics = {
        "verified": verified,
        "physical": physical,
        "mission": mission,
        "stop": stop,
        "time": final_time,
        "fuel": max(0.0, fuel_used),
        "fuel_remaining": final_fuel,
        # Keep center precision in the scored-success slot only for verified
        # target touchdowns.  Other landed outcomes retain signed_error as a
        # separate geometry diagnostic.
        "error": abs(signed_error) if verified and signed_error is not None else None,
        "signed_error": signed_error,
        "end_dx": center_x - end_x,
        "end_vx": end_vx,
        "end_vy": end_vy,
        "end_angle": end_angle,
        "high_foot": high_foot,
        "goal_half_width": goal_half_width,
        "target_pad_id": target_id,
        "end_reason": end_reason,
        "final_physics_step": final_state.get("physics_step"),
        "proof_complete": True,
        "clean_stop": True,
    }
    exposure = {
        "coast_rows": sum(row.get("owner") == "coast" for row in trace),
        "tracker_rows": sum(row.get("owner") == "tracker" for row in trace),
        "geometry_limited_rows": sum(row.get("geometry_limited") is True for row in trace),
        "fuel_limited_rows": sum(row.get("fuel_limited") is True for row in trace),
    }
    return metrics, exposure


def _audit_program() -> Path:
    for candidate in (FROZEN_AUDIT, LOCAL_AUDIT):
        try:
            if candidate.is_file() and _sha256(candidate) == FROZEN_AUDIT_SHA256:
                return candidate.resolve()
        except OSError:
            continue
    raise FlightError("no available independent audit matches the frozen accepted-audit SHA-256")


def _run_independent_audit(scenario: Path, capture: Path, decisions: Path) -> tuple[dict[str, Any], bytes]:
    audit_program = _audit_program()
    completed = subprocess.run(
        [sys.executable, str(audit_program), str(scenario), str(capture), str(decisions)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise FlightError(f"independent native audit failed ({completed.returncode}): {detail}")
    value = _loads_strict(completed.stdout, "independent audit JSON")
    if not isinstance(value, dict):
        raise FlightError("independent audit output must be an object")
    if not (
        _field(value, "proof.complete") is True
        and _field(value, "mission.terminal_clean") is True
    ):
        raise FlightError("independent audit did not confirm complete proof and a clean game stop")
    return value, completed.stdout


def _compress_capture(raw_capture: Path, destination: Path) -> None:
    with raw_capture.open("rb") as source, destination.open("xb") as raw_output:
        with gzip.GzipFile(
            filename="",
            mode="wb",
            compresslevel=1,
            fileobj=raw_output,
            mtime=0,
        ) as compressed:
            shutil.copyfileobj(source, compressed, length=1024 * 1024)


def _prepare_keep_path(keep: Path | None) -> Path | None:
    if keep is None:
        return None
    target = Path(keep).expanduser()
    if not target.name or target.name in (".", ".."):
        raise ValueError("keep must name a new output directory")
    parent = target.parent.resolve(strict=True)
    destination = parent / target.name
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"keep destination already exists: {destination}")
    return destination


def _run_process(binary: Path, scenario: Path, capture_path: Path, choose: Chooser,
                 overrides: dict[int, Request]) -> tuple[list[dict[str, Any]], list[Request], list[Request]]:
    observations: list[dict[str, Any]] = []
    intended: list[Request] = []
    requests: list[Request] = []
    ended = False
    stderr_path = capture_path.parent / "stderr.log"
    try:
        with stderr_path.open("xb") as stderr, subprocess.Popen(
            [str(binary), str(scenario), str(capture_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
            encoding="utf-8",
            errors="strict",
            bufsize=1,
        ) as process:
            assert process.stdin is not None and process.stdout is not None
            try:
                for line_number, line in enumerate(process.stdout, start=1):
                    message = _loads_strict(line, f"native protocol line {line_number}")
                    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
                        raise FlightError(f"native protocol line {line_number} is not a typed event")
                    if ended:
                        raise FlightError("native host emitted data after its end event")
                    if message["type"] == "end":
                        if set(message) != {"type"}:
                            raise FlightError("native end event contains unexpected fields")
                        ended = True
                        continue
                    if message["type"] != "observe" or set(message) != {"type", "observation"}:
                        raise FlightError(f"unexpected native event on line {line_number}")
                    observation = message["observation"]
                    if not isinstance(observation, dict):
                        raise FlightError("native observation must be an object")
                    tick = _integer(observation.get("physics_step"), "native observation.physics_step")
                    expected_tick = DECISION_INTERVAL_PHYSICS_STEPS * len(observations)
                    if tick != expected_tick:
                        raise FlightError(f"native decision tick {tick!r} differs from expected {expected_tick}")
                    native_observation = copy.deepcopy(observation)
                    # Always call the policy exactly once, including at overridden ticks.
                    chosen = _request(choose(observation), f"choose({tick})")
                    actual = overrides.get(tick, chosen)
                    observations.append(native_observation)
                    intended.append(chosen)
                    requests.append(copy.deepcopy(actual))
                    process.stdin.write(json.dumps(actual, allow_nan=False, separators=(",", ":")) + "\n")
                    process.stdin.flush()
                process.stdin.close()
                return_code = process.wait()
            except BaseException:
                process.kill()
                process.wait()
                raise
    except OSError as exc:
        raise FlightError(f"could not run native whole-motion host: {exc}") from exc
    try:
        detail = stderr_path.read_text(errors="replace").strip()
    except OSError:
        detail = ""
    if not ended:
        raise FlightError(f"native host exited without an end event: {detail or 'no stderr details'}")
    if return_code != 0:
        raise FlightError(f"native host exited {return_code}: {detail}")
    if not capture_path.is_file() or capture_path.is_symlink():
        raise FlightError("native host ended without a regular capture file")
    return observations, intended, requests


def fly(
    binary: Path,
    scenario: Path,
    choose: Chooser,
    *,
    keep: Path | None = None,
    override: dict[int, Request] | None = None,
) -> dict[str, Any]:
    """Run a native flight; retain evidence only when ``keep`` names a new dir.

    ``choose`` is called once for each native decision-boundary observation.
    Overrides are applied afterward and keyed by physics step.  A clean game
    crash or horizon timeout is a valid measured outcome; incomplete native
    proof or an unclean execution stop raises :class:`FlightError`.
    """
    if not callable(choose):
        raise TypeError("choose must be callable")
    binary_arg = Path(binary).expanduser()
    scenario_arg = Path(scenario).expanduser()
    if binary_arg.is_symlink() or scenario_arg.is_symlink():
        raise ValueError("binary and scenario must not be symlinks")
    binary_path = binary_arg.resolve(strict=True)
    scenario_path = scenario_arg.resolve(strict=True)
    if not binary_path.is_file():
        raise ValueError("binary must be a regular non-symlink file")
    if not scenario_path.is_file():
        raise ValueError("scenario must be a regular non-symlink file")
    keep_path = _prepare_keep_path(keep)
    checked_overrides = _validate_overrides(override)
    binary_sha = _sha256(binary_path)
    scenario_sha = _sha256(scenario_path)

    with tempfile.TemporaryDirectory(prefix="mixed-motion-flight-") as temporary:
        scratch = Path(temporary)
        raw_capture = scratch / "capture.json"
        observations, intended, requests = _run_process(
            binary_path, scenario_path, raw_capture, choose, checked_overrides
        )
        capture = _read_capture(raw_capture)
        if _sha256(binary_path) != binary_sha or _sha256(scenario_path) != scenario_sha:
            raise FlightError("frozen game binary or scenario changed during the native run")
        if capture.get("scenario_sha256") != scenario_sha:
            raise FlightError("native capture scenario digest differs from the supplied scenario bytes")

        decision_ticks = [obs["physics_step"] for obs in observations]
        decisions = [
            {"tick": tick, "request": request}
            for tick, request in zip(decision_ticks, requests)
        ]
        metrics, exposure = _native_metrics(
            _loads_strict(scenario_path.read_bytes(), "scenario JSON"),
            capture,
            observations,
            decisions,
        )
        command_sha = capture["command_sha256"]
        reached_ticks = set(decision_ticks)
        index_by_tick = {tick: index for index, tick in enumerate(decision_ticks)}
        applied_overrides = [
            {"tick": tick, "intended": intended[index_by_tick[tick]], "request": request}
            for tick, request in sorted(checked_overrides.items())
            if tick in reached_ticks
        ]
        unreached_overrides = [
            {"tick": tick, "request": request}
            for tick, request in sorted(checked_overrides.items())
            if tick not in reached_ticks
        ]

        result = {
            "observations": observations,
            "requests": requests,
            "intended": intended,
            "metrics": metrics,
            "command_sha256": command_sha,
            "overrides_applied": applied_overrides,
            "unreached_overrides": unreached_overrides,
        }

        if keep_path is not None:
            audit_decisions = scratch / "decisions.json"
            _save_new(audit_decisions, _json_bytes(decisions))
            audit, audit_bytes = _run_independent_audit(scenario_path, raw_capture, audit_decisions)
            if audit["mission"]["verified_landing"] is not metrics["verified"]:
                raise FlightError("independent audit and native outcome metrics disagree on verified landing")
            if audit["outcome"]["physical_outcome"] != metrics["physical"]:
                raise FlightError("independent audit and native physical outcome disagree")
            if audit["outcome"]["mission_outcome"] != metrics["mission"]:
                raise FlightError("independent audit and native mission outcome disagree")

            # The output directory is created only after protocol, native evidence,
            # and the independent raw-capture audit have all passed.
            keep_path.mkdir(mode=0o700, parents=False, exist_ok=False)
            _compress_capture(raw_capture, keep_path / "capture.json.gz")
            _save_new(keep_path / "decisions.json", _json_bytes(decisions))
            _save_new(keep_path / "audit.json", audit_bytes)
            summary = {
                "schema_version": "mixed-motion-flight-summary-v1",
                "scenario_sha256": scenario_sha,
                "binary_sha256": binary_sha,
                "command_sha256": command_sha,
                "decision_count": len(decisions),
                "trace_rows": len(capture["trace"]),
                "metrics": metrics,
                "exposure": exposure,
                "overrides_applied": applied_overrides,
                "unreached_overrides": unreached_overrides,
                "capture_compression": "gzip-level-1-mtime-0",
            }
            _save_new(keep_path / "summary.json", _json_bytes(summary))
            result["kept"] = str(keep_path)
        return result


def _scripted_request(observation: dict[str, Any]) -> Request:
    """Delegate only the CLI smoke policy to the accepted inspectable pilot."""
    try:
        from whole_motion_pilot import desired_motion
    except ImportError as exc:  # pragma: no cover - only a broken checkout
        raise FlightError(f"cannot load the retained scripted pilot: {exc}") from exc
    return desired_motion(observation)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("scenario", type=Path)
    parser.add_argument(
        "new_capture",
        type=Path,
        metavar="NEW_CAPTURE.json",
        help="exclusive new output directory containing capture.json.gz, decisions.json, audit.json and summary.json",
    )
    parser.add_argument("--coast", action="store_true", help="request null engine-off coast at every decision")
    args = parser.parse_args(argv)
    choose: Chooser = (lambda _observation: None) if args.coast else _scripted_request
    result = fly(args.binary, args.scenario, choose, keep=args.new_capture)
    print(json.dumps({
        "kept": result["kept"],
        "metrics": result["metrics"],
        "command_sha256": result["command_sha256"],
        "decision_count": len(result["requests"]),
        "unreached_overrides": result["unreached_overrides"],
    }, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (FlightError, ValueError, OSError) as exc:
        sys.stderr.write(f"mixed_motion_flight: {exc}\n")
        raise SystemExit(2)
