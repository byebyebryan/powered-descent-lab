"""Create an outcome-free, create-only roster of whole-flight game starts.

The generator reads one explicit retained scenario as its template. It does not
run the game, choose a controller, or read flight outcomes.
"""

from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping


SCHEMA = "whole-flight-motion-roster-v1"
GENERATOR_RELATIVE = "experiments/course-planner/whole_motion_roster.py"
BASE_SCENARIO_ID = "d574-z0-empty"
BASE_DRY_MASS_KG = 7_200.0
FULL_FUEL_KG = 6_300.0
SOURCE_PAD_ID = "pad_source"
TARGET_PAD_ID = "pad_main"
ALTERNATIVE_PAD_ID = "pad_alternative"
PAD_WIDTH_M = 36.0
PAD_SOURCE_X_M = -574.0
PAD_TARGET_X_M = -100.0
PAD_SURFACE_Y_M = 0.0
MOTION_HZ = 60
PHYSICS_HZ = 120
MISSION_LIMIT_S = 90.0


CASE_SPECS: tuple[dict[str, Any], ...] = (
    {
        "id": "pad-light-source-rest-474m",
        "family": "pad-source-rest",
        "label": "light source rest",
        "source_x_m": PAD_SOURCE_X_M,
        "target_x_m": PAD_TARGET_X_M,
        "start_x_m": PAD_SOURCE_X_M,
        "foot_clearance_m": 0.0,
        "vx_mps": 0.0,
        "vy_mps": 0.0,
        "cargo_kg": 0.0,
        "fuel_kg": FULL_FUEL_KG,
    },
    {
        "id": "pad-full-cargo-mirrored-rest-474m",
        "family": "pad-source-rest",
        "label": "full cargo mirrored source rest",
        "source_x_m": -PAD_SOURCE_X_M,
        "target_x_m": -PAD_TARGET_X_M,
        "start_x_m": -PAD_SOURCE_X_M,
        "foot_clearance_m": 0.0,
        "vx_mps": 0.0,
        "vy_mps": 0.0,
        "cargo_kg": 4_500.0,
        "fuel_kg": FULL_FUEL_KG,
    },
    {
        "id": "rising-normal-full-fuel",
        "family": "rising-near-same-position",
        "label": "rising normal full fuel",
        "source_x_m": PAD_SOURCE_X_M,
        "target_x_m": PAD_TARGET_X_M,
        "start_x_m": -300.0,
        "foot_clearance_m": 295.0,
        "vx_mps": 6.0,
        "vy_mps": 18.0,
        "cargo_kg": 0.0,
        "fuel_kg": FULL_FUEL_KG,
    },
    {
        "id": "rising-heavy-slow-partial-fuel",
        "family": "rising-near-same-position",
        "label": "rising heavy slower partial fuel",
        "source_x_m": PAD_SOURCE_X_M,
        "target_x_m": PAD_TARGET_X_M,
        "start_x_m": -300.0,
        "foot_clearance_m": 295.0,
        "vx_mps": 2.0,
        "vy_mps": 10.0,
        "cargo_kg": 4_500.0,
        "fuel_kg": 3_150.0,
    },
    {
        "id": "near-apex-east-fast-coast",
        "family": "near-apex-coast",
        "label": "near apex east fast coast",
        "source_x_m": PAD_SOURCE_X_M,
        "target_x_m": PAD_TARGET_X_M,
        "start_x_m": -260.0,
        "foot_clearance_m": 355.0,
        "vx_mps": 15.0,
        "vy_mps": 0.3,
        "cargo_kg": 0.0,
        "fuel_kg": 3_600.0,
    },
    {
        "id": "near-apex-west-slower-coast",
        "family": "near-apex-coast",
        "label": "near apex west slower coast",
        "source_x_m": PAD_SOURCE_X_M,
        "target_x_m": PAD_TARGET_X_M,
        "start_x_m": -260.0,
        "foot_clearance_m": 355.0,
        "vx_mps": -8.0,
        "vy_mps": 0.3,
        "cargo_kg": 0.0,
        "fuel_kg": 3_600.0,
    },
    {
        "id": "descending-undershoot",
        "family": "descending-recovery",
        "label": "descending undershoot",
        "source_x_m": PAD_SOURCE_X_M,
        "target_x_m": PAD_TARGET_X_M,
        "start_x_m": -55.0,
        "foot_clearance_m": 120.0,
        "vx_mps": -4.0,
        "vy_mps": -17.0,
        "cargo_kg": 0.0,
        "fuel_kg": 4_200.0,
    },
    {
        "id": "descending-beyond-pad-moving-away",
        "family": "descending-recovery",
        "label": "descending beyond pad moving away",
        "source_x_m": PAD_SOURCE_X_M,
        "target_x_m": PAD_TARGET_X_M,
        "start_x_m": -130.0,
        "foot_clearance_m": 150.0,
        "vx_mps": -9.0,
        "vy_mps": -12.0,
        "cargo_kg": 2_250.0,
        "fuel_kg": 4_200.0,
    },
    {
        "id": "near-contact-nominal",
        "family": "near-contact",
        "label": "near contact nominal",
        "source_x_m": PAD_SOURCE_X_M,
        "target_x_m": PAD_TARGET_X_M,
        "start_x_m": PAD_TARGET_X_M,
        "foot_clearance_m": 25.0,
        "vx_mps": 0.0,
        "vy_mps": -2.5,
        "cargo_kg": 0.0,
        "fuel_kg": 1_800.0,
    },
    {
        "id": "near-contact-drifting",
        "family": "near-contact",
        "label": "near contact drifting toward pad center",
        "source_x_m": PAD_SOURCE_X_M,
        "target_x_m": PAD_TARGET_X_M,
        "start_x_m": -108.0,
        "foot_clearance_m": 30.0,
        "vx_mps": 4.0,
        "vy_mps": -3.0,
        "cargo_kg": 2_250.0,
        "fuel_kg": 2_400.0,
    },
)

DIAGNOSTIC_IDS = (
    "goal-only-main-target",
    "goal-only-alternative-target",
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular non-symlink file: {path}")
    return sha256_bytes(path.read_bytes())


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n").encode()


def write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def read_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular non-symlink JSON file: {path}")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return value


def _pad(pad_id: str, center_x_m: float, width_m: float) -> dict[str, Any]:
    return {
        "id": pad_id,
        "center_x_m": center_x_m,
        "surface_y_m": PAD_SURFACE_Y_M,
        "width_m": width_m,
    }


def _flat_world(template: Mapping[str, Any], pads: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(pads, key=lambda pad: float(pad["center_x_m"]))
    width = float(ordered[0]["width_m"])
    if any(float(pad["width_m"]) != width for pad in ordered):
        raise ValueError("this roster requires one consistent flat-pad width")
    edge_points = [
        {
            "x": float(pad["center_x_m"]) + side * width / 2.0,
            "y": float(pad["surface_y_m"]),
        }
        for pad in ordered
        for side in (-1.0, 1.0)
    ]
    margin = max(160.0, width * 4.0)
    points = [
        {"x": edge_points[0]["x"] - margin, "y": PAD_SURFACE_Y_M},
        *edge_points,
        {"x": edge_points[-1]["x"] + margin, "y": PAD_SURFACE_Y_M},
    ]
    return {
        "gravity_mps2": float(template["gravity_mps2"]),
        "landing_pads": ordered,
        "terrain": {"kind": "heightfield", "points_m": points},
    }


def _case_scenario(
    template: Mapping[str, Any],
    case: Mapping[str, Any],
    base_sha256: str,
) -> dict[str, Any]:
    scenario = deepcopy(dict(template))
    source_x = float(case["source_x_m"])
    target_x = float(case["target_x_m"])
    width = float(template["world"]["landing_pads"][0]["width_m"])
    touchdown_offset = float(template["vehicle"]["geometry"]["touchdown_base_offset_m"])
    clearance = float(case["foot_clearance_m"])
    cargo = float(case["cargo_kg"])
    fuel = float(case["fuel_kg"])
    scenario.update(
        id=str(case["id"]),
        name=f"Whole-flight motion: {case['label']}",
        description=(
            "Outcome-free whole-flight motion development start on unobstructed, flat "
            "game terrain. It has no transfer route or selected controller."
        ),
        seed=0,
    )
    scenario["sim"]["max_time_s"] = MISSION_LIMIT_S
    scenario["sim"]["physics_hz"] = PHYSICS_HZ
    scenario["sim"]["controller_hz"] = MOTION_HZ
    scenario["world"] = _flat_world(
        template["world"],
        [
            _pad(SOURCE_PAD_ID, source_x, width),
            _pad(TARGET_PAD_ID, target_x, width),
        ],
    )
    scenario["initial_state"] = {
        "position_m": {
            "x": float(case["start_x_m"]),
            "y": PAD_SURFACE_Y_M + touchdown_offset + clearance,
        },
        "velocity_mps": {
            "x": float(case["vx_mps"]),
            "y": float(case["vy_mps"]),
        },
        "attitude_rad": 0.0,
        "angular_rate_radps": 0.0,
    }
    scenario["mission"] = {
        "goal": {"kind": "landing_on_pad", "target_pad_id": TARGET_PAD_ID}
    }
    # Match the game vehicle exactly except for cargo carried as dry mass and
    # the configured initial fuel. Maximum fuel and all actuator/safety values
    # remain those of the retained game scenario.
    scenario["vehicle"]["dry_mass_kg"] = BASE_DRY_MASS_KG + cargo
    scenario["vehicle"]["initial_fuel_kg"] = fuel
    scenario["metadata"] = {
        "scenario_generation": SCHEMA,
        "base_scenario_id": BASE_SCENARIO_ID,
        "base_input_sha256": base_sha256,
        "roster_family": str(case["family"]),
        "cargo_kg": f"{cargo:g}",
        "initial_fuel_kg": f"{fuel:g}",
        "source_pad_id": SOURCE_PAD_ID,
    }
    scenario["tags"] = sorted(
        {
            "game_development",
            "whole_flight_motion",
            str(case["family"]),
            f"cargo_{cargo:g}",
        }
    )
    return scenario


def _diagnostic_scenarios(
    template: Mapping[str, Any], base_sha256: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    scenario_template = deepcopy(dict(template))
    width = float(template["world"]["landing_pads"][0]["width_m"])
    touchdown_offset = float(template["vehicle"]["geometry"]["touchdown_base_offset_m"])
    diagnostic_world = _flat_world(
        template["world"],
        [
            _pad(SOURCE_PAD_ID, PAD_SOURCE_X_M, width),
            _pad(ALTERNATIVE_PAD_ID, -350.0, width),
            _pad(TARGET_PAD_ID, PAD_TARGET_X_M, width),
        ],
    )
    common = deepcopy(scenario_template)
    common.update(
        name="Whole-flight motion: identical-state alternative-goal diagnostic",
        description=(
            "Paired goal-only diagnostic from one upright source-pad rest state. "
            "The two scenarios share every field except scenario ID and goal pad ID."
        ),
        seed=0,
    )
    common["sim"]["max_time_s"] = MISSION_LIMIT_S
    common["sim"]["physics_hz"] = PHYSICS_HZ
    common["sim"]["controller_hz"] = MOTION_HZ
    common["world"] = diagnostic_world
    common["initial_state"] = {
        "position_m": {
            "x": PAD_SOURCE_X_M,
            "y": PAD_SURFACE_Y_M + touchdown_offset,
        },
        "velocity_mps": {"x": 0.0, "y": 0.0},
        "attitude_rad": 0.0,
        "angular_rate_radps": 0.0,
    }
    common["vehicle"]["dry_mass_kg"] = BASE_DRY_MASS_KG
    common["vehicle"]["initial_fuel_kg"] = FULL_FUEL_KG
    common["metadata"] = {
        "scenario_generation": SCHEMA,
        "base_scenario_id": BASE_SCENARIO_ID,
        "base_input_sha256": base_sha256,
        "roster_family": "goal-only-diagnostic",
        "cargo_kg": "0",
        "initial_fuel_kg": f"{FULL_FUEL_KG:g}",
        "source_pad_id": SOURCE_PAD_ID,
    }
    common["tags"] = ["game_development", "whole_flight_motion", "goal_only_diagnostic"]
    left = deepcopy(common)
    right = deepcopy(common)
    left["id"] = DIAGNOSTIC_IDS[0]
    right["id"] = DIAGNOSTIC_IDS[1]
    left["mission"] = {"goal": {"kind": "landing_on_pad", "target_pad_id": TARGET_PAD_ID}}
    right["mission"] = {
        "goal": {"kind": "landing_on_pad", "target_pad_id": ALTERNATIVE_PAD_ID}
    }
    return left, right


def _state_summary(scenario: Mapping[str, Any]) -> dict[str, Any]:
    return deepcopy(dict(scenario["initial_state"]))


def _vehicle_summary(scenario: Mapping[str, Any]) -> dict[str, float]:
    vehicle = scenario["vehicle"]
    cargo = float(vehicle["dry_mass_kg"]) - BASE_DRY_MASS_KG
    return {
        "cargo_kg": cargo,
        "dry_mass_kg": float(vehicle["dry_mass_kg"]),
        "initial_fuel_kg": float(vehicle["initial_fuel_kg"]),
        "max_fuel_kg": float(vehicle["max_fuel_kg"]),
    }


def _manifest_row(
    scenario: Mapping[str, Any],
    relative_path: str,
    scenario_sha256: str,
    family: str,
) -> dict[str, Any]:
    pads = {pad["id"]: pad for pad in scenario["world"]["landing_pads"]}
    source = pads[SOURCE_PAD_ID]
    target_id = scenario["mission"]["goal"]["target_pad_id"]
    target = pads[target_id]
    state = _state_summary(scenario)
    foot_clearance = (
        float(state["position_m"]["y"])
        - float(scenario["vehicle"]["geometry"]["touchdown_base_offset_m"])
        - float(target["surface_y_m"])
    )
    return {
        "id": scenario["id"],
        "family": family,
        "path": relative_path,
        "scenario_sha256": scenario_sha256,
        "source_pad_id": SOURCE_PAD_ID,
        "target_pad_id": target_id,
        "source_pad_center_x_m": float(source["center_x_m"]),
        "target_pad_center_x_m": float(target["center_x_m"]),
        "horizontal_pad_separation_m": abs(
            float(target["center_x_m"]) - float(source["center_x_m"])
        ),
        "foot_clearance_m": foot_clearance,
        "initial_state": state,
        "vehicle": _vehicle_summary(scenario),
        "sim": deepcopy(scenario["sim"]),
    }


def _scenario_bytes(scenario: Mapping[str, Any]) -> bytes:
    return json_bytes(scenario)


def _scenario_hash(scenario: Mapping[str, Any]) -> str:
    return sha256_bytes(_scenario_bytes(scenario))


def _validate_base(base: Mapping[str, Any]) -> None:
    if base.get("id") != BASE_SCENARIO_ID:
        raise ValueError(f"explicit base input must be scenario {BASE_SCENARIO_ID!r}")
    pads = {pad.get("id"): pad for pad in base.get("world", {}).get("landing_pads", [])}
    if SOURCE_PAD_ID not in pads or TARGET_PAD_ID not in pads:
        raise ValueError("base input must contain its source and target pads")
    if not math.isclose(float(pads[SOURCE_PAD_ID]["center_x_m"]), PAD_SOURCE_X_M, abs_tol=1e-9):
        raise ValueError("base source pad geometry differs from the retained game input")
    if not math.isclose(float(pads[SOURCE_PAD_ID]["surface_y_m"]), PAD_SURFACE_Y_M, abs_tol=1e-9):
        raise ValueError("base source pad is not on the flat reference surface")
    if not math.isclose(float(pads[SOURCE_PAD_ID]["width_m"]), PAD_WIDTH_M, abs_tol=1e-9):
        raise ValueError("base source pad width differs from the game reference")
    vehicle = base.get("vehicle", {})
    if not math.isclose(float(vehicle.get("dry_mass_kg", math.nan)), BASE_DRY_MASS_KG, abs_tol=1e-9):
        raise ValueError("base dry mass differs from the empty game vehicle")
    if not math.isclose(float(vehicle.get("max_fuel_kg", math.nan)), FULL_FUEL_KG, abs_tol=1e-9):
        raise ValueError("base maximum fuel differs from the game vehicle reference")
    if not math.isclose(float(vehicle.get("initial_fuel_kg", math.nan)), FULL_FUEL_KG, abs_tol=1e-9):
        raise ValueError("base initial fuel differs from the full-fuel reference")


def _assert_vehicle_derivation(base: Mapping[str, Any], scenario: Mapping[str, Any]) -> None:
    expected = deepcopy(base["vehicle"])
    actual = deepcopy(scenario["vehicle"])
    expected["dry_mass_kg"] = actual["dry_mass_kg"]
    expected["initial_fuel_kg"] = actual["initial_fuel_kg"]
    if actual != expected:
        raise ValueError("scenario changed vehicle fields beyond cargo dry mass and initial fuel")


def _validate_scenario(
    scenario: Mapping[str, Any],
    base: Mapping[str, Any],
    *,
    expected_id: str,
    expected_family: str,
) -> None:
    if scenario.get("id") != expected_id:
        raise ValueError(f"scenario ID mismatch: expected {expected_id}")
    if scenario.get("metadata", {}).get("roster_family") != expected_family:
        raise ValueError(f"scenario family metadata mismatch: {expected_id}")
    sim = scenario.get("sim", {})
    if sim.get("max_time_s") != MISSION_LIMIT_S:
        raise ValueError(f"scenario horizon must remain {MISSION_LIMIT_S} seconds: {expected_id}")
    if sim.get("physics_hz") != PHYSICS_HZ or sim.get("controller_hz") != MOTION_HZ:
        raise ValueError(f"scenario game cadence differs from the roster contract: {expected_id}")
    if "transfer_route" in scenario.get("mission", {}):
        raise ValueError(f"scenario must be route-free: {expected_id}")
    if scenario["mission"]["goal"].get("kind") != "landing_on_pad":
        raise ValueError(f"scenario goal must be a pad landing: {expected_id}")
    pads = {pad["id"]: pad for pad in scenario["world"]["landing_pads"]}
    target_id = scenario["mission"]["goal"]["target_pad_id"]
    if SOURCE_PAD_ID not in pads or target_id not in pads or len(pads) < 2:
        raise ValueError(f"scenario must retain source and valid destination pads: {expected_id}")
    points = scenario["world"]["terrain"]["points_m"]
    xs = [float(point["x"]) for point in points]
    if any(float(point["y"]) != PAD_SURFACE_Y_M for point in points):
        raise ValueError(f"scenario terrain is not flat: {expected_id}")
    if xs != sorted(xs) or len(set(xs)) != len(xs):
        raise ValueError(f"scenario terrain points are not strictly ordered: {expected_id}")
    for pad in pads.values():
        left = float(pad["center_x_m"]) - float(pad["width_m"]) / 2.0
        right = float(pad["center_x_m"]) + float(pad["width_m"]) / 2.0
        if left not in xs or right not in xs or float(pad["surface_y_m"]) != PAD_SURFACE_Y_M:
            raise ValueError(f"pad edges do not match flat terrain geometry: {expected_id}")
    state = scenario["initial_state"]
    if state["attitude_rad"] != 0.0 or state["angular_rate_radps"] != 0.0:
        raise ValueError(f"roster starts must be upright with zero angular rate: {expected_id}")
    for axis in ("x", "y"):
        if abs(float(state["velocity_mps"][axis])) > 65.0:
            raise ValueError(f"initial velocity exceeds the declared game-motion range: {expected_id}")
    if not (0.0 <= float(scenario["vehicle"]["initial_fuel_kg"]) <= float(scenario["vehicle"]["max_fuel_kg"])):
        raise ValueError(f"initial fuel is outside the game tank range: {expected_id}")
    _assert_vehicle_derivation(base, scenario)


def _diagnostic_projection(scenario: Mapping[str, Any]) -> dict[str, Any]:
    projected = deepcopy(dict(scenario))
    projected.pop("id")
    projected["mission"]["goal"].pop("target_pad_id")
    return projected


def generate(base_path: Path, study_root: Path) -> dict[str, Any]:
    base_path = base_path.resolve(strict=True)
    if base_path.is_symlink() or not base_path.is_file():
        raise ValueError(f"base input must be a regular non-symlink file: {base_path}")
    base_bytes = base_path.read_bytes()
    base_sha256 = sha256_bytes(base_bytes)
    base = json.loads(base_bytes)
    if not isinstance(base, dict):
        raise ValueError("base scenario must be a JSON object")
    _validate_base(base)

    study_root = study_root.resolve()
    scenario_dir = study_root / "scenarios"
    cases = [_case_scenario(base, case, base_sha256) for case in CASE_SPECS]
    diagnostics = _diagnostic_scenarios(base, base_sha256)
    all_scenarios = [*cases, *diagnostics]

    family_counts = Counter(str(case["family"]) for case in CASE_SPECS)
    if len(cases) != 10 or len(diagnostics) != 2 or set(family_counts.values()) != {2}:
        raise ValueError("the roster must contain ten starts, two in each of five families")
    if len({scenario["id"] for scenario in all_scenarios}) != len(all_scenarios):
        raise ValueError("roster contains duplicate scenario IDs")

    for scenario in cases:
        spec = next(item for item in CASE_SPECS if item["id"] == scenario["id"])
        _validate_scenario(
            scenario,
            base,
            expected_id=spec["id"],
            expected_family=spec["family"],
        )
    for scenario in diagnostics:
        _validate_scenario(
            scenario,
            base,
            expected_id=scenario["id"],
            expected_family="goal-only-diagnostic",
        )
    if _diagnostic_projection(diagnostics[0]) != _diagnostic_projection(diagnostics[1]):
        raise ValueError("paired goal diagnostics differ beyond scenario ID and mission goal pad")
    diagnostic_projection_sha256 = _scenario_hash(_diagnostic_projection(diagnostics[0]))

    root_exists = study_root.exists()
    if root_exists and not study_root.is_dir():
        raise ValueError(f"study root is not a directory: {study_root}")
    if scenario_dir.exists() and not scenario_dir.is_dir():
        raise ValueError(f"scenario destination is not a directory: {scenario_dir}")
    output_paths = [scenario_dir / f"{scenario['id']}.json" for scenario in all_scenarios]
    output_paths.append(scenario_dir / "roster.json")
    collisions = [path for path in output_paths if path.exists() or path.is_symlink()]
    if collisions:
        raise FileExistsError("create-only destination already exists: " + ", ".join(map(str, collisions)))

    script_path = Path(__file__).resolve(strict=True)
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "provenance": {
            "generator": GENERATOR_RELATIVE,
            "generator_sha256": sha256_file(script_path),
            "base_input": {
                "path": str(base_path),
                "scenario_id": base["id"],
                "sha256": base_sha256,
            },
            "derivation": (
                "Each scenario is a route-free copy of the explicit retained base input. "
                "The 474 m pads preserve the 36 m pad geometry and flat 9.81 m/s^2 "
                "game world; mirrored, airborne, cargo, and fuel fields are declared "
                "in the case rows. Vehicle settings remain base-identical except "
                "for cargo dry mass and initial fuel."
            ),
        },
        "sim": {
            "max_time_s": MISSION_LIMIT_S,
            "physics_hz": PHYSICS_HZ,
            "controller_hz": MOTION_HZ,
            "route_free": True,
        },
        "case_family_counts": dict(sorted(family_counts.items())),
        "cases": [],
        "diagnostics": [],
        "diagnostic_pair": {
            "id": "identical-state-alternative-pad-goal",
            "scenario_ids": list(DIAGNOSTIC_IDS),
            "varying_fields": ["id", "mission.goal.target_pad_id"],
            "behavioral_difference": "mission.goal.target_pad_id",
            "matched_fields": [
                "all scenario fields after removing id and mission.goal.target_pad_id"
            ],
            "matched_projection_sha256": diagnostic_projection_sha256,
            "world_pad_ids": [SOURCE_PAD_ID, ALTERNATIVE_PAD_ID, TARGET_PAD_ID],
            "target_pad_centers_m": {
                TARGET_PAD_ID: PAD_TARGET_X_M,
                ALTERNATIVE_PAD_ID: -350.0,
            },
        },
    }

    for scenario, spec in zip(cases, CASE_SPECS):
        relative = f"scenarios/{scenario['id']}.json"
        manifest["cases"].append(
            _manifest_row(scenario, relative, _scenario_hash(scenario), str(spec["family"]))
        )
    for scenario in diagnostics:
        relative = f"scenarios/{scenario['id']}.json"
        manifest["diagnostics"].append(
            _manifest_row(
                scenario,
                relative,
                _scenario_hash(scenario),
                "goal-only-diagnostic",
            )
        )

    # All content and contracts have been checked before any output is created.
    if not root_exists:
        study_root.mkdir(parents=True)
    scenario_dir.mkdir(exist_ok=True)
    for scenario, path in zip(all_scenarios, output_paths[:-1]):
        write_new(path, _scenario_bytes(scenario))
    write_new(output_paths[-1], json_bytes(manifest))
    return manifest


def verify(base_path: Path, study_root: Path) -> dict[str, Any]:
    base_path = base_path.resolve(strict=True)
    base_bytes = base_path.read_bytes()
    base = json.loads(base_bytes)
    if not isinstance(base, dict):
        raise ValueError("base scenario must be a JSON object")
    _validate_base(base)
    base_sha256 = sha256_bytes(base_bytes)
    study_root = study_root.resolve(strict=True)
    manifest_path = study_root / "scenarios" / "roster.json"
    manifest = read_json(manifest_path)
    if manifest.get("schema") != SCHEMA:
        raise ValueError("unsupported whole-motion roster schema")
    provenance = manifest.get("provenance", {})
    if provenance.get("base_input") != {
        "path": str(base_path), "scenario_id": base["id"], "sha256": base_sha256
    }:
        raise ValueError("roster base-input provenance does not match the explicit input")
    if len(manifest.get("cases", [])) != 10 or len(manifest.get("diagnostics", [])) != 2:
        raise ValueError("roster inventory must contain ten cases and two diagnostics")
    entries = [*manifest["cases"], *manifest["diagnostics"]]
    ids: set[str] = set()
    scenarios: dict[str, dict[str, Any]] = {}
    for row in entries:
        scenario_id = str(row["id"])
        if scenario_id in ids:
            raise ValueError(f"duplicate scenario ID in roster: {scenario_id}")
        ids.add(scenario_id)
        relative = Path(str(row["path"]))
        if relative.is_absolute() or relative.parts[0] != "scenarios":
            raise ValueError(f"roster path must be relative to its study root: {relative}")
        path = study_root / relative
        raw = path.read_bytes()
        if sha256_bytes(raw) != row["scenario_sha256"]:
            raise ValueError(f"scenario hash differs from roster: {scenario_id}")
        scenario = json.loads(raw)
        if not isinstance(scenario, dict):
            raise ValueError(f"scenario is not a JSON object: {scenario_id}")
        _validate_scenario(
            scenario,
            base,
            expected_id=scenario_id,
            expected_family=str(row["family"]),
        )
        scenarios[scenario_id] = scenario
    family_counts = Counter(row["family"] for row in manifest["cases"])
    if dict(sorted(family_counts.items())) != manifest.get("case_family_counts"):
        raise ValueError("case-family counts differ from roster rows")
    pair = manifest.get("diagnostic_pair", {})
    diagnostic_ids = pair.get("scenario_ids", [])
    if diagnostic_ids != list(DIAGNOSTIC_IDS):
        raise ValueError("diagnostic pair IDs differ from the roster contract")
    left, right = (scenarios[scenario_id] for scenario_id in diagnostic_ids)
    if _diagnostic_projection(left) != _diagnostic_projection(right):
        raise ValueError("diagnostic pair is not matched outside its goal field")
    projection_sha256 = _scenario_hash(_diagnostic_projection(left))
    if projection_sha256 != pair.get("matched_projection_sha256"):
        raise ValueError("diagnostic matched-field projection hash differs")
    if left["mission"]["goal"]["target_pad_id"] == right["mission"]["goal"]["target_pad_id"]:
        raise ValueError("diagnostic pair does not select distinct valid pads")
    return {
        "schema": SCHEMA,
        "cases": len(manifest["cases"]),
        "diagnostics": len(manifest["diagnostics"]),
        "case_family_counts": dict(sorted(family_counts.items())),
        "base_input_sha256": base_sha256,
        "diagnostic_matched_projection_sha256": projection_sha256,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-input", type=Path, required=True)
    parser.add_argument("--study-root", type=Path, required=True)
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="verify existing roster/scenario bytes without creating or changing files",
    )
    args = parser.parse_args()
    if args.verify_only:
        result = verify(args.base_input, args.study_root)
    else:
        result = generate(args.base_input, args.study_root)
        result = {
            "schema": result["schema"],
            "cases": len(result["cases"]),
            "diagnostics": len(result["diagnostics"]),
            "case_family_counts": result["case_family_counts"],
            "base_input_sha256": result["provenance"]["base_input"]["sha256"],
            "diagnostic_matched_projection_sha256": result["diagnostic_pair"][
                "matched_projection_sha256"
            ],
        }
    print(json.dumps(result, allow_nan=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
