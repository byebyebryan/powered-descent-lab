"""Flat native-transfer scenario construction and proof-bound flight helpers.

The level scenario follows ``signed_route_arc_transfer_v1`` at seed 0 with the
maintained empty vehicle.  The native resolver anchors the target pad at x=0,
places the source at x=-radius, uses a 15% route-domain terrain margin (at
least 160 m), and starts at rest at the source touchdown base.  Its matrix has
only source-left-to-target-right selectors; ``mirror=True`` reflects that
physical case about the target pad and records the corresponding 180 degree
route.  Custom radii remain physical extensions of the same flat family.
"""

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import math
from numbers import Real
from pathlib import Path
import tarfile


_TEMPLATE_RELATIVE = Path("fixtures/scenarios/flat_terminal_descent.json")
_FAMILY = "signed_route_arc_transfer_v1"
_ENTRY = "transfer_guidance_radius_tiers_empty"
_LEGAL_MULTIPLIERS = (0.75, 1.0, 1.25)


def _repo_root():
    # This also works in the frozen capture, where the module is copied to
    # source/experiments/course-planner and the fixture is copied to source.
    return Path(__file__).resolve().parents[2]


def _template_path():
    path = _repo_root() / _TEMPLATE_RELATIVE
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError(f"canonical transfer scenario template is missing: {path}")
    return path.resolve(strict=True)


def _json_bytes(value):
    return (json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _reject_json_constant(token):
    raise ValueError(f"non-finite JSON token {token}")


def _decode_json(value, label):
    if isinstance(value, (dict, list)):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = json.loads(value, parse_constant=_reject_json_constant)
        except (json.JSONDecodeError, ValueError) as error:
            raise ValueError(f"{label} is not valid finite JSON") from error
    else:
        raise ValueError(f"{label} must be a JSON string or object")
    try:
        json.dumps(parsed, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label} contains a non-JSON or non-finite value") from error
    return parsed


def _sha256_bytes(data):
    return sha256(data).hexdigest()


def _sha256_file(path):
    return _sha256_bytes(path.read_bytes())


def _token_number(value):
    token = repr(float(value))
    return token.replace("-", "m").replace(".", "p").replace("+", "")


def scenario_for(distance_m, mirror=False):
    """Build a seed-0, empty, level transfer with signed horizontal distance.

    Positive distances reproduce the native resolver's ``r00`` geometry:
    source at ``-distance_m`` and target at zero.  Negative distances reverse
    the horizontal axis.  ``mirror`` reflects either geometry around the
    target pad.  The returned scenario always has a proper target-pad landing
    goal, a full-fuel vehicle, and a 90 s deadline.
    """
    if isinstance(distance_m, bool) or not isinstance(distance_m, Real):
        raise ValueError("distance_m must be a finite nonzero real number")
    distance_m = float(distance_m)
    if not math.isfinite(distance_m) or distance_m == 0.0:
        raise ValueError("distance_m must be a finite nonzero real number")
    if not isinstance(mirror, bool):
        raise ValueError("mirror must be a bool")

    template_path = _template_path()
    scenario = json.loads(template_path.read_text(encoding="utf-8"))
    if not isinstance(scenario, dict):
        raise ValueError("canonical transfer scenario template must be an object")

    target_id = scenario["mission"]["goal"]["target_pad_id"]
    base_target = next(
        (pad for pad in scenario["world"]["landing_pads"] if pad["id"] == target_id), None
    )
    if base_target is None:
        raise ValueError("canonical scenario template has no mission target pad")
    vehicle = scenario["vehicle"]
    if vehicle["initial_fuel_kg"] != vehicle["max_fuel_kg"]:
        raise ValueError("canonical empty vehicle is no longer configured at full fuel")

    effective_distance = -distance_m if mirror else distance_m
    separation = abs(effective_distance)
    width = float(base_target["width_m"])
    if separation <= width:
        raise ValueError("source and target pads overlap at this horizontal distance")
    target_x = 0.0
    source_x = -effective_distance
    surface_y = float(base_target["surface_y_m"])
    margin = max(separation * 0.15, 160.0)
    half_width = width / 2.0

    source_pad = {
        "id": "pad_source",
        "center_x_m": source_x,
        "surface_y_m": surface_y,
        "width_m": width,
    }
    target_pad = {
        "id": target_id,
        "center_x_m": target_x,
        "surface_y_m": surface_y,
        "width_m": width,
    }
    source_left, source_right = source_x - half_width, source_x + half_width
    target_left, target_right = target_x - half_width, target_x + half_width
    if source_x < target_x:
        terrain_points = [
            {"x": source_x - margin, "y": surface_y},
            {"x": source_left, "y": surface_y},
            {"x": source_right, "y": surface_y},
            {"x": target_left, "y": surface_y},
            {"x": target_right, "y": surface_y},
            {"x": target_x + margin, "y": surface_y},
        ]
        route_angle_deg, route_angle = 0.0, "r00"
    else:
        # Reflection reverses the resolver's source-to-target point order.
        # Heightfield points are sorted by x, while pad and route identities
        # continue to show the source on the right and target on the left.
        terrain_points = [
            {"x": target_x - margin, "y": surface_y},
            {"x": target_left, "y": surface_y},
            {"x": target_right, "y": surface_y},
            {"x": source_left, "y": surface_y},
            {"x": source_right, "y": surface_y},
            {"x": source_x + margin, "y": surface_y},
        ]
        route_angle_deg, route_angle = 180.0, "r180"
    if any(not math.isfinite(point[axis]) for point in terrain_points for axis in ("x", "y")):
        raise ValueError("distance_m produces non-finite terrain coordinates")

    tier_by_distance = {400.0: "short", 800.0: "nominal", 1200.0: "long"}
    radius_tier = tier_by_distance.get(separation, "custom")
    radius_token = radius_tier if radius_tier != "custom" else f"custom_{_token_number(separation)}"
    run_id = f"{_ENTRY}__{route_angle}__{radius_token}__seed_00__current"
    scenario.update(
        id=run_id,
        name=(
            f"{scenario['name']} [{_FAMILY} empty {route_angle} "
            f"{radius_tier} seed 0 current]"
        ),
        description=(
            f"{scenario['description']} (transfer_matrix {_FAMILY} empty "
            f"{route_angle} {radius_tier} seed 0 lane current)"
        ),
        seed=0,
    )
    scenario["sim"]["max_time_s"] = max(float(scenario["sim"]["max_time_s"]), 90.0)
    scenario["world"]["gravity_mps2"] = 9.81
    scenario["world"]["terrain"] = {"kind": "heightfield", "points_m": terrain_points}
    scenario["world"]["landing_pads"] = [source_pad, target_pad]
    scenario["initial_state"] = {
        "position_m": {
            "x": source_x,
            "y": surface_y + float(vehicle["geometry"]["touchdown_base_offset_m"]),
        },
        "velocity_mps": {"x": 0.0, "y": 0.0},
        "attitude_rad": 0.0,
        "angular_rate_radps": 0.0,
    }
    scenario["mission"] = {
        "transfer_route": {
            "source_pad_id": source_pad["id"],
            "target_pad_id": target_pad["id"],
            "route_angle_deg": route_angle_deg,
            "route_radius_m": separation,
            "waypoints": [],
        },
        "goal": {"kind": "landing_on_pad", "target_pad_id": target_pad["id"]},
    }

    scenario["tags"] = list(
        dict.fromkeys(
            [
                *scenario.get("tags", []),
                "transfer_guidance",
                "clean",
                "empty",
                "radius_tier_sweep",
                "reference",
            ]
        )
    )
    metadata = scenario.setdefault("metadata", {})
    metadata.update(
        {
            "family": _ENTRY,
            "family_entry_id": _ENTRY,
            "resolved_seed": "0",
            "mission": "transfer_guidance",
            "arrival_family": _FAMILY,
            "route_family": _FAMILY,
            "condition_set": "clean",
            "vehicle_variant": "empty",
            "expectation_tier": "reference",
            "arc_point": route_angle,
            "velocity_band": radius_tier,
            "route_angle": route_angle,
            "radius_tier": radius_tier,
            "lane_id": "current",
            "evaluation_goal": "landing_on_pad",
            "route_mode": "direct",
            "waypoint_profile": "direct",
            "resolved.route_radius_nominal_m": f"{separation:.6f}",
            "resolved.route_radius_pct": "0.000000",
            "resolved.route_radius_jitter_m": "0.000000",
            "resolved.seed_variation": "none",
            "resolved.source_pad_id": source_pad["id"],
            "resolved.target_pad_id": target_pad["id"],
            "resolved.route_angle_deg": f"{route_angle_deg:.6f}",
            "resolved.route_radius_m": f"{separation:.6f}",
            "source_distance_m": f"{effective_distance:.6f}",
            "template_scenario": _TEMPLATE_RELATIVE.as_posix(),
        }
    )
    return scenario


def _native_identity(native):
    identity_json = getattr(native, "source_identity_json", None)
    if not callable(identity_json):
        raise ValueError("native module does not expose source_identity_json()")
    identity = _decode_json(identity_json(), "native source identity")
    if not isinstance(identity, dict) or not isinstance(identity.get("source_files"), list):
        raise ValueError("native source identity has no source_files list")
    for item in identity["source_files"]:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise ValueError("native source identity contains an invalid source file")
        if not isinstance(item.get("sha256"), str) or len(item["sha256"]) != 64:
            raise ValueError("native source identity contains an invalid source hash")
    return identity


def _input_hashes(native, input_files):
    paths = set()

    def add(path_value):
        path = Path(path_value).expanduser()
        if path.is_symlink():
            raise ValueError(f"declared input must not be a symlink: {path}")
        resolved = path.resolve(strict=True)
        if not resolved.is_file():
            raise ValueError(f"declared input is not a regular file: {resolved}")
        paths.add(resolved)

    for path in input_files:
        add(path)
    add(Path(__file__).resolve(strict=True))
    add(_template_path())

    module_path = getattr(native, "__file__", None)
    if module_path:
        add(module_path)
    identity = _native_identity(native)
    for item in identity["source_files"]:
        add(item["path"])

    hashes = {str(path): _sha256_file(path) for path in sorted(paths, key=str)}
    for item in identity["source_files"]:
        if hashes.get(str(Path(item["path"]).resolve(strict=True))) != item["sha256"]:
            raise ValueError(f"native source identity drift at {item['path']}")
    return hashes, identity


def _validate_status(status, label):
    if not isinstance(status, dict):
        raise ValueError(f"{label} must be an object")
    if not isinstance(status.get("done"), bool):
        raise ValueError(f"{label} has no boolean done flag")
    tick = status.get("tick")
    if isinstance(tick, bool) or not isinstance(tick, int) or tick < 0:
        raise ValueError(f"{label} has an invalid physics tick")
    if not isinstance(status.get("observation"), dict):
        raise ValueError(f"{label} has no observation object")
    if not isinstance(status.get("phase"), str):
        raise ValueError(f"{label} has no phase string")
    _json_bytes(status)
    return status


def _legal_multiplier(value):
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError("policy must return one legal numeric multiplier")
    multiplier = float(value)
    if not math.isfinite(multiplier) or multiplier not in _LEGAL_MULTIPLIERS:
        raise ValueError("policy must return exactly 0.75, 1.0, or 1.25")
    return multiplier


def _check_native_decisions(outcome, transitions):
    decisions = outcome.get("decisions")
    if not isinstance(decisions, list) or len(decisions) != len(transitions):
        raise ValueError("native transfer decision ledger differs from planner transitions")
    for row, native_row in zip(transitions, decisions):
        expected = {
            "tick": row["status"]["tick"],
            "requested_multiplier": row["action"],
            "applied_multiplier": row["action"],
            "phase": row["status"]["phase"],
        }
        if any(native_row.get(key) != value for key, value in expected.items()):
            raise ValueError("native transfer decision ledger differs from the recorded action")


def _assert_unchanged(input_hashes, identity, native):
    for path, expected in input_hashes.items():
        if _sha256_file(Path(path)) != expected:
            raise ValueError(f"declared input changed during transfer evidence: {path}")
    if _native_identity(native) != identity:
        raise ValueError("native source identity changed during transfer evidence")


def fly(native, scenario, decide, *, intact=False, captured=False, input_files=()):
    """Run the original multiplier protocol with its native ledger contract."""
    if not isinstance(intact, bool):
        raise ValueError("intact must be a bool")
    return _fly_episode(
        native, scenario, decide, captured=captured, input_files=input_files,
        construct=lambda scenario_json, files: native.TransferExperiment(
            scenario_json, intact, captured, files),
        validate_action=_legal_multiplier, check_decisions=_check_native_decisions,
        advance=lambda episode, action: episode.advance(action),
    )


def _fly_episode(native, scenario, decide, *, captured, input_files, construct,
                 validate_action, check_decisions, advance):
    """Run one high-level transfer protocol under the common evidence contract."""
    if not callable(decide):
        raise ValueError("decide must be callable")
    if not isinstance(captured, bool):
        raise ValueError("captured must be a bool")
    if not isinstance(scenario, dict):
        raise ValueError("scenario must be an object")
    declared_inputs = tuple(input_files)
    scenario_json = _json_bytes(scenario).decode("utf-8")
    # On-policy sampling is intentionally cheap: the frozen model/protocol and
    # native build are bound before fitting and again by every sealed flight.
    # Do not re-read the source ledger for each uncaptured training rollout.
    if not captured and not declared_inputs:
        hashes_before, identity = {}, None
    else:
        hashes_before, identity = _input_hashes(native, declared_inputs)
    constructor = getattr(native, "TransferExperiment", None)
    if not callable(constructor):
        raise ValueError("native module does not expose TransferExperiment")
    experiment = construct(scenario_json, list(hashes_before))
    status = _validate_status(_decode_json(experiment.status_json(), "initial transfer status"),
                              "initial transfer status")
    transitions = []
    max_ticks = math.ceil(float(scenario["sim"]["max_time_s"]) * int(scenario["sim"]["physics_hz"]))
    max_transitions = max_ticks + 1
    while not status["done"]:
        if len(transitions) >= max_transitions:
            raise ValueError("transfer exceeded the scenario physics deadline")
        input_status = deepcopy(status)
        action = validate_action(decide(deepcopy(input_status)))
        next_status = _validate_status(
            _decode_json(advance(experiment, action), "next transfer status"),
            "next transfer status",
        )
        if next_status["tick"] <= status["tick"]:
            raise ValueError("native transfer advance did not move the physics clock forward")
        if next_status["tick"] > max_ticks:
            raise ValueError("native transfer advanced beyond the scenario physics deadline")
        transitions.append(
            {"status": input_status, "action": action, "next_status": deepcopy(next_status)}
        )
        status = next_status

    finished = _decode_json(experiment.finish_json(), "finished transfer")
    if not isinstance(finished, dict) or not isinstance(finished.get("outcome"), dict):
        raise ValueError("native finish_json did not return an outcome object")
    outcome = finished["outcome"]
    evaluation = finished.get("evaluation")
    if captured:
        if not isinstance(evaluation, dict):
            raise ValueError("captured transfer did not return evaluator evidence")
    elif evaluation is not None:
        raise ValueError("uncaptured transfer unexpectedly returned evaluator evidence")
    check_decisions(outcome, transitions)
    _json_bytes(outcome)
    _json_bytes(transitions)
    if hashes_before:
        _assert_unchanged(hashes_before, identity, native)
    return outcome, transitions, evaluation


def _check_evaluation(evaluation, scenario, outcome, expected_inputs, identity):
    if not isinstance(evaluation, dict):
        raise ValueError("captured transfer evaluation must be an object")
    if evaluation.get("integrity_passed") is not True:
        raise ValueError("captured transfer failed evaluator integrity")
    if evaluation.get("agent_descriptor_unchanged") is not True:
        raise ValueError("captured transfer descriptor changed during evaluation")
    if evaluation.get("evidence_before") != evaluation.get("evidence_after"):
        raise ValueError("captured transfer evidence changed during evaluation")
    recorded_inputs = evaluation["evidence_before"].get("input_files")
    if not isinstance(recorded_inputs, list):
        raise ValueError("captured transfer has no input-file evidence")
    normalized = {item.get("path"): item.get("sha256") for item in recorded_inputs if isinstance(item, dict)}
    if normalized != expected_inputs:
        raise ValueError("captured transfer input-file evidence differs from declared bindings")
    if evaluation["evidence_before"].get("source_files") != identity["source_files"]:
        raise ValueError("captured transfer native source evidence differs from the loaded module")
    if evaluation.get("scenario") != scenario:
        raise ValueError("captured transfer scenario differs from the requested scenario")
    replay = evaluation.get("replay")
    if not isinstance(replay, dict) or replay.get("physical_prefix_verified") is not True \
            or replay.get("complete_episode_verified") is not True:
        raise ValueError("captured transfer lacks complete native replay evidence")
    landed = outcome.get("landed")
    if not isinstance(landed, bool) or evaluation.get("verified_target_landing") is not landed:
        raise ValueError("captured target-landing result differs from the native outcome")


def _require_scenario_input(scenario, input_files):
    for value in input_files:
        path = Path(value).expanduser()
        if path.is_symlink() or not path.is_file():
            continue
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if saved == scenario:
            return path.resolve(strict=True)
    raise ValueError("seal input_files must include a file containing the exact scenario")


def _add_archive_member(archive, name, data):
    member = tarfile.TarInfo(name)
    member.size = len(data)
    member.mode = 0o644
    member.mtime = 0
    archive.addfile(member, BytesIO(data))


def seal(native, scenario, decide, dest, *, intact=False, input_files=()):
    def run(captured, inputs):
        return fly(native, scenario, decide, intact=intact, captured=captured, input_files=inputs)

    return _seal_episode(native, scenario, dest, input_files, run, "flat-transfer-proof-v1")


def _seal_episode(native, scenario, dest, input_files, run, schema):
    """Capture and independently reconstruct one flight into a create-only archive."""
    destination = Path(dest).expanduser()
    if not destination.is_absolute() or not str(destination).endswith(".tar.gz"):
        raise ValueError("seal destination must be an absolute .tar.gz path")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    if not destination.parent.is_dir():
        raise FileNotFoundError(f"seal destination parent is missing: {destination.parent}")
    inputs = tuple(input_files)
    scenario_input = _require_scenario_input(scenario, inputs)
    scenario_bytes = _json_bytes(scenario)
    expected_inputs, identity = _input_hashes(native, inputs)
    if expected_inputs.get(str(scenario_input)) != _sha256_file(scenario_input):
        raise ValueError("scenario input changed before transfer capture")

    reference_outcome, reference_transitions, no_evaluation = run(False, inputs)
    if no_evaluation is not None:
        raise ValueError("independent transfer reconstruction returned unexpected evaluation evidence")
    outcome, transitions, evaluation = run(True, inputs)
    if _json_bytes(reference_outcome) != _json_bytes(outcome):
        raise ValueError("captured and independently initialized transfer summaries differ")
    if _json_bytes(reference_transitions) != _json_bytes(transitions):
        raise ValueError("captured and independently initialized planner transitions differ")
    if reference_outcome.get("commands_sha256") != outcome.get("commands_sha256"):
        raise ValueError("captured and reconstructed command hashes differ")
    if reference_outcome.get("handoff") != outcome.get("handoff"):
        raise ValueError("captured and reconstructed terminal handoffs differ")

    _check_evaluation(evaluation, scenario, outcome, expected_inputs, identity)
    evaluation_bytes = _json_bytes(evaluation)
    verify_json = getattr(native, "verify_evaluation_json", None)
    if not callable(verify_json):
        raise ValueError("native module does not expose verify_evaluation_json()")
    neutral_replays = 1
    for _ in range(2):
        verified = _decode_json(verify_json(evaluation_bytes.decode("utf-8")),
                                "independently verified transfer evaluation")
        if verified != evaluation:
            raise ValueError("native independent verification changed the captured evaluation")
        _check_evaluation(verified, scenario, outcome, expected_inputs, identity)
        neutral_replays += 1
    if neutral_replays != 3:
        raise ValueError("captured transfer did not complete all three native replay passes")
    _assert_unchanged(expected_inputs, identity, native)

    outcome_bytes = _json_bytes(outcome)
    transitions_bytes = _json_bytes(transitions)
    reconstruction = {
        "independent_initialization": True,
        "whole_summary_equal": True,
        "command_hash_equal": True,
        "handoff_equal": True,
        "transitions_equal": True,
        "reference_outcome_sha256": _sha256_bytes(_json_bytes(reference_outcome)),
        "reference_transitions_sha256": _sha256_bytes(_json_bytes(reference_transitions)),
    }
    reconstruction_bytes = _json_bytes(reconstruction)
    member_hashes = {
        "scenario.json": _sha256_bytes(scenario_bytes),
        "outcome.json": _sha256_bytes(outcome_bytes),
        "transitions.json": _sha256_bytes(transitions_bytes),
        "evaluation.json": _sha256_bytes(evaluation_bytes),
        "reconstruction.json": _sha256_bytes(reconstruction_bytes),
    }
    proof = {
        "schema": schema,
        "verified_target_landing": outcome["landed"],
        "integrity_passed": True,
        "physical_replay": True,
        "controller_reconstruction": True,
        "planner_reconstruction": True,
        "neutral_replay_passes": neutral_replays,
        "commands_sha256": outcome.get("commands_sha256"),
        "physical_sha256": evaluation.get("physical_sha256"),
        "capture_sha256": member_hashes["evaluation.json"],
        "decisions_sha256": member_hashes["transitions.json"],
        "scenario_sha256": member_hashes["scenario.json"],
        "outcome_sha256": member_hashes["outcome.json"],
        "reconstruction_sha256": member_hashes["reconstruction.json"],
        "handoff_sha256": _sha256_bytes(_json_bytes(outcome.get("handoff"))),
        "input_files": [{"path": path, "sha256": digest} for path, digest in expected_inputs.items()],
        "member_sha256": member_hashes,
    }
    proof_bytes = _json_bytes(proof)
    members = {
        "scenario.json": scenario_bytes,
        "outcome.json": outcome_bytes,
        "transitions.json": transitions_bytes,
        "evaluation.json": evaluation_bytes,
        "reconstruction.json": reconstruction_bytes,
        "proof.json": proof_bytes,
    }
    with tarfile.open(destination, mode="x:gz", compresslevel=4) as archive:
        for name in sorted(members):
            _add_archive_member(archive, name, members[name])

    returned_proof = dict(proof, archive=str(destination), archive_sha256=_sha256_file(destination))
    return {"outcome": outcome, "proof": returned_proof}
