"""Collect replay-sealed flights for one explicitly named airborne-pass stage."""

from collections.abc import Mapping
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from hashlib import sha256
import json
import os
import re
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory
import tarfile
from uuid import uuid4

from executor import digest, read, write
from handoff_value_study import PHASES, SEEDS, choose, offset_for
from seq_env import drive, finish_outcome, seal
from seq_study import init_worker, scheduled
from study import bindings, pool_executor

_ARM = re.compile(r"(?:direct|lateral|time|combined)(?:-after-2)?\Z")
_LEARNED = re.compile(r"(?:single|sequential)-([0-9]+)\Z")
_WORKER_WEIGHTS = None


@lru_cache(maxsize=8)
def _read_weight_file(path, expected_sha256):
    """Cache immutable JSON checkpoints by both path and content identity."""
    if digest(path) != expected_sha256:
        raise ValueError(f"weights changed while reading: {path}")
    payload = read(path)
    if digest(path) != expected_sha256:
        raise ValueError(f"weights changed while reading: {path}")
    return payload


def _weights_from(source):
    if source is None:
        return None, (), {}
    source_hashes = {}
    paths = ()
    if isinstance(source, (str, Path)):
        path = Path(source).resolve(strict=True)
        checksum = digest(path)
        payload = _read_weight_file(str(path), checksum)
        paths = (path,)
        source_hashes[str(path)] = checksum
    elif isinstance(source, Mapping):
        payload = source
    else:
        raise TypeError("weights must be a JSON path, a mapping, or None")
    weight_map = payload.get("weights", payload) if isinstance(payload, Mapping) else None
    if not isinstance(weight_map, Mapping):
        raise ValueError("weights input does not contain a strategy mapping")
    return weight_map, paths, source_hashes


def _value_sha256(value):
    encoded = json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
    return sha256(encoded).hexdigest()


def _write_or_match(path, value):
    if path.is_symlink():
        raise ValueError(f"evidence path is a symlink: {path}")
    if path.exists():
        if not path.is_file() or read(path) != value:
            raise ValueError(f"existing evidence does not match this stage: {path}")
        return
    _atomic_write(path, value)


def _atomic_write(path, value):
    """Install a complete JSON artifact atomically without replacing evidence."""
    path = Path(path)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid4().hex}.tmp")
    try:
        write(temporary, value)
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_json_file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular evidence file: {path}")
    try:
        return read(path)
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"could not read evidence file: {path}") from error


def _archive_json(tar, archive, members, name):
    member = members.get(name)
    if member is None or not member.isfile():
        raise ValueError(f"capture archive is missing {name}: {archive}")
    stream = tar.extractfile(member)
    if stream is None:
        raise ValueError(f"capture archive has unreadable {name}: {archive}")
    try:
        return stream.read()
    finally:
        stream.close()


def _read_archive(archive):
    try:
        with tarfile.open(archive, "r:gz") as tar:
            entries = tar.getmembers()
            members = {member.name: member for member in entries}
            if len(members) != len(entries):
                raise ValueError(f"capture archive has duplicate members: {archive}")
            evaluation_bytes = _archive_json(tar, archive, members, "evaluation.json")
            decisions_bytes = _archive_json(tar, archive, members, "decisions.json")
            seal_bytes = _archive_json(tar, archive, members, "seal.json")
            archived_proof_bytes = _archive_json(tar, archive, members, "proof.json")
            transitions_bytes = _archive_json(tar, archive, members, "planner-transitions.json")
        return (evaluation_bytes, decisions_bytes, seal_bytes, archived_proof_bytes, transitions_bytes,
                json.loads(evaluation_bytes), json.loads(decisions_bytes), json.loads(seal_bytes),
                json.loads(archived_proof_bytes), json.loads(transitions_bytes))
    except (OSError, tarfile.TarError, json.JSONDecodeError) as error:
        raise ValueError(f"sealed flight archive is unreadable: {archive}") from error


def _verify_archive(archive, expected_inputs, outcome, steps, proof):
    if archive.is_symlink() or not archive.is_file():
        raise ValueError(f"sealed flight archive is missing or unsafe: {archive}")
    if proof.get("archive") != str(archive) or proof.get("archive_sha256") != digest(archive):
        raise ValueError(f"sealed flight archive identity changed: {archive}")
    if (proof.get("integrity_passed") is not True or proof.get("physical_replay") is not True
            or proof.get("controller_reconstruction") is not True
            or proof.get("planner_reconstruction") is not True
            or proof.get("neutral_replay_passes") != 3):
        raise ValueError(f"flight is missing the complete neutral replay proof: {archive}")
    (evaluation_bytes, decisions_bytes, _seal_bytes, _archived_proof_bytes, _transitions_bytes,
     evaluation, decisions, capture_seal, archived_proof, transitions) = _read_archive(archive)

    actual_inputs = {
        item["path"]: item["sha256"] for item in evaluation["evidence_before"]["input_files"]
    }
    if actual_inputs != expected_inputs:
        raise ValueError(f"captured flight is bound to stale or different inputs: {archive}")
    if (not evaluation["integrity_passed"] or not evaluation["agent_descriptor_unchanged"]
            or evaluation["evidence_before"] != evaluation["evidence_after"]
            or not evaluation["replay"]["physical_prefix_verified"]
            or not evaluation["replay"]["complete_episode_verified"]
            or evaluation["execution"]["descriptor"] != decisions["descriptor"]):
        raise ValueError(f"captured flight failed its integrity or replay checks: {archive}")
    if capture_seal.get("evaluation_sha256") != sha256(evaluation_bytes).hexdigest():
        raise ValueError(f"captured evaluation seal changed: {archive}")
    if (proof.get("capture_sha256") != sha256(evaluation_bytes).hexdigest()
            or proof.get("decisions_sha256") != sha256(decisions_bytes).hexdigest()
            or proof.get("physical_sha256") != evaluation.get("physical_sha256")
            or proof.get("commands_sha256") != outcome.get("commands_sha256")
            or transitions != steps):
        raise ValueError(f"capture, decisions, and flight summary disagree: {archive}")
    if any(proof.get(key) != value for key, value in archived_proof.items()):
        raise ValueError(f"archived flight proof differs from its resume record: {archive}")


def _validate_arm(arm):
    if not isinstance(arm, str):
        raise ValueError(f"unsupported airborne-pass arm: {arm!r}")
    if _ARM.fullmatch(arm):
        name, separator, delay = arm.partition("-after-")
        return dict(kind="schedule", action=name, waits=int(delay) if separator else 0)
    if _LEARNED.fullmatch(arm):
        mode, seed = arm.split("-", 1)
        if int(seed) not in SEEDS:
            raise ValueError(f"unknown learned arm: {arm}")
        return dict(kind="learned", mode=mode, seed=int(seed))
    raise ValueError(f"unsupported airborne-pass arm: {arm}")


def _worker_init(weights_source):
    global _WORKER_WEIGHTS
    init_worker()
    _WORKER_WEIGHTS, _, _ = _weights_from(weights_source)


def _decision_for(arm, schedule, weights):
    if schedule["kind"] == "schedule":
        return scheduled(schedule["action"], waits=schedule["waits"]), False
    if weights is None or arm not in weights:
        raise ValueError(f"missing frozen policy weights for {arm}")
    return choose(schedule["mode"], weights[arm]), schedule["mode"] == "single"


def _expected_inputs(source_hashes, runtime, runtime_sha256, cell, stage_path, stage_sha256, binding_path):
    values = dict(source_hashes)
    values[str(Path(cell["path"]).resolve(strict=True))] = cell["sha256"]
    values[str(Path(runtime).resolve(strict=True))] = runtime_sha256
    values[str(stage_path)] = stage_sha256
    values[str(binding_path)] = digest(binding_path)
    return values


def _load_flight_state(state_path, expected_state, binding_path, archive, expected_inputs):
    state = _read_json_file(state_path)
    if any(state.get(key) != value for key, value in expected_state.items()):
        raise ValueError(f"saved flight belongs to another stage or arm: {state_path}")
    if state.get("arm_binding_sha256") != digest(binding_path):
        raise ValueError(f"flight arm identity changed: {binding_path}")
    if state.get("input_hashes") != expected_inputs:
        raise ValueError(f"flight inputs changed since capture: {state_path}")
    result = {key: state[key] for key in ("outcome", "steps", "proof")}
    _verify_archive(archive, expected_inputs, result["outcome"], result["steps"], result["proof"])
    return result


def _recover_orphan_archive(archive, expected_inputs):
    """Rebuild a lost flight record from an intact, atomically installed seal."""
    if archive.is_symlink() or not archive.is_file():
        raise ValueError(f"orphaned flight archive is missing or unsafe: {archive}")
    (_evaluation_bytes, _decisions_bytes, _seal_bytes, _proof_bytes, _transitions_bytes,
     evaluation, decisions, _capture_seal, archived_proof, steps) = _read_archive(archive)
    flight = evaluation["execution"]["episode"]
    landing = flight["run"]["manifest"]["summary"].get("landing")
    outcome = finish_outcome(decisions, flight["final_state"], steps, landing)
    proof = dict(archived_proof, archive=str(archive), archive_sha256=digest(archive))
    _verify_archive(archive, expected_inputs, outcome, steps, proof)
    return dict(outcome=outcome, steps=steps, proof=proof)


def _evaluate_row(job):
    (runtime, cell, phase, arms, rows_dir, captures_dir, stage_path, stage_sha256,
     source_hashes, runtime_sha256, weights_sha256) = job
    ex = pool_executor(runtime)
    offset = offset_for(cell, phase)
    origin = cell["origin"]
    stem = f"{origin}--{phase}"
    row_path = Path(rows_dir) / f"{stem}.json"
    stage_path = Path(stage_path)
    if digest(stage_path) != stage_sha256:
        raise ValueError(f"stage manifest changed during collection: {stage_path}")
    path = Path(cell["path"]).resolve(strict=True)
    if digest(path) != cell["sha256"]:
        raise ValueError(f"declared origin changed at {path}")
    stage_sha = stage_sha256

    def flight_for(arm):
        schedule = _validate_arm(arm)
        weight_sha = weights_sha256.get(arm)
        if schedule["kind"] == "learned":
            if _WORKER_WEIGHTS is None or arm not in _WORKER_WEIGHTS:
                raise ValueError(f"missing frozen policy weights for {arm}")
            if _value_sha256(_WORKER_WEIGHTS[arm]) != weight_sha:
                raise ValueError(f"learned policy changed after stage declaration: {arm}")
        arm_binding_path = Path(captures_dir) / f"{stem}--{arm}.binding.json"
        archive = Path(captures_dir) / f"{stem}--{arm}.tar.gz"
        state_path = Path(captures_dir) / f"{stem}--{arm}.flight.json"
        arm_binding = dict(
            schema="airborne-pass-arm-binding-v1", stage_sha256=stage_sha,
            origin=origin, family=cell["family"], phase=phase, offset=offset, arm=arm,
            strategy=schedule, weights_sha256=weight_sha,
            scenario=dict(path=str(path), sha256=cell["sha256"]),
            runtime=dict(path=str(Path(runtime).resolve(strict=True)), sha256=runtime_sha256),
            declared_inputs=source_hashes,
        )
        _write_or_match(arm_binding_path, arm_binding)
        expected = dict(schema="airborne-pass-flight-v1", origin=origin, family=cell["family"],
                        phase=phase, offset=offset, arm=arm)
        capture_files = [*map(Path, source_hashes), stage_path, arm_binding_path]
        inputs = _expected_inputs(source_hashes, runtime, runtime_sha256, cell,
                                  stage_path, stage_sha, arm_binding_path)

        if state_path.exists() or state_path.is_symlink():
            result = _load_flight_state(state_path, expected, arm_binding_path, archive, inputs)
            return dict(outcome=result["outcome"], steps=result["steps"], proof=result["proof"])
        if archive.exists() or archive.is_symlink():
            result = _recover_orphan_archive(archive, inputs)
            state = dict(expected, arm_binding_sha256=digest(arm_binding_path), input_hashes=inputs,
                         outcome=result["outcome"], steps=result["steps"], proof=result["proof"])
            _atomic_write(state_path, state)
            return result

        decision, single = _decision_for(arm, schedule, _WORKER_WEIGHTS)
        outcome, steps = drive(ex, cell, offset, decision, files=capture_files,
                              single_decision_baseline=single)
        if digest(stage_path) != stage_sha:
            raise ValueError(f"stage manifest changed during flight: {stage_path}")
        if digest(path) != cell["sha256"]:
            raise ValueError(f"declared origin changed during flight: {path}")
        decision, single = _decision_for(arm, schedule, _WORKER_WEIGHTS)
        with TemporaryDirectory(prefix=".airborne-pass-", dir=captures_dir) as temporary:
            pending_archive = Path(temporary) / "flight.tar.gz"
            proof = seal(ex, cell, offset, decision, (outcome, steps), capture_files, pending_archive,
                         single_decision_baseline=single)
            if proof.get("archive") != str(pending_archive) or not pending_archive.is_file():
                raise ValueError(f"seal did not produce its declared capture archive: {pending_archive}")
            try:
                os.link(pending_archive, archive)
            except FileExistsError:
                # A concurrent collector may have installed the same complete archive.
                result = _recover_orphan_archive(archive, inputs)
                state = dict(expected, arm_binding_sha256=digest(arm_binding_path), input_hashes=inputs,
                             outcome=result["outcome"], steps=result["steps"], proof=result["proof"])
                _atomic_write(state_path, state)
                return result
        proof = dict(proof, archive=str(archive))
        state = dict(expected, arm_binding_sha256=digest(arm_binding_path), input_hashes=inputs,
                     outcome=outcome, steps=steps, proof=proof)
        _atomic_write(state_path, state)
        return dict(outcome=outcome, steps=steps, proof=proof)

    expected_row = dict(origin=origin, family=cell["family"], phase=phase, offset=offset)
    if row_path.exists() or row_path.is_symlink():
        row = _read_json_file(row_path)
        if any(row.get(key) != value for key, value in expected_row.items()):
            raise ValueError(f"saved row belongs to another stage or cell: {row_path}")
        strategies = row.get("strategies")
        if not isinstance(strategies, dict) or set(strategies) != set(arms):
            raise ValueError(f"saved row has a different arm set: {row_path}")
        for arm in arms:
            if strategies[arm] != flight_for(arm):
                raise ValueError(f"saved row differs from its sealed flight: {row_path}")
        return dict(expected_row, strategies={arm: strategies[arm] for arm in arms})

    strategies = {arm: flight_for(arm) for arm in arms}
    row = dict(expected_row, strategies=strategies)
    _atomic_write(row_path, row)
    return row


def _cell_payload(cell):
    payload = dict(cell)
    for key in ("origin", "family", "path", "sha256"):
        if key not in payload:
            raise ValueError(f"cell is missing required field {key}")
    if not isinstance(payload["origin"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", payload["origin"]):
        raise ValueError(f"unsafe cell origin: {payload['origin']!r}")
    payload["path"] = str(Path(payload["path"]).resolve(strict=True))
    if digest(payload["path"]) != payload["sha256"]:
        raise ValueError(f"declared origin changed at {payload['path']}")
    json.dumps(payload, allow_nan=False)
    return payload


def collect(rows_dir, captures_dir, cells, phases, arms, runtime, weights, bindings_files, workers):
    """Return ordered eval-worker rows for a unique, create-only stage directory pair.

    A completed flight can resume only when its arm binding, captured input map,
    proof, and archive digest still agree. A complete atomically installed
    archive without its record can rebuild that record from the packed proof.
    """
    if not __debug__:
        raise RuntimeError("flight replay assertions must be enabled")
    if type(workers) is not int or workers < 1:
        raise ValueError("workers must be a positive integer")
    phase_names = list(phases)
    if len(set(phase_names)) != len(phase_names) or any(name not in PHASES for name in phase_names):
        raise ValueError("phases must be distinct names from handoff_value_study.PHASES")
    arm_names = list(arms)
    if not arm_names or len(set(arm_names)) != len(arm_names):
        raise ValueError("arms must be a nonempty ordered sequence without duplicates")
    schedules = {arm: _validate_arm(arm) for arm in arm_names}
    cell_list = [_cell_payload(cell) for cell in cells]
    origins = [cell["origin"] for cell in cell_list]
    if len(set(origins)) != len(origins):
        raise ValueError("cells must have unique origins")
    for cell in cell_list:
        for phase in phase_names:
            offset_for(cell, phase)

    learned = [arm for arm in arm_names if schedules[arm]["kind"] == "learned"]
    weight_map, weight_paths, weight_source_hashes = _weights_from(weights) if learned else (None, (), {})
    for arm in learned:
        if weight_map is None or arm not in weight_map:
            raise ValueError(f"missing frozen policy weights for {arm}")
    file_paths = []
    for item in (*bindings_files, *weight_paths):
        path = Path(item).resolve(strict=True)
        if path not in file_paths:
            file_paths.append(path)
    source_hashes = bindings(file_paths)
    for path, checksum in weight_source_hashes.items():
        if source_hashes.get(path) != checksum:
            raise ValueError(f"weights changed during stage setup: {path}")
    weights_sha256 = {arm: _value_sha256(weight_map[arm]) for arm in learned}

    runtime_path = Path(runtime).resolve(strict=True)
    runtime_sha256 = digest(runtime_path)
    rows_path, captures_path = Path(rows_dir), Path(captures_dir)
    rows_path.mkdir(parents=True, exist_ok=True)
    captures_path.mkdir(parents=True, exist_ok=True)
    rows_path, captures_path = rows_path.resolve(strict=True), captures_path.resolve(strict=True)
    if rows_path == captures_path:
        raise ValueError("rows_dir and captures_dir must be separate stage directories")

    offsets = [{"origin": cell["origin"], "phase": phase, "offset": offset_for(cell, phase)}
               for cell in cell_list for phase in phase_names]
    stage = dict(schema="airborne-pass-stage-v1",
                 rows_dir=str(rows_path), captures_dir=str(captures_path),
                 runtime=dict(path=str(runtime_path), sha256=runtime_sha256),
                 bindings=source_hashes, phases=phase_names, arms=arm_names,
                 weights_sha256=weights_sha256, cells=cell_list, phase_offsets=offsets)
    stage_path = rows_path / "stage.json"
    _write_or_match(stage_path, stage)
    stage_sha256 = digest(stage_path)
    init_worker()
    jobs = [(str(runtime_path), cell, phase, arm_names, str(rows_path), str(captures_path),
             str(stage_path), stage_sha256, source_hashes, runtime_sha256, weights_sha256)
            for cell in cell_list for phase in phase_names]
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn"),
                             initializer=_worker_init, initargs=(weights if learned else None,)) as pool:
        rows = list(pool.map(_evaluate_row, jobs))
    if bindings(file_paths) != source_hashes or digest(runtime_path) != runtime_sha256:
        raise ValueError("declared flight inputs changed during airborne-pass collection")
    if digest(stage_path) != stage_sha256:
        raise ValueError(f"stage manifest changed during collection: {stage_path}")
    return rows
