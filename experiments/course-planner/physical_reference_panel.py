"""Capture and verify the frozen physical-reference candidate panel."""

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
import fcntl
import hashlib
import importlib
import json
import math
from pathlib import Path
import re
import sys
import time


ARMS = ("A-419", "A-773", "A-947", "B-419", "B-773", "B-947",
        "C-419", "C-773", "C-947", "constant")
EXPECTED_PANEL_ROUTES = 72
EXPECTED_REGRESSION_ROUTES = 30
PROOF_SCHEMA = "physical-transfer-proof-v1"
ORIGINAL_RUNNER_SHA256 = "776dd837f523322e1152e21755f927bf01abf5b93bb507e963fa6116092432ef"
ORIGINAL_RUNNER_RELATIVE = Path("runner-snapshots/physical_reference_panel.original.py")
RUNNER_INPUTS = (
    "executor.py",
    "landing_objective.py",
    "physical_reference_development.py",
    "physical_reference_fit.py",
    "physical_reference_flight.py",
    "physical_reference_policy.py",
    "transfer_evidence.py",
    "transfer_qualification.py",
)

_MODULES = None
_NATIVE = None
_ACTORS = None
_WORKER_CONFIG = None


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _json(path):
    return json.loads(Path(path).read_bytes())


def _resolve_regular(path):
    path = Path(path).expanduser()
    if path.is_symlink():
        raise ValueError(f"input must not be a symlink: {path}")
    resolved = path.resolve(strict=True)
    if not resolved.is_file():
        raise ValueError(f"input must be a regular file: {resolved}")
    return resolved


def _configure_source(source):
    """Load the qualification modules from the frozen source tree."""
    global _MODULES
    source = Path(source).expanduser().resolve(strict=True)
    if not source.is_dir():
        raise ValueError(f"frozen experiment source is not a directory: {source}")
    expected = source / "physical_reference_flight.py"
    if not expected.is_file():
        raise FileNotFoundError(f"frozen source lacks {expected.name}: {source}")
    source_text = str(source)
    if source_text in sys.path:
        sys.path.remove(source_text)
    sys.path.insert(0, source_text)

    names = (
        "executor",
        "landing_objective",
        "physical_reference_flight",
        "physical_reference_policy",
        "physical_reference_fit",
        "physical_reference_development",
        "transfer_evidence",
        "transfer_qualification",
    )
    modules = {name: importlib.import_module(name) for name in names}
    for name, module in modules.items():
        if Path(module.__file__).resolve().parent != source:
            raise ValueError(f"{name} did not load from the frozen source tree")
    _MODULES = modules
    return source


def _checkpoint_payload_sha256(checkpoint):
    payload = dict(checkpoint)
    payload.pop("payload_sha256", None)
    encoded = json.dumps(
        payload, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _arm_seed(arm):
    stage, seed = arm.split("-", 1)
    return stage, int(seed)


def _validate_freeze(freeze_path, routes_path, source, native_override=None):
    freeze_path = _resolve_regular(freeze_path)
    routes_path = _resolve_regular(routes_path)
    freeze = _json(freeze_path)
    routes_raw = routes_path.read_bytes()
    if not isinstance(freeze, dict) or set(freeze.get("checkpoints", {})) != set(ARMS) - {"constant"}:
        raise ValueError("freeze.json must name exactly the nine registered checkpoints")
    if hashlib.sha256(routes_raw).hexdigest() != freeze.get("routes_sha256"):
        raise ValueError("routes.json does not match the frozen route-list hash")
    if not isinstance(freeze.get("native"), dict):
        raise ValueError("freeze.json has no native runtime binding")

    native_record = freeze["native"]
    native_path = _resolve_regular(native_override or native_record.get("path", ""))
    if _sha256(native_path) != native_record.get("sha256"):
        raise ValueError("native runtime SHA-256 differs from freeze.json")

    modules = _MODULES
    fit = modules["physical_reference_fit"]
    policy = modules["physical_reference_policy"]
    source_hashes = fit._source_bindings()
    if set(source_hashes) != set(fit.SOURCE_FILES):
        raise ValueError("frozen source binding set is incomplete")

    validated_arms = {}
    qualification_path = None
    for arm in sorted(set(ARMS) - {"constant"}):
        record = freeze["checkpoints"][arm]
        if not isinstance(record, dict):
            raise ValueError(f"freeze checkpoint record for {arm} is malformed")
        checkpoint_path = _resolve_regular(record.get("path", ""))
        actor_path = _resolve_regular(record.get("actor_path", ""))
        checkpoint_sha = _sha256(checkpoint_path)
        actor_sha = _sha256(actor_path)
        if checkpoint_sha != record.get("sha256"):
            raise ValueError(f"checkpoint hash differs from freeze.json for {arm}")
        if actor_sha != record.get("actor_sha256"):
            raise ValueError(f"compact actor hash differs from freeze.json for {arm}")

        checkpoint = _json(checkpoint_path)
        actor = _json(actor_path)
        if checkpoint.get("schema") != fit.CHECKPOINT_SCHEMA:
            raise ValueError(f"unsupported checkpoint schema for {arm}")
        if _checkpoint_payload_sha256(checkpoint) != checkpoint.get("payload_sha256"):
            raise ValueError(f"checkpoint payload hash differs for {arm}")
        stage, seed = _arm_seed(arm)
        if (checkpoint.get("seed") != seed
                or checkpoint.get("flights_completed_in_fit") != fit.FLIGHTS_PER_FIT
                or checkpoint.get("flight_budget") != fit.FLIGHTS_PER_FIT
                or checkpoint.get("contract") != fit._input_contract()):
            raise ValueError(f"checkpoint training contract differs for {arm}")
        expected_cumulative = fit.FLIGHTS_PER_FIT if stage == "A" else 2 * fit.FLIGHTS_PER_FIT
        expected_updates = fit.PPO_UPDATES if stage == "A" else 2 * fit.PPO_UPDATES
        if (checkpoint.get("cumulative_flights") != expected_cumulative
                or checkpoint.get("updates") != expected_updates):
            raise ValueError(f"checkpoint budget or update count differs for {arm}")
        bindings = checkpoint.get("bindings", {})
        if (bindings.get("sources") != source_hashes
                or bindings.get("native", {}).get("sha256") != native_record["sha256"]):
            raise ValueError(f"checkpoint source or native bindings differ for {arm}")
        qualification = bindings.get("qualification", {})
        if qualification.get("sha256") != freeze.get("qualification_sha256"):
            raise ValueError(f"checkpoint qualification binding differs for {arm}")
        current_qualification = _resolve_regular(qualification.get("path", ""))
        if _sha256(current_qualification) != qualification.get("sha256"):
            raise ValueError(f"qualification file changed for {arm}")
        if qualification_path is None:
            qualification_path = current_qualification
        elif current_qualification != qualification_path:
            raise ValueError("frozen checkpoints refer to different qualifications")

        if (actor.get("arm") != arm
                or actor.get("checkpoint_sha256") != checkpoint_sha
                or actor.get("weights") != checkpoint.get("weights")):
            raise ValueError(f"compact actor does not match its checkpoint for {arm}")
        # Exercise the standard restored-checkpoint path before any flight.
        fit.evaluation_decider(checkpoint_path)
        policy.PhysicalReferencePolicy.restored(actor["weights"])
        validated_arms[arm] = {
            "checkpoint_path": checkpoint_path,
            "checkpoint_sha256": checkpoint_sha,
            "actor_path": actor_path,
            "actor_sha256": actor_sha,
            "actor": actor,
            "seed": seed,
            "stage": stage,
            "manifest_sha256": record.get("manifest_sha256"),
        }

    if not isinstance(freeze.get("qualification_sha256"), str):
        raise ValueError("freeze.json lacks qualification identity")
    qualification = _json(qualification_path)
    if (qualification.get("qualified") is not True
            or qualification.get("native_sha256") != native_record["sha256"]):
        raise ValueError("frozen physical-reference qualification is invalid")

    try:
        constant_height = float(freeze["constant_height_m"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("freeze.json constant_height_m must be numeric") from error
    if not math.isfinite(constant_height) or not 30 <= constant_height <= 320:
        raise ValueError("frozen constant height is outside the physical action range")
    if constant_height != 30.0:
        raise ValueError("the registered constant candidate must request exactly 30 m")
    return {
        "freeze_path": freeze_path,
        "freeze_sha256": _sha256(freeze_path),
        "routes_path": routes_path,
        "routes_sha256": hashlib.sha256(routes_raw).hexdigest(),
        "freeze": freeze,
        "native_path": native_path,
        "native_sha256": native_record["sha256"],
        "qualification_path": qualification_path,
        "qualification_sha256": freeze.get("qualification_sha256"),
        "source": source,
        "source_hashes": source_hashes,
        "arms": validated_arms,
        "constant_height_m": constant_height,
    }


def _validate_routes(routes_path, routes_sha256):
    rows = _json(routes_path)
    if not isinstance(rows, list):
        raise ValueError("routes.json must contain an array")
    ids = set()
    validated = []
    panel = regression = 0
    flight = _MODULES["physical_reference_flight"]
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"route {index} must be an object")
        route_id = row.get("id")
        if (not isinstance(route_id, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", route_id)
                or route_id in {".", ".."}):
            raise ValueError(f"route {index} has an unsafe id")
        if route_id in ids:
            raise ValueError(f"duplicate route id: {route_id}")
        ids.add(route_id)
        group = row.get("group")
        if group not in {"panel", "regression"}:
            raise ValueError(f"route {route_id} has an unsupported group")
        panel += group == "panel"
        regression += group == "regression"
        distance, elevation = row.get("distance_m"), row.get("elevation_m")
        if (isinstance(distance, bool) or not isinstance(distance, (int, float))
                or not math.isfinite(float(distance)) or float(distance) <= 0
                or isinstance(elevation, bool) or not isinstance(elevation, (int, float))
                or not math.isfinite(float(elevation))):
            raise ValueError(f"route {route_id} has invalid geometry")
        scenario_path = _resolve_regular(row.get("scenario", ""))
        scenario_sha = _sha256(scenario_path)
        if scenario_sha != row.get("scenario_sha256"):
            raise ValueError(f"scenario hash differs from routes.json for {route_id}")
        scenario = _json(scenario_path)
        dx, dy = flight.geometry(scenario)
        if (not math.isclose(abs(dx), float(distance), rel_tol=0, abs_tol=1e-8)
                or not math.isclose(dy, float(elevation), rel_tol=0, abs_tol=1e-8)):
            raise ValueError(f"scenario geometry differs from route manifest for {route_id}")
        validated.append({
            **row,
            "id": route_id,
            "distance_m": float(distance),
            "elevation_m": float(elevation),
            "scenario": scenario_path,
            "scenario_sha256": scenario_sha,
            "scenario_data": scenario,
        })
    if panel != EXPECTED_PANEL_ROUTES or regression != EXPECTED_REGRESSION_ROUTES:
        raise ValueError(
            f"route groups must contain {EXPECTED_PANEL_ROUTES} panel and "
            f"{EXPECTED_REGRESSION_ROUTES} regression routes; got {panel} and {regression}"
        )
    if len(validated) != EXPECTED_PANEL_ROUTES + EXPECTED_REGRESSION_ROUTES:
        raise ValueError("route list contains unexpected rows")
    for route in validated:
        route["routes_sha256"] = routes_sha256
    return validated


def _input_files(config, route, arm):
    paths = [
        config["freeze_path"],
        config["routes_path"],
        route["scenario"],
        config["qualification_path"],
        Path(__file__).resolve(strict=True),
        *(config["source"] / name for name in RUNNER_INPUTS),
    ]
    if arm != "constant":
        paths.append(config["arms"][arm]["actor_path"])
    return tuple(paths)


def _expected_input_hashes(native, input_files):
    hashes, _identity = _MODULES["transfer_evidence"]._input_hashes(native, input_files)
    return hashes


def _expected_base_hashes(native, config):
    paths = (
        config["freeze_path"],
        config["routes_path"],
        config["qualification_path"],
        Path(__file__).resolve(strict=True),
        *(config["source"] / name for name in RUNNER_INPUTS),
    )
    return _expected_input_hashes(native, paths)


def _expected_route_hashes(base_hashes, config, route, arm):
    hashes = dict(base_hashes)
    hashes[str(route["scenario"])] = route["scenario_sha256"]
    if arm != "constant":
        actor = config["arms"][arm]
        hashes[str(actor["actor_path"])] = actor["actor_sha256"]
    return hashes


def _recorded_bindings_match(recorded, expected):
    if not isinstance(recorded, list):
        return False
    actual = {}
    for row in recorded:
        if not isinstance(row, dict):
            return False
        path, digest = row.get("path"), row.get("sha256")
        if not isinstance(path, str) or not isinstance(digest, str) or path in actual:
            return False
        actual[path] = digest
    return actual == expected


def _read_verified_archive(path, expected_inputs, scenario, legacy_runner=None):
    archive_path = _resolve_regular(path)
    parsed = _MODULES["transfer_qualification"]._read_transfer_archive(
        archive_path, schema=PROOF_SCHEMA
    )
    proof = parsed["proof.json"]
    evaluation = parsed["evaluation.json"]
    if parsed["scenario.json"] != scenario or evaluation.get("scenario") != scenario:
        raise ValueError(f"archive scenario differs from frozen route: {archive_path}")
    proof_inputs = proof.get("input_files")
    evaluation_inputs = evaluation.get("evidence_before", {}).get("input_files")
    accepted_inputs = expected_inputs
    runner_binding = "current"
    if not _recorded_bindings_match(proof_inputs, expected_inputs):
        runner_path = str(Path(__file__).resolve(strict=True))
        if legacy_runner is None or _sha256(legacy_runner) != ORIGINAL_RUNNER_SHA256:
            raise ValueError(f"archive proof inputs differ from current frozen inputs: {archive_path}")
        legacy_inputs = dict(expected_inputs)
        legacy_inputs[runner_path] = ORIGINAL_RUNNER_SHA256
        if not _recorded_bindings_match(proof_inputs, legacy_inputs):
            raise ValueError(f"archive inputs do not match current or snapshotted runner: {archive_path}")
        accepted_inputs = legacy_inputs
        runner_binding = "verified_original_runner_snapshot"
    if not _recorded_bindings_match(evaluation_inputs, accepted_inputs):
        raise ValueError(f"archive evaluator inputs differ from current frozen inputs: {archive_path}")
    if (proof.get("neutral_replay_passes") != 3
            or proof.get("integrity_passed") is not True
            or proof.get("controller_reconstruction") is not True
            or proof.get("planner_reconstruction") is not True
            or proof.get("physical_replay") is not True):
        raise ValueError(f"archive lacks the complete physical proof: {archive_path}")
    parsed["_panel_runner_binding"] = runner_binding
    return parsed


def _archive_candidates(directory, route_id):
    yield directory / f"{route_id}.tar.gz"
    for index in range(1, 10000):
        yield directory / f"{route_id}.retry-{index:03d}.tar.gz"


def _receipt_candidates(directory, route_id):
    yield directory / f"{route_id}.json"
    for index in range(1, 10000):
        yield directory / f"{route_id}.retry-{index:03d}.json"


def _next_unused(candidates):
    for path in candidates:
        if not path.exists() and not path.is_symlink():
            return path
    raise RuntimeError("exhausted create-only retry names")


def _read_metrics(parsed, route):
    evaluation = parsed["evaluation.json"]
    outcome = parsed["outcome.json"]
    metrics, _heights, _powered = _MODULES["physical_reference_development"].inspect(evaluation)
    transitions = parsed["transitions.json"]
    requested = [row.get("action") for row in transitions]
    if (not requested or any(isinstance(value, bool) or not isinstance(value, (int, float))
                             or not math.isfinite(float(value)) for value in requested)):
        raise ValueError("sealed flight has no finite physical-reference requests")
    landed = metrics["physical"] == "landed_on_target" and metrics["mission"] == "success"
    if (outcome.get("landed") is not landed
            or evaluation.get("verified_target_landing") is not landed
            or parsed["proof.json"].get("verified_target_landing") is not landed):
        raise ValueError("physical and mission landing outcomes disagree")
    if metrics["terminal_tick"] != (outcome.get("handoff") or {}).get("physics_step"):
        raise ValueError("native handoff differs from the recorded terminal phase")
    metrics["handoff"] = outcome.get("handoff")
    phase_at_tick = {
        update["physics_step"]: update["frame"]["metrics"].get(
            "transfer.phase", update["frame"]["phase"]
        )
        for update in evaluation["execution"]["controller_updates"]
    }
    for transition in transitions:
        tick = transition["status"]["tick"]
        if tick and phase_at_tick.get(tick) != "boost":
            raise ValueError(f"height request at tick {tick} was outside native boost")
    landing = evaluation["execution"]["episode"]["run"]["manifest"]["summary"].get("landing")
    metrics["cost_kg"] = _MODULES["landing_objective"].cost_kg(outcome)
    samples = evaluation["execution"]["episode"]["run"]["samples"]
    metrics["sampled_peak_above_higher_pad_m"] = (
        max(sample["observation"]["height_above_target_m"] for sample in samples)
        - max(0.0, -route["elevation_m"])
        if samples else None
    )
    if landing is None and metrics["abs_center_m"] is not None:
        raise ValueError("landing center metric exists without a touchdown record")
    return metrics, requested, landed


def _receipt(config, route, arm, archive_path, parsed, rejected_archives=()):
    metrics, requested, landed = _read_metrics(parsed, route)
    proof = parsed["proof.json"]
    runner_path = str(Path(__file__).resolve(strict=True))
    runner_sha256 = next(
        (item["sha256"] for item in proof.get("input_files", [])
         if item.get("path") == runner_path),
        None,
    )
    bound_inputs = {
        item["path"]: item["sha256"]
        for item in proof.get("input_files", [])
        if isinstance(item, dict) and isinstance(item.get("path"), str)
    }
    archive_path = Path(archive_path).resolve(strict=True)
    actor = config["arms"].get(arm)
    checkpoint_id = None if arm == "constant" else arm
    checkpoint_sha = None if actor is None else actor["checkpoint_sha256"]
    actor_sha = None if actor is None else actor["actor_sha256"]
    landing = {
        "verified_landing": landed,
        "fuel_kg": metrics["fuel_kg"] if landed else None,
        "time_s": metrics["time_s"] if landed else None,
        "abs_center_m": metrics["abs_center_m"] if landed else None,
    }
    return {
        "schema": "physical-reference-candidate-receipt-v2",
        "arm": arm,
        "policy": "constant_physical_reference" if arm == "constant" else "frozen_checkpoint_actor",
        "route": {
            "id": route["id"],
            "group": route["group"],
            "distance_m": route["distance_m"],
            "elevation_m": route["elevation_m"],
            "scenario_path": str(route["scenario"]),
            "scenario_sha256": route["scenario_sha256"],
            "routes_sha256": route["routes_sha256"],
        },
        "inputs": {
            "freeze_path": str(config["freeze_path"]),
            "freeze_sha256": config["freeze_sha256"],
            "routes_path": str(config["routes_path"]),
            "routes_sha256": config["routes_sha256"],
            "checkpoint_id": checkpoint_id,
            "checkpoint_sha256": checkpoint_sha,
            "actor_path": None if actor is None else str(actor["actor_path"]),
            "actor_sha256": actor_sha,
            "native_path": str(config["native_path"]),
            "native_sha256": config["native_sha256"],
            "qualification_path": str(config["qualification_path"]),
            "qualification_sha256": config["qualification_sha256"],
            "physical_reference_source_hashes": config["source_hashes"],
        },
        "outcome": {
            **landing,
            "physical": metrics["physical"],
            "mission": metrics["mission"],
            "fuel_kg": metrics["fuel_kg"],
            "time_s": metrics["time_s"],
            "abs_center_m": metrics["abs_center_m"],
            "cost_kg": metrics["cost_kg"],
            "terminal_tick": metrics["terminal_tick"],
            "handoff": metrics["handoff"],
            "sampled_peak_above_higher_pad_m": metrics[
                "sampled_peak_above_higher_pad_m"
            ],
        },
        "requests": {
            "units": "m above the higher pad",
            "count": len(requested),
            "launch_height_m": float(requested[0]),
            "min_height_m": float(min(requested)),
            "max_height_m": float(max(requested)),
        },
        "phase_sequence": [
            {"physics_step": int(tick), "phase": phase}
            for tick, phase in metrics["phases"]
        ],
        "proof": {
            "schema": proof.get("schema"),
            "verified_target_landing": proof.get("verified_target_landing"),
            "integrity_passed": proof.get("integrity_passed"),
            "physical_replay": proof.get("physical_replay"),
            "controller_reconstruction": proof.get("controller_reconstruction"),
            "planner_reconstruction": proof.get("planner_reconstruction"),
            "neutral_replay_passes": proof.get("neutral_replay_passes"),
            "commands_sha256": proof.get("commands_sha256"),
            "physical_sha256": proof.get("physical_sha256"),
            "member_sha256": proof.get("member_sha256"),
            "input_file_count": len(proof.get("input_files", [])),
            "bound_input_ids": {
                "freeze": {"path": str(config["freeze_path"]), "sha256": bound_inputs.get(str(config["freeze_path"]))},
                "routes": {"path": str(config["routes_path"]), "sha256": bound_inputs.get(str(config["routes_path"]))},
                "scenario": {"path": str(route["scenario"]), "sha256": bound_inputs.get(str(route["scenario"]))},
                "checkpoint_sha256": checkpoint_sha,
                "compact_actor_sha256": actor_sha,
                "native": {"path": str(config["native_path"]), "sha256": bound_inputs.get(str(config["native_path"]))},
                "qualification": {"path": str(config["qualification_path"]), "sha256": bound_inputs.get(str(config["qualification_path"]))},
                "physical_reference_source_hashes": config["source_hashes"],
            },
            "capture_runner_sha256": runner_sha256,
            "runner_binding": parsed.get("_panel_runner_binding", "current"),
        },
        "archive": {
            "path": str(archive_path),
            "sha256": _sha256(archive_path),
            "bytes": archive_path.stat().st_size,
        },
        "rejected_prior_archives": list(rejected_archives),
        "units": {
            "distance": "m",
            "elevation": "m, target minus source",
            "height_request": "m above the higher pad",
            "sampled_peak": "m above the higher pad",
            "fuel": "kg",
            "time": "s",
            "center_error": "m",
        },
    }


def _write_new_or_match(path, value):
    path = Path(path)
    encoded = json.dumps(value, allow_nan=False, sort_keys=True, indent=2) + "\n"
    if path.exists() or path.is_symlink():
        if path.is_symlink() or not path.is_file():
            return False
        try:
            return json.loads(path.read_text(encoding="utf-8")) == value
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False
    with path.open("x", encoding="utf-8") as stream:
        stream.write(encoded)
    return True


def _store_receipt(directory, route_id, value):
    for path in _receipt_candidates(directory, route_id):
        if path.exists() or path.is_symlink():
            if _write_new_or_match(path, value):
                return path
            continue
        if _write_new_or_match(path, value):
            return path
    raise RuntimeError(f"could not write create-only receipt for {route_id}")


def _find_archive(archive_dir, route, expected_inputs, legacy_runner=None):
    invalid = []
    for path in _archive_candidates(archive_dir, route["id"]):
        if not path.exists() and not path.is_symlink():
            return path, None, invalid
        try:
            parsed = _read_verified_archive(
                path, expected_inputs, route["scenario_data"], legacy_runner
            )
        except Exception as error:
            invalid.append({
                "path": str(path),
                "reason": str(error),
                "sha256": _sha256(path) if path.is_file() and not path.is_symlink() else None,
            })
            continue
        return path, parsed, invalid
    raise RuntimeError(f"could not select archive path for route {route['id']}")


def _ensure_directory(path):
    path = Path(path).expanduser()
    if path.is_symlink():
        raise ValueError(f"output directory must not be a symlink: {path}")
    path.mkdir(parents=True, exist_ok=True)
    if not path.is_dir():
        raise ValueError(f"output path is not a directory: {path}")
    return path.resolve(strict=True)


@contextmanager
def _run_lock(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"runner lock path must not be a symlink: {path}")
    with path.open("a+") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("another physical-reference panel runner holds the lock") from error
        yield
        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _worker_init(source, native_path, actor_paths, config):
    global _NATIVE, _ACTORS, _WORKER_CONFIG
    _configure_source(source)
    import torch

    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    _NATIVE = _MODULES["executor"].native_module(native_path)
    _ACTORS = {arm: _json(path) for arm, path in actor_paths.items()}
    _WORKER_CONFIG = config


def _capture_job(job):
    arm = job["arm"]
    route = job["route"]
    archive_path = Path(job["archive_path"])
    archive_dir = archive_path.parent
    archive_name = archive_path.name[:-len(".tar.gz")]
    if arm == "constant":
        height = job["constant_height_m"]

        def decider_factory():
            return lambda _state: height
    else:
        actor = _ACTORS[arm]

        def decider_factory():
            return _MODULES["physical_reference_policy"].make_evaluation_callback(actor)

    _MODULES["physical_reference_development"].archive_capture(
        _NATIVE,
        archive_dir,
        archive_name,
        route["scenario"],
        decider_factory,
        tuple(Path(path) for path in job["extra_inputs"]),
    )
    parsed = _read_verified_archive(
        archive_path,
        job["expected_inputs"],
        route["scenario_data"],
        job.get("legacy_runner"),
    )
    receipt = _receipt(
        _WORKER_CONFIG,
        route,
        arm,
        archive_path,
        parsed,
        job["rejected_archives"],
    )
    receipt_path = _store_receipt(Path(job["receipt_path"]).parent, route["id"], receipt)
    return {
        "arm": arm,
        "route_id": route["id"],
        "receipt_path": str(receipt_path),
        "archive_path": str(archive_path),
        "archive_sha256": receipt["archive"]["sha256"],
        "verified_landing": receipt["outcome"]["verified_landing"],
    }


def _write_summary(output, config, receipts):
    panel = {arm: {} for arm in ARMS}
    regression = {arm: {} for arm in ARMS}
    by_arm = {arm: {"panel": [], "regression": []} for arm in ARMS}
    for (arm, route_id), item in sorted(receipts.items()):
        receipt = item["receipt"]
        group = receipt["route"]["group"]
        target = panel if group == "panel" else regression
        outcome = receipt["outcome"]
        if outcome["verified_landing"]:
            target[arm][route_id] = {
                "verified_landing": True,
                "fuel_kg": outcome["fuel_kg"],
                "time_s": outcome["time_s"],
                "abs_center_m": outcome["abs_center_m"],
            }
        else:
            target[arm][route_id] = {"verified_landing": False}
        by_arm[arm][group].append({
            "route_id": route_id,
            "receipt_path": item["receipt_path"],
            "archive_path": receipt["archive"]["path"],
            "archive_sha256": receipt["archive"]["sha256"],
            "verified_landing": outcome["verified_landing"],
        })

    expected = len(ARMS) * (EXPECTED_PANEL_ROUTES + EXPECTED_REGRESSION_ROUTES)
    if len(receipts) != expected:
        raise ValueError(f"refusing summary with {len(receipts)} of {expected} captures")
    for arm in ARMS:
        if len(panel[arm]) != EXPECTED_PANEL_ROUTES or len(regression[arm]) != EXPECTED_REGRESSION_ROUTES:
            raise ValueError(f"incomplete route outcomes for {arm}")

    common = {
        "schema": "physical-reference-candidate-panel-v1",
        "freeze_sha256": config["freeze_sha256"],
        "routes_sha256": config["routes_sha256"],
        "native_sha256": config["native_sha256"],
        "capture_count": expected,
        "arm_order": list(ARMS),
        "route_counts": {"panel": EXPECTED_PANEL_ROUTES, "regression": EXPECTED_REGRESSION_ROUTES},
    }
    outputs = {
        "candidate-panel-outcomes.json": panel,
        "candidate-regression-outcomes.json": regression,
        "index.json": {**common, "arms": by_arm},
    }
    failure_path = output / "candidate-failures.json"
    if failure_path.is_file() and not failure_path.is_symlink():
        prior = _json(failure_path)
        failures = prior.get("failures", []) if isinstance(prior, dict) else []
        if (len(failures) == expected
                and all(row.get("error") == "KeyError: 'handoff'" for row in failures)):
            outputs["candidate-failure-resolution.json"] = {
                "schema": "physical-reference-candidate-failure-resolution-v1",
                "initial_failure_record": str(failure_path.resolve(strict=True)),
                "initial_failure_record_sha256": _sha256(failure_path),
                "classification": "receipt_extraction_error_after_successful_archive_verification",
                "cause": "The frozen development inspect helper returns terminal_tick but not handoff; the first wrapper indexed metrics['handoff'] after the complete seal had been written and reopened.",
                "resolution": "The corrected receipt extractor reads handoff from outcome.json. All original archives were reopened, their old runner hash was checked against the preserved byte-for-byte source snapshot, all other input bindings were checked exactly, and receipts were rebuilt without reflying.",
                "resolved_capture_count": expected,
                "preserved_runner_snapshot": str(config["legacy_runner_path"]),
                "preserved_runner_sha256": config["legacy_runner_sha256"],
                "corrected_runner_sha256": _sha256(Path(__file__).resolve(strict=True)),
            }
    for name, value in outputs.items():
        _store_summary(output, name, value)


def _store_summary(output, name, value):
    first = output / name
    stem, suffix = first.stem, first.suffix
    for index in range(0, 10000):
        path = first if index == 0 else output / f"{stem}.retry-{index:03d}{suffix}"
        if path.exists() or path.is_symlink():
            if _write_new_or_match(path, value):
                return path
            continue
        if _write_new_or_match(path, value):
            return path
    raise RuntimeError(f"could not write create-only summary {name}")


def run(args):
    source = _configure_source(args.source)
    config = _validate_freeze(args.freeze, args.routes, source, args.native)
    routes = _validate_routes(config["routes_path"], config["routes_sha256"])
    output = _ensure_directory(args.output)
    archive_root = _ensure_directory(output / "archives")
    receipt_root = _ensure_directory(output / "receipts")
    for arm in ARMS:
        _ensure_directory(archive_root / arm)
        _ensure_directory(receipt_root / arm)

    # Load the native module once here for archive reuse checks and once per worker.
    native = _MODULES["executor"].native_module(config["native_path"])
    legacy_runner = output / ORIGINAL_RUNNER_RELATIVE
    if legacy_runner.is_file() and not legacy_runner.is_symlink():
        if _sha256(legacy_runner) != ORIGINAL_RUNNER_SHA256:
            raise ValueError("preserved original runner snapshot has an unexpected hash")
        config["legacy_runner_path"] = legacy_runner
        config["legacy_runner_sha256"] = ORIGINAL_RUNNER_SHA256
    else:
        config["legacy_runner_path"] = None
        config["legacy_runner_sha256"] = None
    base_hashes = _expected_base_hashes(native, config)
    receipts = {}
    jobs = []
    errors = []
    actor_paths = {arm: str(config["arms"][arm]["actor_path"]) for arm in config["arms"]}
    worker_config = {
        "freeze_path": str(config["freeze_path"]),
        "freeze_sha256": config["freeze_sha256"],
        "routes_path": str(config["routes_path"]),
        "routes_sha256": config["routes_sha256"],
        "native_path": str(config["native_path"]),
        "native_sha256": config["native_sha256"],
        "qualification_path": str(config["qualification_path"]),
        "qualification_sha256": config["qualification_sha256"],
        "legacy_runner_path": None if config["legacy_runner_path"] is None else str(config["legacy_runner_path"]),
        "legacy_runner_sha256": config["legacy_runner_sha256"],
        "source_hashes": config["source_hashes"],
        "arms": {
            arm: {key: value for key, value in record.items() if key != "actor"}
            for arm, record in config["arms"].items()
        },
        "constant_height_m": config["constant_height_m"],
    }

    with _run_lock(output / ".panel.lock"):
        for arm in ARMS:
            for route in routes:
                input_files = _input_files(config, route, arm)
                expected_inputs = _expected_route_hashes(base_hashes, config, route, arm)
                archive_dir = archive_root / arm
                archive_path, parsed, invalid = _find_archive(
                    archive_dir, route, expected_inputs, config["legacy_runner_path"]
                )
                receipt_dir = receipt_root / arm
                if parsed is not None:
                    receipt = _receipt(config, route, arm, archive_path, parsed, invalid)
                    receipt_path = _store_receipt(receipt_dir, route["id"], receipt)
                    receipts[(arm, route["id"])] = {
                        "receipt": receipt,
                        "receipt_path": str(receipt_path),
                    }
                    continue
                receipt_path = _next_unused(_receipt_candidates(receipt_dir, route["id"]))
                extra = [str(path) for path in input_files if path != route["scenario"]]
                jobs.append({
                    "arm": arm,
                    "route": {
                        **{key: value for key, value in route.items() if key != "scenario_data"},
                        "scenario": str(route["scenario"]),
                        "scenario_data": route["scenario_data"],
                    },
                    "archive_path": str(archive_path),
                    "receipt_path": str(receipt_path),
                    "extra_inputs": extra,
                    "expected_inputs": expected_inputs,
                    "rejected_archives": invalid,
                    "legacy_runner": None if config["legacy_runner_path"] is None else str(config["legacy_runner_path"]),
                    "constant_height_m": config["constant_height_m"],
                })

        print(
            f"Verified {len(receipts)} existing candidate captures; "
            f"running {len(jobs)} of {len(ARMS) * len(routes)} captures "
            f"with {args.workers} workers",
            flush=True,
        )
        started = time.monotonic()
        if jobs:
            with ProcessPoolExecutor(
                max_workers=args.workers,
                initializer=_worker_init,
                initargs=(str(source), str(config["native_path"]), actor_paths, worker_config),
            ) as pool:
                futures = {pool.submit(_capture_job, job): job for job in jobs}
                for done, future in enumerate(as_completed(futures), start=1):
                    job = futures[future]
                    try:
                        result = future.result()
                        receipt_path = Path(result["receipt_path"])
                        receipt = _json(receipt_path)
                        receipts[(result["arm"], result["route_id"])] = {
                            "receipt": receipt,
                            "receipt_path": str(receipt_path),
                        }
                    except Exception as error:
                        errors.append({"arm": job["arm"], "route_id": job["route"]["id"],
                                       "error": f"{type(error).__name__}: {error}"})
                        print(f"FAILED {job['arm']} {job['route']['id']}: {error}", flush=True)
                    if done % 20 == 0 or done == len(jobs):
                        elapsed = time.monotonic() - started
                        rate = done / elapsed if elapsed else 0.0
                        print(f"completed {done}/{len(jobs)} new captures ({rate:.2f}/s)", flush=True)

        if errors:
            failure = output / "candidate-failures.json"
            payload = {
                "schema": "physical-reference-candidate-failures-v1",
                "freeze_sha256": config["freeze_sha256"],
                "routes_sha256": config["routes_sha256"],
                "failures": errors,
            }
            _write_new_or_match(_next_unused(_receipt_candidates(output, "candidate-failures")), payload)
            raise RuntimeError(f"{len(errors)} candidate captures failed; verified captures remain in place")
        _write_summary(output, config, receipts)
        elapsed = time.monotonic() - started
        print(f"verified all {len(receipts)} captures in {elapsed:.1f}s", flush=True)
        return len(receipts)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", type=Path, required=True)
    parser.add_argument("--routes", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True,
                        help="frozen source/experiments/course-planner directory")
    parser.add_argument("--output", type=Path, required=True,
                        help="create-only candidate output directory")
    parser.add_argument("--native", type=Path,
                        help="optional exact native runtime override; defaults to freeze.json")
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args(argv)
    if not 1 <= args.workers <= 32:
        parser.error("--workers must be between 1 and 32")
    run(args)


if __name__ == "__main__":
    main()
