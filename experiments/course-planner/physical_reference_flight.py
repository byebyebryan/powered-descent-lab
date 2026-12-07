"""State and evidence interface for the simulator's independent height reference."""
import math
from numbers import Real
from pathlib import Path

from transfer_evidence import _fly_episode, _seal_episode

PROOF_SCHEMA = "physical-transfer-proof-v1"


def geometry(scenario):
    route = scenario["mission"]["transfer_route"]
    pads = {pad["id"]: pad for pad in scenario["world"]["landing_pads"]}
    source, target = pads[route["source_pad_id"]], pads[route["target_pad_id"]]
    return (target["center_x_m"] - source["center_x_m"],
            target["surface_y_m"] - source["surface_y_m"])


def height_m(value):
    if isinstance(value, bool) or not isinstance(value, Real) or not 30 <= value <= 320:
        raise ValueError("physical height must be a number between 30 and 320 metres")
    return float(value)


def _episode(native, scenario, decide, *, captured, input_files, allow_cargo=False):
    if not isinstance(allow_cargo, bool):
        raise ValueError("allow_cargo must be a bool")
    dx, elevation = geometry(scenario)
    direction = math.copysign(1, dx)
    previous = None

    def choose(status):
        nonlocal previous
        obs = status["observation"]
        if status["tick"] % 60 or (status["tick"] and status["phase"] != "boost"):
            raise ValueError("native policy decision outside its powered update window")
        state = {
            "distance_m": abs(dx), "elevation_m": elevation,
            "remaining_distance_m": direction * obs["target_dx_m"],
            "height_above_target_m": obs["height_above_target_m"],
            "along_velocity_mps": direction * obs["velocity_mps"]["x"],
            "vertical_velocity_mps": obs["velocity_mps"]["y"],
            "attitude_rad": direction * obs["attitude_rad"],
            "angular_rate_radps": direction * obs["angular_rate_radps"],
            "fuel_kg": obs["fuel_kg"], "elapsed_s": obs["sim_time_s"],
            "phase": status["phase"], "previous_target_m": previous,
        }
        previous = height_m(decide(state))
        return previous

    def check(outcome, transitions):
        rows = outcome["decisions"]
        if len(rows) != len(transitions):
            raise ValueError("native and requested decision counts differ")
        for row, transition in zip(rows, transitions):
            if (row["tick"] != transition["status"]["tick"] or
                    row["phase"] != transition["status"]["phase"] or
                    row["requested_height_m"] != transition["action"] or
                    not math.isclose(row["effective_apex_over_target_m"],
                                     transition["action"] + max(-elevation, 0), abs_tol=1e-10)):
                raise ValueError("native decision differs from the requested height or clock")

    def construct(raw, files):
        args = (raw, True, captured, files, True)
        if allow_cargo:
            return native.TransferExperiment(*(args + (allow_cargo,)))
        return native.TransferExperiment(*args)

    outcome, transitions, evaluation = _fly_episode(
        native, scenario, choose, captured=captured, input_files=input_files,
        construct=construct,
        validate_action=height_m, check_decisions=check,
        advance=lambda experiment, height: experiment.advance_absolute(height),
    )
    actions = [row["action"] for row in transitions]
    outcome.update(
        requests=len(actions),
        applied=int(bool(actions)) + sum(a != b for a, b in zip(actions, actions[1:])),
        work=outcome["physical_steps"] + outcome["boost_projection_steps"] + outcome["poly_work"],
    )
    return outcome, transitions, evaluation


def fly(native, scenario, decide, *, captured=False, allow_cargo=False):
    outcome, transitions, _ = _episode(
        native, scenario, decide, captured=captured, input_files=(),
        allow_cargo=allow_cargo)
    return outcome, transitions


def seal(native, scenario, make_decider, dest, *, input_files, allow_cargo=False):
    """Start a fresh decision policy for each independent reconstruction."""
    if not isinstance(allow_cargo, bool):
        raise ValueError("allow_cargo must be a bool")
    inputs = (*input_files, Path(__file__))

    def run(captured, files):
        return _episode(
            native, scenario, make_decider(), captured=captured, input_files=files,
            allow_cargo=allow_cargo)

    return _seal_episode(native, scenario, dest, inputs, run, PROOF_SCHEMA)
