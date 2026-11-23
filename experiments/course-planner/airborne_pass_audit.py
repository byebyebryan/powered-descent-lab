"""Audit sealed airborne-pass outcomes without invoking the simulator."""

from collections import Counter
from hashlib import file_digest, sha256
import json
import math
from pathlib import Path
import re
import struct
import tarfile


PHASE_TICKS = {"early": -240, "late": 60}
COURSE_PHASE_TICKS = {**PHASE_TICKS, "near": -60}
PLANNER_TICKS = 60
HORIZON = 10_800
NEUTRAL_REPLAYS = 3
REQUIRED_MEMBERS = {
    "decisions.json",
    "evaluation.json",
    "planner-transitions.json",
    "proof.json",
    "seal.json",
}


def digest(path):
    with Path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _sha256(value, where):
    _require(isinstance(value, str) and len(value) == 64
             and all(char in "0123456789abcdef" for char in value),
             f"{where} is not a lowercase SHA-256")
    return value


def _absolute_file(path, where):
    _require(isinstance(path, str) and Path(path).is_absolute(), f"{where} must be an absolute path")
    try:
        resolved = Path(path).resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError(f"{where} is missing or cannot be resolved: {path}") from error
    _require(resolved.is_file(), f"{where} is not a regular file: {resolved}")
    return resolved


def _cached_digest(path, cache):
    key = str(path)
    if key not in cache:
        cache[key] = digest(path)
    return cache[key]


def _hash_map(value, where):
    _require(isinstance(value, dict), f"{where} must be a path-to-hash object")
    result = {}
    for raw_path, expected_hash in value.items():
        path = _absolute_file(raw_path, f"{where} path")
        expected_hash = _sha256(expected_hash, f"{where}[{raw_path!r}]")
        key = str(path)
        _require(key not in result, f"{where} contains duplicate resolved path {key}")
        result[key] = expected_hash
    return result


def _input_files(value):
    _require(isinstance(value, list), "evaluation evidence input_files must be a list")
    result = {}
    for item in value:
        _require(isinstance(item, dict), "evaluation evidence input_files entry must be an object")
        path = _absolute_file(item.get("path"), "evaluation evidence input path")
        expected_hash = _sha256(item.get("sha256"), f"input hash for {path}")
        key = str(path)
        _require(key not in result, f"evaluation evidence repeats input path {key}")
        result[key] = expected_hash
    return result


def _without_null_object_fields(value):
    """Native scenario serialization omits absent optional object fields."""
    if isinstance(value, dict):
        return {key: _without_null_object_fields(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_without_null_object_fields(item) for item in value]
    return value


def _json_file(path, where):
    try:
        with Path(path).open("rb") as stream:
            return json.load(stream)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"{where} is not readable JSON: {path}") from error


def _canonical_hash(value):
    encoded = json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
    return sha256(encoded).hexdigest()


def _arm_strategy(arm):
    schedule = re.fullmatch(r"(direct|lateral|time|combined)(?:-after-(2))?", arm)
    if schedule:
        return dict(kind="schedule", action=schedule.group(1), waits=int(schedule.group(2) or 0))
    learned = re.fullmatch(r"(single|sequential)-(419|773|947)", arm)
    if learned:
        return dict(kind="learned", mode=learned.group(1), seed=int(learned.group(2)))
    raise ValueError(f"unsupported airborne-pass arm name: {arm}")


def _load_current_stage(captures_root, required, input_hashes, hash_cache, cells, phases, arms, context):
    if context[0] is not None:
        return context[0]
    _require(captures_root.name.endswith("-captures"),
             f"current capture directory has no stage name: {captures_root}")
    stage_name = captures_root.name.removesuffix("-captures")
    rows_dir = captures_root.parent / f"{stage_name}-rows"
    stage_path = _absolute_file(str(rows_dir / "stage.json"), "stage manifest path")
    stage_key = str(stage_path)
    _require(stage_key in input_hashes, "capture inputs omit the stage manifest")
    stage_hash = input_hashes[stage_key]
    _require(_cached_digest(stage_path, hash_cache) == stage_hash,
             f"stage manifest changed since capture: {stage_path}")
    stage = _json_file(stage_path, "stage manifest")
    _require(stage.get("schema") == "airborne-pass-stage-v1", "stage manifest schema is unexpected")
    _require(stage.get("rows_dir") == str(rows_dir.resolve(strict=True))
             and stage.get("captures_dir") == str(captures_root),
             "stage manifest paths do not bind the audited directories")
    _require(stage.get("cells") == cells and stage.get("phases") == list(phases)
             and stage.get("arms") == list(arms),
             "stage manifest cells, phases, or arms differ from the planned audit inputs")
    expected_offsets = [
        {"origin": cell["origin"], "phase": phase,
         "offset": cell["coast_lead_ticks"] + COURSE_PHASE_TICKS[phase]}
        for cell in cells for phase in phases
    ]
    _require(stage.get("phase_offsets") == expected_offsets,
             "stage manifest exposure offsets differ from the planned audit inputs")

    protocol_paths = [Path(path) for path in required if Path(path).name == "protocol.json"]
    _require(len(protocol_paths) == 1, "required bindings must identify exactly one protocol.json")
    protocol_path = protocol_paths[0]
    protocol = _json_file(protocol_path, "airborne-pass protocol")
    runtime_path = _absolute_file(protocol.get("runtime"), "protocol runtime path")
    runtime_hash = required.get(str(runtime_path))
    _require(runtime_hash is not None, "required bindings omit the protocol runtime")
    weights_path = _absolute_file(protocol.get("weights"), "protocol weights path")
    weights_file_hash = required.get(str(weights_path))
    _require(weights_file_hash is not None, "required bindings omit the protocol weights")
    expected_runtime = {"path": str(runtime_path), "sha256": runtime_hash}
    _require(stage.get("runtime") == expected_runtime,
             "stage manifest runtime does not match the required input binding")

    stage_bindings = _hash_map(stage.get("bindings"), "stage bindings")
    expected_declared = {path: checksum for path, checksum in required.items() if path != str(runtime_path)}
    _require(all(stage_bindings.get(path) == checksum for path, checksum in expected_declared.items()),
             "stage manifest omits a required declared input")
    weights_payload = _json_file(weights_path, "policy weights")
    weight_map = weights_payload.get("weights", weights_payload)
    _require(isinstance(weight_map, dict), "policy weights file has no strategy mapping")
    learned_arms = [arm for arm in arms if _arm_strategy(arm)["kind"] == "learned"]
    expected_weight_hashes = {}
    for arm in learned_arms:
        _require(arm in weight_map, f"policy weights file has no weights for arm {arm}")
        expected_weight_hashes[arm] = _canonical_hash(weight_map[arm])
    _require(stage.get("weights_sha256") == expected_weight_hashes,
             "stage manifest learned-arm weights differ from the frozen policy file")
    context[0] = dict(path=stage_path, sha256=stage_hash, bindings=stage_bindings,
                      runtime=expected_runtime, weights_sha256=expected_weight_hashes)
    return context[0]


def _check_arm_binding(captures_root, cell, phase, offset, arm, scenario_path, scenario_hash,
                       required, input_hashes, hash_cache, cells, phases, arms, stage_context):
    stage = _load_current_stage(captures_root, required, input_hashes, hash_cache,
                                cells, phases, arms, stage_context)
    binding_path = _absolute_file(
        str(captures_root / f"{cell['origin']}--{phase}--{arm}.binding.json"),
        "per-arm binding path",
    )
    key = str(binding_path)
    _require(key in input_hashes, f"capture omits its per-arm binding JSON: {binding_path.name}")
    _require(_cached_digest(binding_path, hash_cache) == input_hashes[key],
             f"per-arm binding JSON changed since capture: {binding_path.name}")
    binding = _json_file(binding_path, "per-arm binding")
    _require(binding.get("schema") == "airborne-pass-arm-binding-v1"
             and binding.get("stage_sha256") == stage["sha256"],
             f"per-arm binding does not identify the audited stage: {binding_path.name}")
    _require(all(binding.get(key) == value for key, value in
                 (("origin", cell["origin"]), ("family", cell["family"]), ("phase", phase),
                  ("offset", offset), ("arm", arm))),
             f"per-arm binding does not match origin, family, phase, offset, and arm: {binding_path.name}")
    strategy = _arm_strategy(arm)
    _require(binding.get("strategy") == strategy,
             f"per-arm binding strategy kind or seed differs from arm {arm}")
    _require(binding.get("weights_sha256") == stage["weights_sha256"].get(arm),
             f"per-arm binding weights do not match arm {arm}")
    _require(binding.get("scenario") == {"path": str(scenario_path), "sha256": scenario_hash},
             f"per-arm binding scenario differs from planned origin: {binding_path.name}")
    _require(binding.get("runtime") == stage["runtime"],
             f"per-arm binding runtime differs from the frozen runtime: {binding_path.name}")
    declared = _hash_map(binding.get("declared_inputs"), "per-arm declared inputs")
    _require(declared == stage["bindings"],
             f"per-arm binding declared inputs differ from the stage manifest: {binding_path.name}")


def _read_json_member(archive, name):
    stream = archive.extractfile(name)
    _require(stream is not None, f"archive is missing {name}")
    with stream:
        raw = stream.read()
    try:
        return json.loads(raw), raw
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"archive member {name} is not valid JSON") from error


def _command_hash(actions):
    _require(isinstance(actions, list) and actions, "native capture has no command tape")
    tape = sha256()
    for index, action in enumerate(actions):
        _require(isinstance(action, dict), f"native command {index} is not an object")
        command = action.get("command")
        _require(isinstance(command, dict), f"native command {index} has no command object")
        tick = action.get("physics_step")
        throttle = command.get("throttle_frac")
        attitude = command.get("target_attitude_rad")
        _require(isinstance(tick, int) and not isinstance(tick, bool) and 0 <= tick < 2**64,
                 f"native command {index} has an invalid physics step")
        _require(isinstance(throttle, (int, float)) and not isinstance(throttle, bool)
                 and math.isfinite(throttle), f"native command {index} has an invalid throttle")
        _require(isinstance(attitude, (int, float)) and not isinstance(attitude, bool)
                 and math.isfinite(attitude), f"native command {index} has an invalid attitude")
        tape.update(struct.pack("<Qdd", tick, throttle, attitude))
    return tape.hexdigest()


def _validate_transitions(transitions, expected_steps, offset, outcome):
    _require(isinstance(transitions, list), "planner transitions must be a list")
    _require(transitions == expected_steps, "archived planner transitions differ from the outcome row")
    _require(transitions, "flight has no planner transitions")
    for index, step in enumerate(transitions):
        _require(isinstance(step, dict), f"planner transition {index} is not an object")
        tick, next_tick = step.get("tick"), step.get("next_tick")
        _require(isinstance(tick, int) and not isinstance(tick, bool)
                 and isinstance(next_tick, int) and not isinstance(next_tick, bool),
                 f"planner transition {index} has invalid ticks")
        _require(0 <= tick < next_tick <= HORIZON and tick % PLANNER_TICKS == 0,
                 f"planner transition {index} has an invalid interval")
        _require(step.get("action") in {"wait", "direct", "lateral", "time", "combined"},
                 f"planner transition {index} has an unknown action")
        _require(isinstance(step.get("applied"), bool), f"planner transition {index} has no applied flag")
        previews = step.get("preview_count")
        _require(isinstance(previews, int) and not isinstance(previews, bool) and previews >= 0,
                 f"planner transition {index} has an invalid preview count")
        if index:
            _require(transitions[index - 1]["next_tick"] == tick,
                     "planner transitions are not a contiguous decision trace")
    _require(transitions[0]["tick"] == offset, "planner trace begins at a different exposure offset")
    _require(transitions[-1]["next_tick"] == outcome.get("physical_steps"),
             "planner trace does not end at the recorded physical step")

    attempts = [step for step in transitions if step["action"] in {"lateral", "time", "combined"}]
    _require(outcome.get("requests") == len(attempts), "request count differs from planner transitions")
    _require(outcome.get("applied") == sum(step["applied"] for step in attempts),
             "applied correction count differs from planner transitions")
    _require(outcome.get("rejected") == sum(not step["applied"] for step in attempts),
             "rejected correction count differs from planner transitions")
    _require(outcome.get("preview_count") == sum(step["preview_count"] for step in attempts),
             "preview count differs from planner transitions")
    _require(outcome.get("attempt_charge") == sum(step.get("work", 0) for step in attempts),
             "attempt work differs from planner transitions")
    expected_elapsed = (outcome["physical_steps"] - offset) / 120
    actual_elapsed = outcome.get("flight_time_s")
    _require(isinstance(actual_elapsed, (int, float)) and not isinstance(actual_elapsed, bool)
             and math.isfinite(actual_elapsed) and abs(actual_elapsed - expected_elapsed) <= 1e-9,
             "flight duration differs from the recorded physical interval")


def _audit_archive(record, cell, phase, offset, arm, proof, captures_root, required, hash_cache,
                   source_identity, used_archives, archive_scheme, stage_context,
                   cells, phases, arms):
    _require(isinstance(proof, dict), "strategy proof must be an object")
    supported_names = {
        "double": f"{cell['origin']}--{phase}--{arm}.tar.gz",
        "single": f"{cell['origin']}-{phase}-{arm}.tar.gz",
    }
    archive_path = _absolute_file(proof.get("archive"), "proof archive path")
    _require(archive_path.parent == captures_root,
             f"capture archive is outside the stage directory: {archive_path}")
    scheme = next((name for name, expected in supported_names.items() if archive_path.name == expected), None)
    _require(scheme is not None,
             f"capture archive name does not bind origin/phase/arm: {archive_path.name}")
    _require(archive_scheme[0] is None or archive_scheme[0] == scheme,
             f"capture archive naming scheme changed within the stage: {archive_path.name}")
    archive_scheme[0] = scheme
    _require(str(archive_path) not in used_archives, f"capture archive is reused: {archive_path}")
    used_archives.add(str(archive_path))
    _require(digest(archive_path) == _sha256(proof.get("archive_sha256"), "archive SHA-256"),
             f"capture archive hash mismatch: {archive_path.name}")

    with tarfile.open(archive_path, "r:*") as archive:
        members = archive.getmembers()
        names = [member.name for member in members]
        _require(len(names) == len(set(names)), f"archive contains duplicate member names: {archive_path.name}")
        _require(all(Path(name).name == name and not Path(name).is_absolute() for name in names),
                 f"archive contains a non-root or unsafe member path: {archive_path.name}")
        _require(REQUIRED_MEMBERS.issubset(names), f"archive is missing required evidence: {archive_path.name}")
        member_by_name = {member.name: member for member in members}
        _require(all(member_by_name[name].isfile() for name in REQUIRED_MEMBERS),
                 f"required archive evidence must be regular files: {archive_path.name}")

        receipt, receipt_raw = _read_json_member(archive, "decisions.json")
        evaluation, evaluation_raw = _read_json_member(archive, "evaluation.json")
        transitions, _ = _read_json_member(archive, "planner-transitions.json")
        packed_proof, _ = _read_json_member(archive, "proof.json")
        seal, _ = _read_json_member(archive, "seal.json")

    _require(packed_proof == {key: value for key, value in proof.items()
                              if key not in {"archive", "archive_sha256"}},
             f"packed proof differs from outcome proof: {archive_path.name}")
    _require(seal.get("evaluation_sha256") == sha256(evaluation_raw).hexdigest(),
             f"capture seal differs from evaluation bytes: {archive_path.name}")
    _require(proof.get("capture_sha256") == sha256(evaluation_raw).hexdigest(),
             f"proof capture hash differs from evaluation bytes: {archive_path.name}")
    _require(proof.get("decisions_sha256") == sha256(receipt_raw).hexdigest(),
             f"proof decisions hash differs from native receipt bytes: {archive_path.name}")

    for field in ("physical_replay", "integrity_passed", "controller_reconstruction", "planner_reconstruction"):
        _require(proof.get(field) is True, f"proof does not establish {field}: {archive_path.name}")
    _require(proof.get("neutral_replay_passes") == NEUTRAL_REPLAYS,
             f"proof has an unexpected neutral replay count: {archive_path.name}")
    _require(evaluation.get("integrity_passed") is True,
             f"capture evaluation integrity failed: {archive_path.name}")
    replay = evaluation.get("replay")
    _require(isinstance(replay, dict) and replay.get("physical_prefix_verified") is True
             and replay.get("complete_episode_verified") is True,
             f"capture evaluation lacks complete physical replay: {archive_path.name}")
    _require(evaluation.get("agent_descriptor_unchanged") is True
             and evaluation.get("evidence_before") == evaluation.get("evidence_after"),
             f"capture provenance changed during evaluation: {archive_path.name}")
    _require(evaluation.get("execution", {}).get("descriptor") == receipt.get("descriptor"),
             f"native receipt descriptor differs from evaluation: {archive_path.name}")

    evidence_before = evaluation.get("evidence_before")
    _require(isinstance(evidence_before, dict), f"capture is missing provenance evidence: {archive_path.name}")
    input_hashes = _hash_map(receipt.get("descriptor", {}).get("configuration", {}).get("input_hashes"),
                             "native receipt input_hashes")
    evidence_hashes = _input_files(evidence_before.get("input_files"))
    _require(input_hashes == evidence_hashes,
             f"native receipt inputs differ from evaluation evidence: {archive_path.name}")
    _require(all(input_hashes.get(path) == expected_hash for path, expected_hash in required.items()),
             f"capture omits a required input binding: {archive_path.name}")

    scenario_path = _absolute_file(cell["path"], "planned scenario path")
    scenario_hash = _sha256(cell["sha256"], "planned scenario SHA-256")
    _require(_cached_digest(scenario_path, hash_cache) == scenario_hash,
             f"planned scenario changed: {scenario_path}")
    _require(input_hashes.get(str(scenario_path)) == scenario_hash,
             f"capture is not bound to the planned scenario: {archive_path.name}")
    if scheme == "double":
        _check_arm_binding(captures_root, cell, phase, offset, arm, scenario_path, scenario_hash,
                           required, input_hashes, hash_cache, cells, phases, arms, stage_context)
    try:
        with scenario_path.open("rb") as stream:
            planned_scenario = json.load(stream)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"planned scenario is not readable JSON: {scenario_path}") from error
    captured_scenario = evaluation.get("scenario")
    _require(_without_null_object_fields(captured_scenario)
             == _without_null_object_fields(planned_scenario),
             f"captured scenario differs from planned origin: {archive_path.name}")
    _require(captured_scenario.get("id") == cell["origin"],
             f"captured scenario id differs from planned origin: {archive_path.name}")
    _require(captured_scenario.get("metadata", {}).get("family") == cell["family"],
             f"captured scenario family differs from planned family: {archive_path.name}")

    source_files = evidence_before.get("source_files")
    _require(isinstance(source_files, list) and source_files,
             f"capture has no native source identity: {archive_path.name}")
    _require(source_identity[0] is None or source_identity[0] == source_files,
             f"native source identity differs across captures: {archive_path.name}")
    if source_identity[0] is None:
        source_identity[0] = source_files
    for item in source_files:
        _require(isinstance(item, dict), f"native source identity entry is malformed: {archive_path.name}")
        source_path = _absolute_file(item.get("path"), "native source path")
        source_hash = _sha256(item.get("sha256"), f"native source hash for {source_path}")
        _require(_cached_digest(source_path, hash_cache) == source_hash,
                 f"native source changed since capture: {source_path}")

    for path, expected_hash in input_hashes.items():
        _require(_cached_digest(Path(path), hash_cache) == expected_hash,
                 f"captured input changed since capture: {path}")

    configuration = receipt["descriptor"]["configuration"]
    _require(configuration.get("policy_start_tick") == offset,
             f"native receipt has a different policy start tick: {archive_path.name}")
    _require(configuration.get("sequential") is True,
             f"native receipt is not from the sequential evaluator: {archive_path.name}")
    _require(configuration.get("single_decision_baseline") is arm.startswith("single-"),
             f"native receipt mode does not match arm {arm}: {archive_path.name}")
    outcome = record.get("outcome")
    _require(isinstance(outcome, dict), f"strategy outcome must be an object: {archive_path.name}")
    _validate_transitions(transitions, record.get("steps"), offset, outcome)

    episode = evaluation.get("execution", {}).get("episode")
    _require(isinstance(episode, dict), f"evaluation has no captured episode: {archive_path.name}")
    _require(episode.get("failure") is None,
             f"captured episode has an execution failure: {archive_path.name}")
    final_state = episode.get("final_state")
    _require(isinstance(final_state, dict), f"captured episode has no final state: {archive_path.name}")
    physical = final_state.get("physical_outcome")
    mission = final_state.get("mission_outcome")
    landed = physical == "landed_on_target" and mission == "success"
    physical_steps = final_state.get("physics_step")
    _require(isinstance(physical_steps, int) and not isinstance(physical_steps, bool),
             f"captured episode has an invalid final physics step: {archive_path.name}")
    _require(physical_steps == receipt.get("physics_steps") == outcome.get("physical_steps"),
             f"captured physical step count differs from the outcome: {archive_path.name}")
    _require(episode.get("stop") == receipt.get("stop") == outcome.get("stop"),
             f"captured stop reason differs from the outcome: {archive_path.name}")
    _require(landed is (outcome.get("landed") is True)
             and landed is (evaluation.get("verified_target_landing") is True)
             and landed is (proof.get("verified_target_landing") is True)
             and landed is (receipt.get("native_success") is True),
             f"target landing classification differs from native physical/mission outcomes: {archive_path.name}")
    _require(outcome.get("outcome") == physical and outcome.get("mission") == mission,
             f"native physical or mission failure is misclassified in the outcome: {archive_path.name}")
    _require(outcome.get("work") == receipt.get("work_used"),
             f"native work receipt differs from the outcome: {archive_path.name}")
    _require(outcome.get("handoff") == receipt.get("handoff"),
             f"native handoff differs from the outcome: {archive_path.name}")

    commands_hash = _command_hash(episode.get("run", {}).get("actions"))
    _require(commands_hash == proof.get("commands_sha256") == outcome.get("commands_sha256"),
             f"native command tape hash differs from the outcome: {archive_path.name}")
    _require(proof.get("physical_sha256") == evaluation.get("physical_sha256"),
             f"native physical evidence hash differs from evaluation: {archive_path.name}")

    return landed, physical, mission, proof["neutral_replay_passes"]


def audit_stage(rows, cells, phases, arms, captures_dir, required_bindings=None, *, phase_ticks=None):
    """Verify one frozen airborne stage and return a compact JSON-ready receipt.

    ``cells`` is one cohort from ``freeze_inputs``; ``phases`` is an ordered
    list such as ``["early", "late"]``; and each outcome row contains one
    ``strategies`` object with an arm entry holding ``outcome``, ``steps`` and
    the seal return value under ``proof``. Optional required bindings are an
    absolute-path-to-SHA-256 mapping. They are required to appear in each
    capture, while additional recorded inputs are allowed and verified.
    """
    _require(isinstance(cells, (list, tuple)) and cells, "planned cells must be a nonempty list")
    _require(isinstance(phases, (list, tuple)) and phases, "planned phases must be a nonempty list")
    _require(isinstance(arms, (list, tuple)) and arms, "planned arms must be a nonempty list")
    _require(isinstance(rows, (list, tuple)), "outcome rows must be a list")
    offsets = PHASE_TICKS if phase_ticks is None else phase_ticks
    _require(isinstance(offsets, dict) and all(phase in COURSE_PHASE_TICKS and
             type(delta) is int and delta == COURSE_PHASE_TICKS[phase] for phase, delta in offsets.items()),
             "exposure clocks differ from the original course-planner offsets")
    _require(all(isinstance(phase, str) and phase in offsets for phase in phases),
             "planned phases must be unique supported airborne phases")
    _require(len(set(phases)) == len(phases), "planned phases contain duplicates")
    _require(all(isinstance(arm, str) and arm for arm in arms), "planned arms must be nonempty strings")
    _require(len(set(arms)) == len(arms), "planned arms contain duplicates")

    root = Path(captures_dir).resolve(strict=True)
    _require(root.is_dir(), "captures_dir must be a directory")
    binding_hashes = _hash_map(required_bindings or {}, "required_bindings")
    hash_cache = {}
    for path, expected_hash in binding_hashes.items():
        _require(_cached_digest(Path(path), hash_cache) == expected_hash,
                 f"required input binding changed: {path}")

    cells_by_origin = {}
    for cell in cells:
        _require(isinstance(cell, dict), "planned cell must be an object")
        origin, family = cell.get("origin"), cell.get("family")
        _require(isinstance(origin, str) and origin and isinstance(family, str) and family,
                 "planned cell must declare origin and family")
        _require(origin not in cells_by_origin, f"planned origin is duplicated: {origin}")
        _require(isinstance(cell.get("coast_lead_ticks"), int)
                 and not isinstance(cell.get("coast_lead_ticks"), bool),
                 f"planned cell has no integer coast lead: {origin}")
        cells_by_origin[origin] = cell

    expected_rows = {}
    for cell in cells:
        for phase in phases:
            offset = cell["coast_lead_ticks"] + offsets[phase]
            _require(offset >= 0 and offset % PLANNER_TICKS == 0,
                     f"planned offset is invalid for {cell['origin']} / {phase}")
            key = (cell["origin"], cell["family"], phase, offset)
            expected_rows[key] = cell

    seen_rows = set()
    used_archives = set()
    source_identity = [None]
    stage_context = [None]
    landings = 0
    failure_classes = Counter()
    neutral_replay_passes = 0
    captures_by_arm = Counter()
    archive_scheme = [None]
    for row in rows:
        _require(isinstance(row, dict), "outcome row must be an object")
        key = (row.get("origin"), row.get("family"), row.get("phase"), row.get("offset"))
        _require(key in expected_rows, f"outcome row is outside the declared plan: {key!r}")
        _require(key not in seen_rows, f"planned origin/family/phase/offset is duplicated: {key!r}")
        seen_rows.add(key)
        cell = expected_rows[key]
        strategies = row.get("strategies")
        _require(isinstance(strategies, dict) and set(strategies) == set(arms),
                 f"strategy membership differs from plan for {key!r}")
        for arm in arms:
            record = strategies[arm]
            _require(isinstance(record, dict), f"strategy record is malformed for {key!r} / {arm}")
            _require(set(record) == {"outcome", "steps", "proof"},
                     f"strategy record does not match the sealed eval_worker shape for {key!r} / {arm}")
            landed, physical, mission, replay_count = _audit_archive(
                record, cell, row["phase"], row["offset"], arm, record["proof"], root,
                binding_hashes, hash_cache, source_identity, used_archives, archive_scheme,
                stage_context, cells, phases, arms,
            )
            landings += int(landed)
            neutral_replay_passes += replay_count
            captures_by_arm[arm] += 1
            if physical != "landed_on_target" or mission != "success":
                failure_classes[f"{physical}/{mission}"] += 1

    _require(seen_rows == set(expected_rows),
             f"outcome rows do not cover the frozen plan ({len(seen_rows)} of {len(expected_rows)})")
    archive_count = len(used_archives)
    non_target_flights = archive_count - landings
    mission_failures = sum(count for key, count in failure_classes.items()
                           if not key.endswith("/success"))
    return {
        "passed": True,
        "arcs": len(cells),
        "starts": len(rows),
        "strategies": len(arms),
        "archives": archive_count,
        "captures_by_arm": {arm: captures_by_arm[arm] for arm in arms},
        "target_landings": landings,
        "non_target_flights": non_target_flights,
        "mission_failures": mission_failures,
        "failure_classes": {key: failure_classes[key] for key in sorted(failure_classes)},
        "neutral_replay_passes": neutral_replay_passes,
    }
