"""Fixed-budget PPO fit for the native physical boost-height reference."""

import argparse
from collections.abc import Mapping
import hashlib
import json
import math
from pathlib import Path
import time

import torch

from executor import digest, native_module, read, write
from landing_objective import reward
from physical_reference_policy import (
    ACTION_MAX_M,
    ACTION_MIN_M,
    FEATURES,
    SETTINGS,
    PhysicalReferencePPO,
    make_evaluation_callback,
)

try:
    import physical_reference_flight
except ModuleNotFoundError as error:  # Adapter is a separate qualification slice.
    if error.name != "physical_reference_flight":
        raise
    physical_reference_flight = None


HERE = Path(__file__).resolve().parent
FLIGHTS_PER_FIT = 384
UPDATE_FLIGHTS = 32
PPO_UPDATES = FLIGHTS_PER_FIT // UPDATE_FLIGHTS
CHECKPOINT_SCHEMA = "physical-reference-ppo-checkpoint-v1"
SOURCE_FILES = (
    "physical_reference_fit.py",
    "physical_reference_policy.py",
    "physical_reference_flight.py",
    "executor.py",
    "landing_objective.py",
)


def _finite(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return value


def _scenario_geometry(scenario):
    if physical_reference_flight is None:
        raise RuntimeError("physical_reference_flight adapter is unavailable")
    if not isinstance(scenario, Mapping):
        raise ValueError("scenario file must contain a JSON object")
    dx, elevation = physical_reference_flight.geometry(scenario)
    return abs(_finite(dx, "scenario horizontal displacement")), _finite(
        elevation, "scenario elevation displacement"
    )


def load_route_manifest(path, *, expected_rows=FLIGHTS_PER_FIT):
    """Read and validate ordered distance/elevation/scenario draws."""
    path = Path(path).expanduser().resolve(strict=True)
    rows = read(path)
    if not isinstance(rows, list):
        raise ValueError("route manifest must be a JSON array")
    if expected_rows is not None and len(rows) != expected_rows:
        raise ValueError(
            f"route manifest must contain exactly {expected_rows} ordered rows; "
            f"got {len(rows)}"
        )

    normalized = []
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError(f"route row {index} must be an object")
        distance = _finite(row.get("distance_m"), f"route row {index} distance_m")
        elevation = _finite(row.get("elevation_m"), f"route row {index} elevation_m")
        if distance <= 0.0:
            raise ValueError(f"route row {index} distance_m must be positive")
        scenario_value = row.get("scenario")
        if not isinstance(scenario_value, str) or not scenario_value:
            raise ValueError(f"route row {index} scenario must be an absolute path")
        scenario = Path(scenario_value).expanduser()
        if not scenario.is_absolute():
            raise ValueError(f"route row {index} scenario must be an absolute path")
        scenario = scenario.resolve(strict=True)
        if not scenario.is_file():
            raise ValueError(f"route row {index} scenario must name a regular file")
        scenario_data = read(scenario)
        scenario_distance, scenario_elevation = _scenario_geometry(scenario_data)
        if not math.isclose(distance, scenario_distance, rel_tol=0.0, abs_tol=1e-8):
            raise ValueError(
                f"route row {index} distance_m differs from its scenario geometry"
            )
        if not math.isclose(elevation, scenario_elevation, rel_tol=0.0, abs_tol=1e-8):
            raise ValueError(
                f"route row {index} elevation_m differs from its scenario geometry"
            )
        normalized.append(
            {
                "distance_m": distance,
                "elevation_m": elevation,
                "scenario": str(scenario),
                "scenario_sha256": digest(scenario),
            }
        )
    return path, normalized


def _qualification_binding(path, native_path):
    path = Path(path).expanduser().resolve(strict=True)
    qualification = read(path)
    if not isinstance(qualification, Mapping):
        raise ValueError("qualification must be a JSON object")
    if qualification.get("qualified") is not True:
        raise ValueError("physical-reference flight adapter is not qualified")
    native_sha256 = qualification.get("native_sha256")
    actual_native_sha256 = digest(native_path)
    if native_sha256 != actual_native_sha256:
        raise ValueError("qualification native_sha256 does not match --native")
    return {
        "path": str(path),
        "sha256": digest(path),
        "native_sha256": native_sha256,
    }


def _source_bindings():
    bindings = {}
    missing = []
    for name in SOURCE_FILES:
        path = HERE / name
        if not path.is_file():
            missing.append(name)
        else:
            bindings[name] = digest(path)
    if missing:
        raise FileNotFoundError(
            "required fit sources are missing: " + ", ".join(missing)
        )
    return bindings


def _input_contract():
    return {
        "features": list(FEATURES),
        "action": {
            "kind": "bounded_continuous_height_m_above_higher_pad",
            "minimum_m": ACTION_MIN_M,
            "maximum_m": ACTION_MAX_M,
        },
        "settings": dict(SETTINGS),
        "flight_budget": FLIGHTS_PER_FIT,
        "update_flights": UPDATE_FLIGHTS,
        "updates": PPO_UPDATES,
        "reward": "landing_objective.reward full-flight absolute reward",
    }


def _checkpoint_payload_sha256(checkpoint):
    payload = dict(checkpoint)
    payload.pop("payload_sha256", None)
    encoded = json.dumps(
        payload, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _optimizer_encode(value):
    if isinstance(value, torch.Tensor):
        return {
            "__tensor__": value.detach().cpu().tolist(),
            "dtype": str(value.dtype),
            "shape": list(value.shape),
        }
    if isinstance(value, Mapping):
        return {str(key): _optimizer_encode(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_optimizer_encode(item) for item in value]
    if isinstance(value, list):
        return [_optimizer_encode(item) for item in value]
    return value


def _optimizer_decode(value):
    if isinstance(value, list):
        return [_optimizer_decode(item) for item in value]
    if isinstance(value, Mapping):
        if "__tensor__" in value:
            dtype = {
                "torch.float32": torch.float32,
                "torch.float64": torch.float64,
                "torch.int64": torch.int64,
                "torch.int32": torch.int32,
                "torch.uint8": torch.uint8,
                "torch.bool": torch.bool,
            }.get(value.get("dtype"))
            if dtype is None:
                raise ValueError("checkpoint optimizer tensor has unsupported dtype")
            return torch.tensor(value["__tensor__"], dtype=dtype).reshape(
                value["shape"]
            )
        return {key: _optimizer_decode(item) for key, item in value.items()}
    return value


def _load_optimizer_state(encoded):
    state = _optimizer_decode(encoded)
    if not isinstance(state, Mapping) or not isinstance(state.get("state"), Mapping):
        raise ValueError("checkpoint optimizer state is malformed")
    # JSON object keys are strings; PyTorch's optimizer loader expects integer
    # parameter IDs from ``state_dict``.
    state["state"] = {int(key): value for key, value in state["state"].items()}
    return state


def _restore_trainer(checkpoint, seed):
    if not isinstance(checkpoint, Mapping) or checkpoint.get("schema") != CHECKPOINT_SCHEMA:
        raise ValueError("resume checkpoint has an unsupported schema")
    if checkpoint.get("seed") != seed:
        raise ValueError("resume checkpoint seed does not match this fit seed")
    if checkpoint.get("flight_budget") != FLIGHTS_PER_FIT:
        raise ValueError("resume checkpoint was not produced by the fixed fit budget")
    if checkpoint.get("flights_completed_in_fit") != FLIGHTS_PER_FIT:
        raise ValueError("resume checkpoint is not a complete fit")
    trainer = PhysicalReferencePPO(seed)
    trainer.model.load_state_dict(
        {
            key: torch.tensor(value, dtype=torch.float32)
            for key, value in checkpoint["weights"].items()
        },
        strict=True,
    )
    trainer.optimizer.load_state_dict(
        _load_optimizer_state(checkpoint["optimizer_state"])
    )
    trainer.generator.set_state(
        torch.tensor(
            checkpoint["action_generator_state"], dtype=torch.uint8
        )
    )
    trainer.updates = int(checkpoint["updates"])
    return trainer


def _geometry_matches(state, route):
    distance = _finite(state.get("distance_m"), "state distance_m")
    elevation = _finite(state.get("elevation_m"), "state elevation_m")
    if not math.isclose(distance, route["distance_m"], rel_tol=0.0, abs_tol=1.0e-8):
        raise ValueError("adapter state distance_m differs from route manifest")
    if not math.isclose(elevation, route["elevation_m"], rel_tol=0.0, abs_tol=1.0e-8):
        raise ValueError("adapter state elevation_m differs from route manifest")


def fit_routes(
    native,
    routes,
    *,
    route_manifest,
    qualification,
    native_path,
    output_path,
    seed=419,
    resume_checkpoint=None,
    flight_fn=None,
    progress=None,
    expected_rows=FLIGHTS_PER_FIT,
):
    """Train exactly one manifest's ordered 384-flight fit and write its checkpoint.

    ``flight_fn`` is injectable for focused tests. Production always calls the
    separately qualified ``physical_reference_flight.fly`` adapter.
    """
    if flight_fn is None:
        if physical_reference_flight is None:
            raise RuntimeError("physical_reference_flight adapter is unavailable")
        flight_fn = physical_reference_flight.fly

    native_path = Path(native_path).expanduser().resolve(strict=True)
    native_sha256 = digest(native_path)
    route_manifest_path = Path(route_manifest).expanduser().resolve(strict=True)
    if not isinstance(qualification, Mapping):
        raise ValueError("qualification binding must be a validated mapping")
    qualification_path = Path(qualification.get("path", "")).expanduser().resolve(
        strict=True
    )
    output_path = Path(output_path).expanduser().resolve()
    if output_path.exists():
        raise FileExistsError(output_path)

    if expected_rows is not None and len(routes) != expected_rows:
        raise ValueError(
            f"fit requires exactly {expected_rows} ordered routes; got {len(routes)}"
        )
    if not routes:
        raise ValueError("fit requires at least one ordered route")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be a nonnegative integer")
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)

    # Verify that the caller used the validated manifest path and rows. The
    # manifest is hashed again after all flights before the checkpoint is sealed.
    manifest_rows = read(route_manifest_path)
    if not isinstance(manifest_rows, list) or len(manifest_rows) != len(routes):
        raise ValueError("route manifest changed or does not match the fit route count")
    for index, (source_row, route) in enumerate(zip(manifest_rows, routes)):
        if not isinstance(source_row, Mapping):
            raise ValueError(f"route manifest row {index} must be an object")
        if (
            _finite(source_row.get("distance_m"), f"manifest row {index} distance_m")
            != route["distance_m"]
            or _finite(source_row.get("elevation_m"), f"manifest row {index} elevation_m")
            != route["elevation_m"]
            or str(Path(source_row.get("scenario", "")).expanduser().resolve(strict=True))
            != route["scenario"]
        ):
            raise ValueError(f"validated route {index} differs from the manifest")
        if digest(route["scenario"]) != route["scenario_sha256"]:
            raise ValueError(f"scenario changed after manifest validation: {route['scenario']}")

    if qualification_path != Path(qualification["path"]).resolve(strict=True):
        raise ValueError("qualification binding path differs from the fit input")
    qualification_record = read(qualification_path)
    if not isinstance(qualification_record, Mapping) or qualification_record.get(
        "qualified"
    ) is not True:
        raise ValueError("physical-reference flight adapter is not qualified")
    if (
        qualification.get("native_sha256") != native_sha256
        or qualification_record.get("native_sha256") != native_sha256
    ):
        raise ValueError("qualification is not bound to the supplied native library")
    if digest(qualification_path) != qualification.get("sha256"):
        raise ValueError("qualification file changed after it was validated")

    sources = _source_bindings()
    bindings = {
        "native": {"path": str(native_path), "sha256": native_sha256},
        "manifest": {
            "path": str(route_manifest_path),
            "sha256": digest(route_manifest_path),
        },
        "qualification": dict(qualification),
        "sources": sources,
        "scenarios": [
            {"path": row["scenario"], "sha256": row["scenario_sha256"]}
            for row in routes
        ],
    }
    contract = _input_contract()

    parent_checkpoint = None
    if resume_checkpoint is None:
        trainer = PhysicalReferencePPO(seed)
        cumulative_flights = 0
    else:
        resume_path = Path(resume_checkpoint).expanduser().resolve(strict=True)
        parent_checkpoint = read(resume_path)
        prior_bindings = parent_checkpoint.get("bindings", {})
        if (
            prior_bindings.get("native", {}).get("sha256") != native_sha256
            or prior_bindings.get("qualification", {}).get("sha256")
            != qualification["sha256"]
            or prior_bindings.get("sources") != sources
            or parent_checkpoint.get("contract") != contract
        ):
            raise ValueError("resume checkpoint bindings or policy contract differ")
        if _checkpoint_payload_sha256(parent_checkpoint) != parent_checkpoint.get(
            "payload_sha256"
        ):
            raise ValueError("resume checkpoint payload hash does not match")
        trainer = _restore_trainer(parent_checkpoint, seed)
        cumulative_flights = int(parent_checkpoint["cumulative_flights"])
        bindings["parent_checkpoint"] = {
            "path": str(resume_path),
            "sha256": digest(resume_path),
            "payload_sha256": parent_checkpoint["payload_sha256"],
        }

    started = time.perf_counter()
    batch = []
    batches = []
    flight_records = []
    total_simulator_work = 0.0
    total_decisions = 0
    failures = 0

    for index, route in enumerate(routes):
        decisions = []

        def decide(state, *, _route=route, _decisions=decisions):
            if not isinstance(state, Mapping):
                raise ValueError("flight adapter decision state must be a mapping")
            _geometry_matches(state, _route)
            action, sample = trainer.sample(state)
            _decisions.append(
                {
                    **sample,
                    "phase": state["phase"],
                    "elapsed_s": _finite(state["elapsed_s"], "state elapsed_s"),
                    "previous_target_m": state.get("previous_target_m"),
                }
            )
            return action

        scenario_data = read(route["scenario"])
        scenario_distance, scenario_elevation = _scenario_geometry(scenario_data)
        if not math.isclose(
            scenario_distance, route["distance_m"], rel_tol=0.0, abs_tol=1e-8
        ) or not math.isclose(
            scenario_elevation, route["elevation_m"], rel_tol=0.0, abs_tol=1e-8
        ):
            raise ValueError("scenario geometry differs from validated route manifest")
        outcome, transitions = flight_fn(
            native, scenario_data, decide, captured=False
        )
        if len(transitions) != len(decisions):
            raise ValueError("adapter transitions do not match accumulated decisions")
        flight_reward = reward(outcome)
        batch.append({"steps": decisions, "reward": flight_reward})
        simulator_work = _finite(outcome.get("work"), "outcome work")
        total_simulator_work += simulator_work
        total_decisions += len(decisions)
        landed = outcome.get("landed")
        if type(landed) is not bool:
            raise ValueError("flight outcome landed must be a native-verified boolean")
        failures += not landed
        flight_records.append(
            {
                "route_index": index,
                "distance_m": route["distance_m"],
                "elevation_m": route["elevation_m"],
                "scenario": route["scenario"],
                "scenario_sha256": route["scenario_sha256"],
                "outcome": outcome,
                "landed": landed,
                "simulator_work": simulator_work,
                "reward": flight_reward,
                "decision_count": len(decisions),
                "decisions": decisions,
                "transitions": transitions,
            }
        )

        if len(batch) == UPDATE_FLIGHTS or index == len(routes) - 1:
            update = trainer.update(batch)
            batch_end = len(flight_records)
            batch_start = batch_end - len(batch)
            batch_records = flight_records[batch_start:batch_end]
            update["batch_index"] = len(batches) + 1
            update["flights_completed"] = batch_end
            update["landed"] = sum(record["landed"] for record in batch_records)
            update["simulator_work"] = sum(
                record["simulator_work"] for record in batch_records
            )
            update["mean_reward"] = sum(flight["reward"] for flight in batch) / len(batch)
            update["elapsed_compute_s"] = time.perf_counter() - started
            batches.append(update)
            if progress is not None:
                progress(update)
            batch = []

    compute_time_s = time.perf_counter() - started
    if expected_rows == FLIGHTS_PER_FIT and len(batches) != PPO_UPDATES:
        raise ValueError("training did not complete the fixed PPO update schedule")

    # Recheck all inputs before sealing the output checkpoint.
    if digest(native_path) != native_sha256:
        raise ValueError("native library changed during the fit")
    if digest(route_manifest_path) != bindings["manifest"]["sha256"]:
        raise ValueError("route manifest changed during the fit")
    if digest(qualification_path) != qualification["sha256"]:
        raise ValueError("qualification file changed during the fit")
    if _source_bindings() != sources:
        raise ValueError("fit source changed during the fit")
    for route in routes:
        if digest(route["scenario"]) != route["scenario_sha256"]:
            raise ValueError(f"scenario changed during fit: {route['scenario']}")

    checkpoint = {
        "schema": CHECKPOINT_SCHEMA,
        "seed": seed,
        "flight_budget": FLIGHTS_PER_FIT,
        "flights_completed_in_fit": len(flight_records),
        "cumulative_flights": cumulative_flights + len(flight_records),
        "updates": trainer.updates,
        "contract": contract,
        "bindings": bindings,
        "weights": trainer.model.weights(),
        "optimizer_state": _optimizer_encode(trainer.optimizer.state_dict()),
        "action_generator_state": trainer.generator.get_state().tolist(),
        "batches": batches,
        "flights": flight_records,
        "summary": {
            "flights": len(flight_records),
            "decisions": total_decisions,
            "simulator_work": total_simulator_work,
            "compute_time_s": compute_time_s,
            "failures": int(failures),
        },
    }
    checkpoint["payload_sha256"] = _checkpoint_payload_sha256(checkpoint)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write(output_path, checkpoint)
    return checkpoint


def evaluation_decider(checkpoint_path):
    """Restore a frozen actor and return a fresh deterministic height callback."""
    path = Path(checkpoint_path).expanduser().resolve(strict=True)
    checkpoint = read(path)
    if checkpoint.get("schema") != CHECKPOINT_SCHEMA:
        raise ValueError("evaluation checkpoint has an unsupported schema")
    if _checkpoint_payload_sha256(checkpoint) != checkpoint.get("payload_sha256"):
        raise ValueError("evaluation checkpoint payload hash does not match")
    if checkpoint.get("contract") != _input_contract():
        raise ValueError("evaluation checkpoint policy contract differs")
    source_hashes = checkpoint.get("bindings", {}).get("sources", {})
    if source_hashes.get("physical_reference_policy.py") != digest(
        HERE / "physical_reference_policy.py"
    ):
        raise ValueError("evaluation policy source differs from the checkpoint")
    if checkpoint.get("weights") is None:
        raise ValueError("evaluation checkpoint has no policy weights")
    # Each call restores a separate model and returns its own closure.
    return make_evaluation_callback(checkpoint)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--qualification", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=419)
    parser.add_argument("--resume-checkpoint", type=Path)
    args = parser.parse_args(argv)

    native_path = args.native.expanduser().resolve(strict=True)
    manifest_path, routes = load_route_manifest(args.manifest)
    qualification = _qualification_binding(args.qualification, native_path)
    native = native_module(native_path)

    def report_progress(batch):
        print(
            "training batch "
            f"{batch['batch_index']}/{PPO_UPDATES}: "
            f"flights={batch['flights_completed']}/{FLIGHTS_PER_FIT}, "
            f"decisions={batch['decisions']}, landed={batch['landed']}, "
            f"simulator_work={batch['simulator_work']:.0f}, "
            f"elapsed={batch['elapsed_compute_s']:.1f}s",
            flush=True,
        )

    fit_routes(
        native,
        routes,
        route_manifest=manifest_path,
        qualification=qualification,
        native_path=native_path,
        output_path=args.output,
        seed=args.seed,
        resume_checkpoint=args.resume_checkpoint,
        progress=report_progress,
    )


if __name__ == "__main__":
    main()
