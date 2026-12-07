"""Freeze outcome-free training and held-out inputs for the velocity PPO study.

This module creates scenarios and immutable row manifests only. It never runs a
simulator, reads flight outcomes, or chooses a policy. Distance draws use a
versioned SHA-256 stream on the native one-millimetre geometry grid.
"""

from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any, Iterable, Mapping


HERE = Path(__file__).resolve().parent
COURSE_CHECKOUT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import physical_reference_draws as native_draws  # noqa: E402


SCHEMA = "velocity-ppo-roster-v1"
SAMPLER = "sha256-uniform-mm-v1"
SEEDS = (419, 773, 947)
MISSIONS_PER_SEED = 384
CARGO_KG = (0, 2250, 4500)
TRAIN_DISTANCE_MM = (515_000, 645_000)
PANEL_DISTANCE_MM = {
    "outside-low": (493_000, 497_000),
    "inside-low": (515_000, 645_000),
    "inside-high": (515_000, 645_000),
    "outside-high": (668_000, 672_000),
}
PANEL_RISE_MM = (90_000, 100_000, 90_000, 100_000)
FAMILIAR_CAP = {"tick": 660, "end_tick": 840, "max_throttle_frac": 0.55}
SECOND_TRAIN_CAP = {"tick": 600, "end_tick": 792, "max_throttle_frac": 0.65}
WITHHELD_CAP = {"tick": 624, "end_tick": 828, "max_throttle_frac": 0.45}
TRAIN_HISTORY_RECIPES = (FAMILIAR_CAP, SECOND_TRAIN_CAP)
PANEL_HISTORIES = (
    ("clean", None),
    ("familiar-660-840-055", FAMILIAR_CAP),
    ("withheld-624-828-045", WITHHELD_CAP),
)
REQUIRED_HISTORICAL_MM = {525_000, 557_000, 574_000, 605_000, 624_000}
MILLIMETERS_PER_METER = 1_000
BASE_DRY_MASS_KG = 7_200
FULL_FUEL_KG = 6_300

MAIN_CHECKOUT = COURSE_CHECKOUT.parent / "powered-descent-lab"
PINNED_TEMPLATE = (
    MAIN_CHECKOUT
    / "outputs/course-planner/physical-reference-800.11eDOlys/source/fixtures/scenarios/flat_terminal_descent.json"
)
EXPOSURE_PANEL = COURSE_CHECKOUT / "docs/transfer_generalization_panel.json"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular non-symlink file: {path}")
    return sha256_bytes(path.read_bytes())


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n").encode()


def read_json(path: Path) -> Any:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular non-symlink JSON file: {path}")
    return json.loads(path.read_bytes())


def write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def write_json_new(path: Path, value: object) -> None:
    write_new(path, json_bytes(value))


def _randbelow(seed_material: str, upper_exclusive: int) -> int:
    """Map a versioned SHA-256 stream uniformly into a bounded integer range."""
    if upper_exclusive <= 0:
        raise ValueError("upper_exclusive must be positive")
    space = 1 << 256
    ceiling = space - (space % upper_exclusive)
    counter = 0
    while True:
        digest = hashlib.sha256(f"{seed_material}/{counter}".encode()).digest()
        value = int.from_bytes(digest, "big")
        if value < ceiling:
            return value % upper_exclusive
        counter += 1


def _uniform_int(seed_material: str, low: int, high: int) -> int:
    if high < low:
        raise ValueError("uniform integer bounds are inverted")
    return low + _randbelow(seed_material, high - low + 1)


def _millimeters(value: object, label: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label} must be a finite number") from error
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    return int(round(number * MILLIMETERS_PER_METER))


def _extract_distances_mm(value: object) -> list[int]:
    """Read geometry declarations from outcome-free exposure/route manifests."""
    found: list[int] = []

    def visit(item: object) -> None:
        if isinstance(item, dict):
            if "distance_m" in item:
                found.append(abs(_millimeters(item["distance_m"], "distance_m")))
            for child in item.values():
                visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)

    visit(value)
    return found


def _scenario_geometry_mm(scenario: Mapping[str, Any]) -> tuple[int, int, dict[str, float]] | None:
    world = scenario.get("world")
    pads = world.get("landing_pads") if isinstance(world, dict) else None
    if not isinstance(pads, list) or len(pads) != 2:
        return None
    source = next((pad for pad in pads if isinstance(pad, dict) and pad.get("id") == "pad_source"), None)
    target_id = scenario.get("mission", {}).get("goal", {}).get("target_pad_id")
    target = next((pad for pad in pads if isinstance(pad, dict) and pad.get("id") == target_id), None)
    if source is None or target is None:
        return None
    source_x = float(source["center_x_m"])
    source_y = float(source["surface_y_m"])
    target_x = float(target["center_x_m"])
    target_y = float(target["surface_y_m"])
    distance_mm = _millimeters(abs(target_x - source_x), "pad distance")
    elevation_mm = _millimeters(target_y - source_y, "pad elevation")
    pads_readback = {
        "source_center_x_m": source_x,
        "source_surface_y_m": source_y,
        "target_center_x_m": target_x,
        "target_surface_y_m": target_y,
    }
    return distance_mm, elevation_mm, pads_readback


def _record_source(
    path: Path,
    kind: str,
    sources: dict[str, dict[str, Any]],
    historical: set[int],
    expected_sha256: str | None = None,
) -> None:
    resolved = path.resolve(strict=True)
    key = str(resolved)
    if key in sources:
        if expected_sha256 is not None and sources[key]["sha256"] != expected_sha256:
            raise ValueError(f"source hash expectation differs for {resolved}")
        return
    raw = resolved.read_bytes()
    digest = sha256_bytes(raw)
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError(f"registered historical source hash changed: {resolved}")
    record: dict[str, Any] = {
        "path": key,
        "sha256": digest,
        "kind": kind,
    }
    if resolved.suffix.lower() == ".json":
        value = json.loads(raw)
        manifest_distances = _extract_distances_mm(value)
        scenario_geometry = _scenario_geometry_mm(value) if isinstance(value, dict) else None
        if scenario_geometry is not None:
            distance_mm, elevation_mm, pads = scenario_geometry
            manifest_distances.append(distance_mm)
            record["actual_geometry_mm"] = {
                "distance": distance_mm,
                "elevation": elevation_mm,
            }
            record["actual_pads"] = pads
        unique = sorted(set(manifest_distances))
        historical.update(unique)
        record["distance_row_count"] = len(manifest_distances)
        record["distance_mm"] = unique
    sources[key] = record


def _scenario_input_files(outputs: Path) -> Iterable[Path]:
    """Discover prior scenario inputs only; never inspect runs, captures or outcomes."""
    patterns = (
        "physical-draws.*",
        "physical-mixed.*",
        "physical-reference-*",
        "native-transfer-rl.*",
        "signed-elevation-*",
        "cargo-feedback-pilot.*",
        "velocity-feasibility.*",
    )
    seen: set[str] = set()
    for pattern in patterns:
        for root in sorted(outputs.glob(pattern)):
            if not root.is_dir() or root.is_symlink():
                continue
            for dirname in ("scenarios", "inputs"):
                directory = root / dirname
                if not directory.is_dir() or directory.is_symlink():
                    continue
                for path in sorted(directory.rglob("*.json")):
                    if path.is_symlink() or not path.is_file():
                        continue
                    resolved = str(path.resolve())
                    if resolved not in seen:
                        seen.add(resolved)
                        yield path


def _historical_sources(main_checkout: Path, course_checkout: Path) -> tuple[dict[str, dict[str, Any]], set[int]]:
    outputs = main_checkout / "outputs/course-planner"
    velocity = outputs / "velocity-feasibility.kN4XmrIY"
    protocol_path = velocity / "protocol.json"
    protocol = read_json(protocol_path)
    if protocol.get("schema") != "game-boost-velocity-feasibility-v1":
        raise ValueError("velocity-feasibility protocol schema is unexpected")
    sources: dict[str, dict[str, Any]] = {}
    historical: set[int] = set()
    _record_source(protocol_path, "velocity-feasibility-protocol", sources, historical)

    prior = protocol.get("previous_roster_sources")
    if not isinstance(prior, dict) or not prior:
        raise ValueError("velocity-feasibility protocol has no prior-source hash ledger")
    for name, digest in sorted(prior.items()):
        _record_source(Path(name), "velocity-feasibility-registered-prior-source", sources, historical, str(digest))

    fixed_manifest_paths = [
        velocity / "routes.json",
        course_checkout / "docs/transfer_generalization_panel.json",
    ]
    for path in fixed_manifest_paths:
        if path.is_file():
            _record_source(path, "outcome-free-route-or-panel-manifest", sources, historical)

    for pattern, filenames in (
        ("physical-draws.*", ("A-*.json", "B-*.json", "C-*.json")),
        ("physical-mixed.*", ("routes.json",)),
        ("cargo-feedback-pilot.*", ("routes.json",)),
        ("velocity-feasibility.*", ("routes.json",)),
        ("transfer-exposure.*", ("exposure.json",)),
    ):
        for root in sorted(outputs.glob(pattern)):
            if not root.is_dir() or root.is_symlink():
                continue
            for filename_pattern in filenames:
                for path in sorted(root.glob(filename_pattern)):
                    if path.is_file() and not path.is_symlink():
                        _record_source(path, "prior-outcome-free-route-or-exposure-ledger", sources, historical)
            if pattern == "physical-draws.*":
                for path in sorted((root / "development").glob("*manifest.json")):
                    if path.is_file() and not path.is_symlink():
                        _record_source(path, "prior-physical-draw-development-manifest", sources, historical)

    for path in _scenario_input_files(outputs):
        _record_source(path, "prior-two-pad-scenario-input", sources, historical)

    if not REQUIRED_HISTORICAL_MM.issubset(historical):
        missing = sorted(REQUIRED_HISTORICAL_MM - historical)
        raise ValueError(f"velocity-feasibility historical distances were not recovered: {missing}")
    return sources, historical


def _balanced_training_tokens(seed: int) -> list[dict[str, Any]]:
    tokens: list[dict[str, Any]] = []
    for elevation_kind in ("level", "uphill"):
        for cargo in CARGO_KG:
            tokens.extend(
                {"elevation_kind": elevation_kind, "cargo_kg": cargo, "history": "clean", "recipe": None}
                for _ in range(32)
            )
            for recipe_index, recipe in enumerate(TRAIN_HISTORY_RECIPES):
                tokens.extend(
                    {
                        "elevation_kind": elevation_kind,
                        "cargo_kg": cargo,
                        "history": "limited",
                        "recipe": deepcopy(recipe),
                        "recipe_index": recipe_index,
                    }
                    for _ in range(16)
                )
    if len(tokens) != MISSIONS_PER_SEED:
        raise AssertionError("factorial training allocation does not total 384 missions")
    return [
        token
        for _index, token in sorted(
            enumerate(tokens),
            key=lambda item: (
                hashlib.sha256(f"{SAMPLER}/{seed}/factor-order/{item[0]}".encode()).digest(),
                item[0],
            ),
        )
    ]


def _draw_distance(
    scope: str,
    slot: int,
    interval: tuple[int, int],
    forbidden: set[int],
    used: set[int],
    *,
    nonround: bool = False,
) -> int:
    low, high = interval
    for attempt in range(1_000_000):
        distance = _uniform_int(f"{SAMPLER}/{scope}/{slot}/{attempt}/distance-mm", low, high)
        if distance in forbidden or distance in used or (nonround and distance % 1000 == 0):
            continue
        used.add(distance)
        return distance
    raise RuntimeError(f"deterministic sampler exhausted its bounded search for {scope}/{slot}")


def _id_part(value: str) -> str:
    return value.lower().replace("_", "-").replace(" ", "-")


def _training_specs(seed: int, forbidden: set[int], used: set[int]) -> list[dict[str, Any]]:
    rows = []
    for slot, token in enumerate(_balanced_training_tokens(seed)):
        scope = f"fit-s{seed}"
        distance_mm = _draw_distance(scope, slot, TRAIN_DISTANCE_MM, forbidden, used)
        if token["elevation_kind"] == "uphill":
            elevation_mm = 60_000 + _uniform_int(
                f"{SAMPLER}/{scope}/{slot}/uphill-rise-mm", 0, 50_000
            )
        else:
            elevation_mm = 0
        history = token["history"]
        history_part = "clean" if history == "clean" else f"limited-r{token['recipe_index']}"
        scenario_id = (
            f"velocity-ppo-fit-s{seed}-d{distance_mm}-z{elevation_mm}-c{token['cargo_kg']}"
        )
        rows.append(
            {
                "id": f"{scenario_id}-h-{history_part}",
                "scenario_id": scenario_id,
                "distance_m": distance_mm / MILLIMETERS_PER_METER,
                "distance_mm": distance_mm,
                "elevation_m": elevation_mm / MILLIMETERS_PER_METER,
                "elevation_mm": elevation_mm,
                "cargo_kg": token["cargo_kg"],
                "history": history,
                "cap": deepcopy(token["recipe"]),
            }
        )
    return rows


def _panel_distances(historical: set[int]) -> list[tuple[str, int]]:
    used: set[int] = set()
    result = []
    for slot, (label, bounds) in enumerate(PANEL_DISTANCE_MM.items()):
        distance = _draw_distance(
            f"panel/{label}",
            slot,
            bounds,
            historical,
            used,
            nonround=True,
        )
        result.append((label, distance))
    return sorted(result, key=lambda item: item[1])


def _panel_specs(distances: list[tuple[str, int]], used_training: set[int]) -> list[dict[str, Any]]:
    result = []
    for index, (distance_class, distance_mm) in enumerate(distances):
        if distance_mm in used_training:
            raise ValueError("held-out panel distance overlaps a training draw")
        rise_mm = PANEL_RISE_MM[index]
        for elevation_mm in (0, rise_mm):
            for cargo in CARGO_KG:
                scenario_id = (
                    f"velocity-ppo-panel-d{distance_mm}-z{elevation_mm}-c{cargo}"
                )
                for history, cap in PANEL_HISTORIES:
                    result.append(
                        {
                            "id": f"{scenario_id}-h-{_id_part(history)}",
                            "scenario_id": scenario_id,
                            "distance_m": distance_mm / MILLIMETERS_PER_METER,
                            "distance_mm": distance_mm,
                            "elevation_m": elevation_mm / MILLIMETERS_PER_METER,
                            "elevation_mm": elevation_mm,
                            "cargo_kg": cargo,
                            "history": history,
                            "cap": deepcopy(cap),
                            "distance_class": distance_class,
                        }
                    )
    if len(result) != 72:
        raise AssertionError("held-out factorial panel does not total 72 cases")
    return result


def _manifest_row(spec: Mapping[str, Any], scenario_path: Path, digest: str) -> dict[str, Any]:
    return {
        "id": spec["id"],
        "scenario": str(scenario_path.resolve()),
        "scenario_sha256": digest,
        "distance_m": spec["distance_m"],
        "elevation_m": spec["elevation_m"],
        "cargo_kg": spec["cargo_kg"],
        "history": spec["history"],
        "cap": deepcopy(spec["cap"]),
    }


def _scenario_for_spec(
    template: Mapping[str, Any], spec: Mapping[str, Any], *, seed: int | None
) -> dict[str, Any]:
    geometry = native_draws.Geometry(spec["distance_mm"], spec["elevation_mm"])
    scenario = native_draws.scenario_for(template, geometry)
    scenario["id"] = spec["scenario_id"]
    scenario["name"] = f"Velocity PPO {spec['scenario_id']}"
    scenario["description"] = (
        "Outcome-free velocity-guidance game-study route using the native two-pad "
        "geometry template and known dry-mass cargo."
    )
    scenario["vehicle"]["dry_mass_kg"] = BASE_DRY_MASS_KG + int(spec["cargo_kg"])
    scenario["vehicle"]["initial_fuel_kg"] = FULL_FUEL_KG
    scenario["vehicle"]["max_fuel_kg"] = FULL_FUEL_KG
    scenario["metadata"].update(
        family="velocity_ppo_game_study_v1",
        cargo_kg=str(spec["cargo_kg"]),
        vehicle_variant=f"cargo-{spec['cargo_kg']}",
        condition_set="fit" if seed is not None else "sealed-panel",
        mission="velocity_guidance_transfer",
    )
    scenario["tags"] = sorted(
        set(scenario.get("tags", []))
        | {"velocity_ppo_game_study", "known_cargo", f"cargo_{spec['cargo_kg']}"}
    )
    scenario["seed"] = 0
    return scenario


def _independent_readback(
    row: Mapping[str, Any], expected_path: Path, *, expected_seed: int | None
) -> dict[str, Any]:
    path = Path(str(row["scenario"]))
    if not path.is_absolute() or path.resolve() != expected_path.resolve():
        raise ValueError(f"scenario path is not the expected absolute path: {row['id']}")
    raw = path.read_bytes()
    digest = sha256_bytes(raw)
    if digest != row["scenario_sha256"]:
        raise ValueError(f"scenario hash differs from its manifest: {row['id']}")
    scenario = json.loads(raw)
    geometry = _scenario_geometry_mm(scenario)
    if geometry is None:
        raise ValueError(f"scenario does not contain a native two-pad route: {row['id']}")
    distance_mm, elevation_mm, pads = geometry
    if distance_mm != _millimeters(row["distance_m"], "manifest distance_m"):
        raise ValueError(f"actual pad distance differs from manifest: {row['id']}")
    if elevation_mm != _millimeters(row["elevation_m"], "manifest elevation_m"):
        raise ValueError(f"actual pad rise differs from manifest: {row['id']}")
    vehicle = scenario.get("vehicle", {})
    cargo_kg = int(round(float(vehicle.get("dry_mass_kg", -1)) - BASE_DRY_MASS_KG))
    if cargo_kg != int(row["cargo_kg"]) or cargo_kg not in CARGO_KG:
        raise ValueError(f"actual scenario dry mass differs from manifest cargo: {row['id']}")
    if float(vehicle.get("initial_fuel_kg", -1)) != FULL_FUEL_KG:
        raise ValueError(f"scenario does not retain full 6300 kg initial fuel: {row['id']}")
    if float(vehicle.get("max_fuel_kg", -1)) != FULL_FUEL_KG:
        raise ValueError(f"scenario max fuel differs from the native template: {row['id']}")
    if len(scenario.get("world", {}).get("terrain", {}).get("points_m", [])) != 6:
        raise ValueError(f"scenario terrain does not use the native six-point pad geometry: {row['id']}")
    target_id = scenario.get("mission", {}).get("goal", {}).get("target_pad_id")
    route = scenario.get("mission", {}).get("transfer_route", {})
    dx = pads["target_center_x_m"] - pads["source_center_x_m"]
    dy = pads["target_surface_y_m"] - pads["source_surface_y_m"]
    if target_id != "pad_main" or route.get("source_pad_id") != "pad_source":
        raise ValueError(f"scenario route pad identities differ from the native template: {row['id']}")
    if not math.isclose(float(route.get("route_radius_m", math.nan)), math.hypot(dx, dy), abs_tol=1e-9):
        raise ValueError(f"scenario route radius disagrees with actual pads: {row['id']}")
    initial = scenario.get("initial_state", {}).get("position_m", {})
    if not math.isclose(float(initial.get("x", math.nan)), pads["source_center_x_m"], abs_tol=1e-9):
        raise ValueError(f"initial state does not start over the source pad: {row['id']}")
    if expected_seed is not None and f"fit-s{expected_seed}-" not in row["id"]:
        raise ValueError(f"training row seed is ambiguous: {row['id']}")
    return {
        "id": row["id"],
        "scenario": str(path.resolve()),
        "scenario_sha256": digest,
        "distance_mm": distance_mm,
        "elevation_mm": elevation_mm,
        "cargo_kg": cargo_kg,
        "initial_fuel_kg": float(vehicle["initial_fuel_kg"]),
        "dry_mass_kg": float(vehicle["dry_mass_kg"]),
        "pads": pads,
    }


def _validate_factor_counts(rows: list[dict[str, Any]], seed: int) -> dict[str, Any]:
    elevation_counts = Counter("level" if row["elevation_m"] == 0 else "uphill" for row in rows)
    cargo_counts = Counter(row["cargo_kg"] for row in rows)
    history_counts = Counter(row["history"] for row in rows)
    recipe_counts = Counter(
        None if row["cap"] is None else (row["cap"]["tick"], row["cap"]["end_tick"], row["cap"]["max_throttle_frac"])
        for row in rows
    )
    if len(rows) != MISSIONS_PER_SEED:
        raise ValueError(f"seed {seed} has the wrong number of training missions")
    if elevation_counts != {"level": 192, "uphill": 192}:
        raise ValueError(f"seed {seed} is not balanced across elevation families")
    if cargo_counts != {0: 128, 2250: 128, 4500: 128}:
        raise ValueError(f"seed {seed} is not balanced across known cargo loads")
    expected_recipes = {
        None: 192,
        (660, 840, 0.55): 96,
        (600, 792, 0.65): 96,
    }
    if history_counts != {"clean": 192, "limited": 192} or recipe_counts != expected_recipes:
        raise ValueError(f"seed {seed} has an unexpected throttle-history allocation")
    joint = Counter(
        (
            "level" if row["elevation_m"] == 0 else "uphill",
            row["cargo_kg"],
            "clean" if row["cap"] is None else row["cap"]["tick"],
        )
        for row in rows
    )
    for elevation in ("level", "uphill"):
        for cargo in CARGO_KG:
            if joint[(elevation, cargo, "clean")] != 32:
                raise ValueError(f"seed {seed} clean cell balance differs")
            if joint[(elevation, cargo, 660)] != 16 or joint[(elevation, cargo, 600)] != 16:
                raise ValueError(f"seed {seed} limited recipe cell balance differs")
    return {
        "elevation_counts": dict(sorted(elevation_counts.items())),
        "cargo_counts": {str(key): cargo_counts[key] for key in sorted(cargo_counts)},
        "history_counts": dict(sorted(history_counts.items())),
        "cap_recipe_counts": {
            "clean": recipe_counts[None],
            "660:840:0.55": recipe_counts[(660, 840, 0.55)],
            "600:792:0.65": recipe_counts[(600, 792, 0.65)],
        },
    }


def _registration_value(
    template_path: Path,
    source_path: Path,
    helper_path: Path,
    sources: Mapping[str, Mapping[str, Any]],
    historical: set[int],
    panel_distance_rows: list[tuple[str, int]],
    training_rows: Mapping[int, list[dict[str, Any]]],
    panel_rows: list[dict[str, Any]],
    manifest_hashes: Mapping[str, str],
    script_hash: str,
) -> dict[str, Any]:
    historical_sorted = sorted(historical)
    source_rows = [dict(value) for _key, value in sorted(sources.items())]
    return {
        "schema": SCHEMA,
        "outcome_free": True,
        "generator": {
            "path": str(source_path.resolve()),
            "sha256": script_hash,
            "sampler": SAMPLER,
            "native_geometry_helper": {
                "path": str(helper_path.resolve()),
                "sha256": sha256_file(helper_path),
            },
        },
        "native_template": {
            "path": str(template_path.resolve()),
            "sha256": sha256_file(template_path),
        },
        "arms": {
            "count": 4,
            "training_manifest_reuse": "Each per-seed JSON list is the single ordered input list shared byte-for-byte by all four arms.",
        },
        "training_design": {
            "seeds": list(SEEDS),
            "missions_per_seed": MISSIONS_PER_SEED,
            "distance_mm_inclusive": list(TRAIN_DISTANCE_MM),
            "elevation_families": {"level": 192, "uphill": 192},
            "uphill_rise_mm_inclusive": [60_000, 110_000],
            "cargo_kg_counts_per_seed": {"0": 128, "2250": 128, "4500": 128},
            "history_counts_per_seed": {"clean": 192, "limited": 192},
            "limited_recipe_counts_per_seed": {
                "660:840:0.55": 96,
                "600:792:0.65": 96,
            },
            "factor_cells": "Within each elevation and cargo cell: 32 clean, 16 limited with each familiar recipe.",
            "order": "Balanced factor tokens are SHA-256-keyed and shuffled independently per PPO seed.",
            "fuel_kg": FULL_FUEL_KG,
        },
        "panel_design": {
            "cases": 72,
            "distance_classes_mm": [
                {"class": label, "distance_mm": distance}
                for label, distance in panel_distance_rows
            ],
            "elevation_levels_mm_by_sorted_distance": [
                {"distance_mm": distance, "levels_mm": [0, PANEL_RISE_MM[index]]}
                for index, (_label, distance) in enumerate(panel_distance_rows)
            ],
            "cargo_kg": list(CARGO_KG),
            "histories": [
                {"history": history, "cap": cap} for history, cap in PANEL_HISTORIES
            ],
            "withheld_recipe_absent_from_training": WITHHELD_CAP,
        },
        "historical_exposure": {
            "distance_grid_mm": sorted(REQUIRED_HISTORICAL_MM),
            "unique_distance_count": len(historical_sorted),
            "distance_mm": historical_sorted,
            "sources": source_rows,
            "no_historical_exact_distance_overlap": True,
        },
        "manifests": dict(manifest_hashes),
        "row_contract": [
            "id",
            "scenario",
            "scenario_sha256",
            "distance_m",
            "elevation_m",
            "cargo_kg",
            "history",
            "cap",
        ],
        "scenario_counts": {
            "training_rows": sum(len(rows) for rows in training_rows.values()),
            "panel_rows": len(panel_rows),
            "unique_training_scenarios": sum(len(rows) for rows in training_rows.values()),
            "unique_panel_scenarios": len({row["scenario"] for row in panel_rows}),
        },
    }


def _verify_saved_roster(output: Path, *, compare_receipt: bool = True) -> dict[str, Any]:
    registration_path = output / "registration.json"
    registration = read_json(registration_path)
    if registration.get("schema") != SCHEMA:
        raise ValueError("roster registration schema is unexpected")
    generator = registration.get("generator", {})
    source_path = Path(generator.get("path", ""))
    helper_path = Path(generator.get("native_geometry_helper", {}).get("path", ""))
    if sha256_file(source_path) != generator.get("sha256"):
        raise ValueError("generation script hash differs from the frozen registration")
    if sha256_file(helper_path) != generator.get("native_geometry_helper", {}).get("sha256"):
        raise ValueError("native geometry helper hash differs from the frozen registration")
    template = registration.get("native_template", {})
    if sha256_file(Path(template.get("path", ""))) != template.get("sha256"):
        raise ValueError("pinned native template hash differs from the frozen registration")

    for source in registration.get("historical_exposure", {}).get("sources", []):
        source_path = Path(source["path"])
        if sha256_file(source_path) != source["sha256"]:
            raise ValueError(f"historical exposure source changed: {source_path}")

    training_rows: dict[int, list[dict[str, Any]]] = {}
    readback: list[dict[str, Any]] = []
    training_distances: set[int] = set()
    panel_distances: set[int] = set()
    scenario_files: set[str] = set()
    factor_summaries = {}
    historical = set(registration.get("historical_exposure", {}).get("distance_mm", []))
    if not historical:
        raise ValueError("registration has no prior distance exposure set")

    for seed in SEEDS:
        path = output / "training" / f"{seed}.json"
        rows = read_json(path)
        if not isinstance(rows, list):
            raise ValueError(f"training manifest {path} is not a row list")
        training_rows[seed] = rows
        factor_summaries[str(seed)] = _validate_factor_counts(rows, seed)
        for row in rows:
            if set(row) != {"id", "scenario", "scenario_sha256", "distance_m", "elevation_m", "cargo_kg", "history", "cap"}:
                raise ValueError(f"training row contract differs: {row.get('id')}")
            distance_mm = _millimeters(row["distance_m"], "distance_m")
            training_distances.add(distance_mm)
            if distance_mm in historical:
                raise ValueError(f"training distance was previously exposed: {row['id']}")
            elevation_mm = _millimeters(row["elevation_m"], "elevation_m")
            if elevation_mm != 0 and not 60_000 <= elevation_mm <= 110_000:
                raise ValueError(f"training uphill rise is outside 60-110 m: {row['id']}")
            if row["history"] == "clean" and row["cap"] is not None:
                raise ValueError(f"clean training row unexpectedly has a cap: {row['id']}")
            if row["history"] == "limited" and row["cap"] not in TRAIN_HISTORY_RECIPES:
                raise ValueError(f"limited training row has an unknown cap recipe: {row['id']}")
            scenario_path = Path(row["scenario"])
            expected_scenario_path = output / "scenarios/training" / f"{row['id'].split('-h-', 1)[0]}.json"
            if scenario_path.resolve() != expected_scenario_path.resolve():
                raise ValueError(f"training row scenario path is outside its immutable roster: {row['id']}")
            scenario_files.add(str(scenario_path.resolve()))
            readback.append(_independent_readback(row, scenario_path, expected_seed=seed))

    panel_rows = read_json(output / "panel.json")
    if not isinstance(panel_rows, list) or len(panel_rows) != 72:
        raise ValueError("sealed panel is not a 72-row list")
    panel_factor = Counter(
        (
            _millimeters(row["distance_m"], "panel distance_m"),
            _millimeters(row["elevation_m"], "panel elevation_m"),
            int(row["cargo_kg"]),
            row["history"],
        )
        for row in panel_rows
    )
    if len(panel_factor) != 72 or any(count != 1 for count in panel_factor.values()):
        raise ValueError("sealed panel factorial cells are not unique")
    for row in panel_rows:
        if set(row) != {"id", "scenario", "scenario_sha256", "distance_m", "elevation_m", "cargo_kg", "history", "cap"}:
            raise ValueError(f"panel row contract differs: {row.get('id')}")
        distance_mm = _millimeters(row["distance_m"], "panel distance_m")
        elevation_mm = _millimeters(row["elevation_m"], "panel elevation_m")
        panel_distances.add(distance_mm)
        if distance_mm in historical or distance_mm in training_distances:
            raise ValueError(f"sealed panel distance was trained or previously exposed: {row['id']}")
        if row["history"] == "clean" and row["cap"] is not None:
            raise ValueError(f"clean panel case unexpectedly has a cap: {row['id']}")
        if row["history"] == "familiar-660-840-055" and row["cap"] != FAMILIAR_CAP:
            raise ValueError(f"familiar panel recipe differs: {row['id']}")
        if row["history"] == "withheld-624-828-045" and row["cap"] != WITHHELD_CAP:
            raise ValueError(f"withheld panel recipe differs: {row['id']}")
        if row["history"] not in {value[0] for value in PANEL_HISTORIES}:
            raise ValueError(f"unknown sealed panel history: {row['id']}")
        if elevation_mm not in {0, 90_000, 100_000}:
            raise ValueError(f"sealed panel elevation is outside its declared levels: {row['id']}")
        scenario_path = Path(row["scenario"])
        expected_scenario_path = output / "scenarios/panel" / f"{row['id'].split('-h-', 1)[0]}.json"
        if scenario_path.resolve() != expected_scenario_path.resolve():
            raise ValueError(f"panel row scenario path is outside its immutable roster: {row['id']}")
        scenario_files.add(str(scenario_path.resolve()))
        readback.append(_independent_readback(row, scenario_path, expected_seed=None))

    if len(training_distances) != len(training_rows) * MISSIONS_PER_SEED:
        raise ValueError("training distance draws are not unique across seeds")
    if len(panel_distances) != 4:
        raise ValueError("sealed panel does not contain four distinct route distances")
    distance_bounds = sorted(panel_distances)
    if not (493_000 <= distance_bounds[0] <= 497_000):
        raise ValueError("sealed lower outside-window panel distance is not near 495 m")
    if not (515_000 <= distance_bounds[1] <= 645_000 and 515_000 <= distance_bounds[2] <= 645_000):
        raise ValueError("sealed interior panel distances are outside the training window")
    if not (668_000 <= distance_bounds[3] <= 672_000):
        raise ValueError("sealed upper outside-window panel distance is not near 670 m")
    if panel_distances & training_distances:
        raise ValueError("sealed panel and training distance draws overlap")
    if not all(TRAIN_DISTANCE_MM[0] <= distance <= TRAIN_DISTANCE_MM[1] for distance in training_distances):
        raise ValueError("training distance lies outside the registered range")
    if any(distance % 1000 == 0 for distance in panel_distances):
        raise ValueError("sealed panel contains an integer-metre distance")
    if sum(1 for row in readback if row["initial_fuel_kg"] != FULL_FUEL_KG):
        raise ValueError("actual scenario readback includes an unexpected fuel load")

    manifest_hashes = {
        f"training/{seed}.json": sha256_file(output / "training" / f"{seed}.json")
        for seed in SEEDS
    }
    manifest_hashes["panel.json"] = sha256_file(output / "panel.json")
    for name, digest in manifest_hashes.items():
        if registration.get("manifests", {}).get(name) != digest:
            raise ValueError(f"manifest digest differs from registration: {name}")
    if len({(row["id"], row["scenario"]) for row in panel_rows}) != len(panel_rows):
        raise ValueError("sealed panel row IDs or paths are duplicated")
    receipt = {
        "schema": "velocity-ppo-roster-verification-v1",
        "registration_sha256": sha256_file(registration_path),
        "generator_sha256": generator["sha256"],
        "native_geometry_helper_sha256": generator["native_geometry_helper"]["sha256"],
        "template_sha256": registration["native_template"]["sha256"],
        "manifest_sha256": manifest_hashes,
        "scenario_files": len(scenario_files),
        "manifest_rows": {"training": MISSIONS_PER_SEED * len(SEEDS), "panel": len(panel_rows)},
        "actual_scenario_readback": readback,
        "training_factor_counts": factor_summaries,
        "distance_exposure": {
            "historical_unique_distance_count": len(historical),
            "historical_training_band_distance_mm": sorted(
                distance for distance in historical if TRAIN_DISTANCE_MM[0] <= distance <= TRAIN_DISTANCE_MM[1]
            ),
            "training_unique_distance_count": len(training_distances),
            "training_distance_mm_by_seed": {
                str(seed): [
                    _millimeters(row["distance_m"], "distance_m")
                    for row in training_rows[seed]
                ]
                for seed in SEEDS
            },
            "panel_distance_mm": sorted(panel_distances),
            "panel_training_overlap_count": len(panel_distances & training_distances),
            "panel_historical_overlap_count": len(panel_distances & historical),
            "training_historical_overlap_count": len(training_distances & historical),
        },
        "status": "verified-inputs-only-no-simulation-or-outcome-read",
    }
    if (
        receipt["distance_exposure"]["panel_training_overlap_count"]
        or receipt["distance_exposure"]["panel_historical_overlap_count"]
        or receipt["distance_exposure"]["training_historical_overlap_count"]
    ):
        raise ValueError("receipt exposure check found an exact distance overlap")
    if compare_receipt:
        recorded_path = output / "verification.json"
        recorded = read_json(recorded_path)
        if recorded != receipt:
            raise ValueError("saved verification receipt differs from independent disk readback")
    return receipt


def generate_roster(
    output: Path,
    main_checkout: Path = MAIN_CHECKOUT,
    course_checkout: Path = COURSE_CHECKOUT,
    template_path: Path = PINNED_TEMPLATE,
    resume_incomplete: bool = False,
) -> dict[str, Any]:
    output = output.resolve()
    if output.exists() and not resume_incomplete:
        raise FileExistsError(f"create-only roster destination already exists: {output}")
    if not template_path.is_file():
        raise FileNotFoundError(f"pinned native scenario template is missing: {template_path}")
    template = read_json(template_path)
    helper_path = HERE / "physical_reference_draws.py"
    source_path = Path(__file__).resolve()
    script_hash = sha256_file(source_path)
    sources, historical = _historical_sources(main_checkout, course_checkout)

    panel_distance_rows = _panel_distances(historical)
    reserved = set(historical) | {distance for _label, distance in panel_distance_rows}
    used_training: set[int] = set()
    training_specs = {
        seed: _training_specs(seed, reserved, used_training)
        for seed in SEEDS
    }
    panel_specs = _panel_specs(panel_distance_rows, used_training)

    scenario_specs: dict[str, tuple[dict[str, Any], int | None]] = {}
    for seed in SEEDS:
        for spec in training_specs[seed]:
            scenario_specs[spec["scenario_id"]] = (spec, seed)
    for spec in panel_specs:
        scenario_specs.setdefault(spec["scenario_id"], (spec, None))

    scenario_bytes: dict[str, bytes] = {}
    for scenario_id, (spec, seed) in scenario_specs.items():
        scenario = _scenario_for_spec(template, spec, seed=seed)
        scenario_bytes[scenario_id] = json_bytes(scenario)

    # Preflight every row against generated objects before creating the destination.
    if len(training_specs) != 3 or any(len(rows) != MISSIONS_PER_SEED for rows in training_specs.values()):
        raise AssertionError("training manifest preflight has the wrong number of rows")
    for seed, specs in training_specs.items():
        _validate_factor_counts(
            [
                {
                    "distance_m": spec["distance_m"],
                    "elevation_m": spec["elevation_m"],
                    "cargo_kg": spec["cargo_kg"],
                    "history": spec["history"],
                    "cap": spec["cap"],
                }
                for spec in specs
            ],
            seed,
        )
    all_train_mm = {row["distance_mm"] for rows in training_specs.values() for row in rows}
    all_panel_mm = {row["distance_mm"] for row in panel_specs}
    if all_train_mm & historical or all_panel_mm & historical or all_panel_mm & all_train_mm:
        raise ValueError("preflight detected a historical or training distance overlap")
    if len(all_train_mm) != MISSIONS_PER_SEED * len(SEEDS) or len(all_panel_mm) != 4:
        raise ValueError("preflight distance uniqueness check failed")

    expected_scenario_bytes: dict[Path, bytes] = {}
    for scenario_id, raw in sorted(scenario_bytes.items()):
        is_panel = scenario_id.startswith("velocity-ppo-panel-")
        rel = Path("scenarios") / ("panel" if is_panel else "training") / f"{scenario_id}.json"
        expected_scenario_bytes[output / rel] = raw

    if output.exists():
        existing_files = {
            path.resolve()
            for path in output.rglob("*")
            if path.is_file() or path.is_symlink()
        }
        expected_paths = {path.resolve() for path in expected_scenario_bytes}
        unexpected = existing_files - expected_paths
        if unexpected:
            raise FileExistsError(
                "incomplete roster contains unexpected files: "
                + ", ".join(str(path) for path in sorted(unexpected))
            )
        for path in existing_files:
            if path.is_symlink() or path.read_bytes() != expected_scenario_bytes[path]:
                raise ValueError(f"existing incomplete scenario differs from the deterministic draw: {path}")
    else:
        output.mkdir(parents=True, exist_ok=False)
    for path, raw in sorted(expected_scenario_bytes.items()):
        if path.exists():
            continue
        write_new(path, raw)

    manifests: dict[int, list[dict[str, Any]]] = {}
    for seed in SEEDS:
        manifest_rows = []
        for spec in training_specs[seed]:
            scenario_rel = Path("scenarios/training") / f"{spec['scenario_id']}.json"
            scenario_path = output / scenario_rel
            manifest_rows.append(
                _manifest_row(spec, scenario_path, sha256_file(scenario_path))
            )
        manifests[seed] = manifest_rows
    panel_manifest = []
    for spec in panel_specs:
        scenario_rel = Path("scenarios/panel") / f"{spec['scenario_id']}.json"
        scenario_path = output / scenario_rel
        panel_manifest.append(_manifest_row(spec, scenario_path, sha256_file(scenario_path)))

    manifest_hashes = {}
    for seed in SEEDS:
        manifest_bytes = json_bytes(manifests[seed])
        manifest_hashes[f"training/{seed}.json"] = sha256_bytes(manifest_bytes)
    manifest_hashes["panel.json"] = sha256_bytes(json_bytes(panel_manifest))

    registration = _registration_value(
        template_path,
        source_path,
        helper_path,
        sources,
        historical,
        panel_distance_rows,
        manifests,
        panel_manifest,
        manifest_hashes,
        script_hash,
    )
    for seed in SEEDS:
        write_json_new(output / "training" / f"{seed}.json", manifests[seed])
    write_json_new(output / "panel.json", panel_manifest)
    write_json_new(output / "registration.json", registration)

    # The receipt is generated only after manifests and scenario bytes have been
    # reopened and checked from disk, with pad positions and cargo derived anew.
    receipt = _verify_saved_roster(output, compare_receipt=False)
    write_json_new(output / "verification.json", receipt)
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--main-checkout", type=Path, default=MAIN_CHECKOUT)
    parser.add_argument("--course-checkout", type=Path, default=COURSE_CHECKOUT)
    parser.add_argument("--template", type=Path, default=PINNED_TEMPLATE)
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="independently read and compare an existing immutable roster receipt",
    )
    parser.add_argument(
        "--resume-incomplete",
        action="store_true",
        help="resume an incomplete create-only roster after byte-checking any existing scenarios",
    )
    args = parser.parse_args(argv)
    if args.verify_only:
        receipt = _verify_saved_roster(args.output.resolve(), compare_receipt=True)
    else:
        receipt = generate_roster(
            output=args.output,
            main_checkout=args.main_checkout,
            course_checkout=args.course_checkout,
            template_path=args.template,
            resume_incomplete=args.resume_incomplete,
        )
    print(
        json.dumps(
            {
                "status": receipt["status"],
                "path": str(args.output.resolve()),
                "training_rows": receipt["manifest_rows"]["training"],
                "panel_rows": receipt["manifest_rows"]["panel"],
                "scenario_files": receipt["scenario_files"],
                "panel_distance_mm": receipt["distance_exposure"]["panel_distance_mm"],
                "generator_sha256": receipt["generator_sha256"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
