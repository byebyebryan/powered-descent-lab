"""Create and independently verify a fresh wide flat-game lateral roster.

The 96 scored starts cross the six established apex/descending lateral cells
with nominal and shifted panels. The 24 coverage starts sample pad, rising,
contact, and descending-away families without target-speed presets. This module
only creates scenario inputs; it does not run the game or inspect outcomes.

The distance-only shifts extend the existing lateral-cell supports while staying
inside the wider historical family envelope. Clearance and speed ranges widen
the measured family support. Combined starts remain adjacent to that support:
apex clearance is 240-300 m (the historical apex minimum is 302.106 m), and
descending clearance is 70-88 m (the historical descending minimum is 90.574
m). Combined starts pair those clearances with fast horizontal motion and the
maximum supported 4,500 kg cargo load. Every output path is create-only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

import entry_away_roster as away
import entry_lateral_clearance_roster as clearance
import entry_lateral_confirm_roster as confirm
import entry_lateral_roster as lateral
import live_handoff_roster as live
import mixed_motion_draws as mixed

SCHEMA = "entry-lateral-wide-roster-v1"
PLAN_SCHEMA = "entry-lateral-wide-plan-v1"
GENERATOR_RELATIVE = "experiments/course-planner/entry_lateral_wide_roster.py"
OUTPUT_RELATIVE = Path(
    "outputs/course-planner/entry-lateral-wide.jyoDxLwi/sealed-roster"
)
CLEARANCE_RELATIVE = Path(
    "outputs/course-planner/entry-lateral-clearance.SfK487L4/launch-roster"
)
CLEARANCE_INPUT_SEAL_SHA256 = (
    "7969c24cf525e7b883b303ed0540fdff35314adef72b3a8b889a5f8f363d9e29"
)
SEED_START = 20261400
CASE_COUNT = 120
SCORED_CASE_COUNT = 96
COVERAGE_CASE_COUNT = 24
PANELS = ("nominal", "shifted", "coverage")
SHIFT_FACTORS = (
    "nominal",
    "distance-only",
    "clearance-speed",
    "load",
    "combined",
    "probe",
)
HALVES = ("A", "B")
SIDES = ("east", "west")
SPEED_BANDS = ("low", "high")
CELLS = (
    ("apex", "near", "toward"),
    ("apex", "near", "away"),
    ("apex", "far", "toward"),
    ("apex", "far", "away"),
    ("descending", "near", "toward"),
    ("descending", "far", "toward"),
)
COVERAGE_FAMILIES = ("pad", "rising", "contact", "descending")
VERTICAL_TARGET_MPS = {"apex": 20, "descending": 14}
PHYSICS_HZ = lateral.PHYSICS_HZ
CONTROLLER_HZ = lateral.CONTROLLER_HZ
BASE_DRY_MASS_KG = live.BASE_DRY_MASS_KG
TARGET_PAD_ID = lateral.TARGET_PAD_ID

# These bands are embedded in plan.json and are checked against each written
# scenario. The nominal ranges are the maintained lateral-cell supports.
DISTANCE_SHIFT_M = {
    "apex": {"near": (80.0, 108.0), "far": (160.0, 190.0)},
    "descending": {"near": (8.0, 14.0), "far": (67.0, 82.0)},
}
CLEARANCE_SPEED_SHIFT = {
    "apex": {"clearance_m": (260.0, 440.0), "abs_vx_mps": (2.0, 18.0)},
    "descending": {"clearance_m": (75.0, 180.0), "abs_vx_mps": (2.0, 13.0)},
}
LOAD_CARGO_KG = {"low": 0.0, "high": 4_500.0}
COMBINED_SHIFT = {
    "apex": {
        "clearance_m": (240.0, 300.0),
        "abs_vx_mps": (14.0, 18.0),
        "cargo_kg": (4_500.0, 4_500.0),
    },
    "descending": {
        "clearance_m": (70.0, 88.0),
        "abs_vx_mps": (10.5, 13.0),
        "cargo_kg": (4_500.0, 4_500.0),
    },
}

CASE_FIELDS = lateral.CASE_FIELDS | {
    "cell",
    "panel",
    "shift_factor",
    "generation_seed",
    "generator_shift",
    "clearance_m",
    "vertical_target_mps",
    "target_delta_x_m",
    "speed_abs_mps",
    "cargo_kg",
    "initial_fuel_kg",
    "normalized_background_sha256",
    "source_candidate_id",
    "source_candidate_sha256",
}

PLAN: dict[str, Any] = {
    "schema": PLAN_SCHEMA,
    "seed_start": SEED_START,
    "scenario_count": CASE_COUNT,
    "scored_case_count": SCORED_CASE_COUNT,
    "coverage_case_count": COVERAGE_CASE_COUNT,
    "scored_panels": ["nominal", "shifted"],
    "cells": [list(cell) for cell in CELLS],
    "cases_per_cell_panel": 8,
    "shifted_factors_per_cell": {
        "distance-only": 2,
        "clearance-speed": 2,
        "load": 2,
        "combined": 2,
    },
    "coverage_cases_per_family": {
        "pad": 6,
        "rising": 6,
        "contact": 6,
        "descending-away": 6,
    },
    "coverage_target_presets": None,
    "vertical_target_mps": VERTICAL_TARGET_MPS,
    "nominal_distance_support_m": {
        family: {
            distance: [low / 1_000, high / 1_000]
            for distance, (low, high) in values.items()
        }
        for family, values in lateral.DISTANCE_SUPPORT_MM.items()
    },
    "nominal_speed_support_mps": {
        band: [low / 1_000, high / 1_000]
        for band, (low, high) in lateral.SPEED_SUPPORT_MMPS.items()
    },
    "distance_only_shift_m": DISTANCE_SHIFT_M,
    "clearance_speed_shift": CLEARANCE_SPEED_SHIFT,
    "load_shift_cargo_kg": LOAD_CARGO_KG,
    "combined_shift": COMBINED_SHIFT,
    "physics_hz": PHYSICS_HZ,
    "controller_hz": CONTROLLER_HZ,
    "source_seed_range": [SEED_START, SEED_START + CASE_COUNT - 1],
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(value: object) -> bytes:
    return (
        json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n"
    ).encode()


def _read_json(path: Path) -> tuple[bytes, dict[str, Any]]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular non-symlink JSON file: {path}")
    raw = path.read_bytes()
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise TypeError(f"expected a JSON object: {path}")
    return raw, value


def _write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def _safe_join(root: Path, relative: object, label: str) -> Path:
    return away.safe_join(root, relative, label)


def _plan_bytes() -> bytes:
    return json_bytes(PLAN)


def _foot_clearance(scenario: Mapping[str, Any]) -> float:
    return clearance._actual_foot_clearance(scenario)


def _target_delta(scenario: Mapping[str, Any]) -> float:
    target = next(
        pad
        for pad in scenario["world"]["landing_pads"]
        if pad.get("id") == TARGET_PAD_ID
    )
    return float(target["center_x_m"]) - float(
        scenario["initial_state"]["position_m"]["x"]
    )


def _clearance_free_signature(
    scenario: Mapping[str, Any], family: str
) -> tuple[int, ...]:
    signature = lateral.roster._origin_signature(scenario, family)
    if len(signature) != 9:
        raise ValueError("origin signature has an unexpected width")
    return (*signature[:1], *signature[2:])


def _normalized_background_hash(scenario: Mapping[str, Any]) -> str:
    return sha256_bytes(json_bytes(away._normalize_physical_scenario(scenario)))


def _cell_name(family: str, distance: str, motion: str) -> str:
    return f"{family}-{distance}-{motion}"


def _scored_specs() -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []

    def add(
        *,
        panel: str,
        family: str,
        distance: str,
        motion: str,
        half: str,
        side: str,
        speed_band: str,
        shift_factor: str,
    ) -> None:
        index = len(specs)
        case_id = (
            f"entry-lateral-wide-{panel}-{family}-{distance}-{motion}-"
            f"{shift_factor}-{half.lower()}-{side}-{speed_band}"
        )
        specs.append(
            {
                "id": case_id,
                "block": case_id,
                "panel": panel,
                "family": family,
                "distance": distance,
                "motion": motion,
                "half": half,
                "side": side,
                "speed_band": speed_band,
                "shift_factor": shift_factor,
                "seed": SEED_START + index,
                "generator_shift": panel,
                "cell": _cell_name(family, distance, motion),
            }
        )

    for family, distance, motion in CELLS:
        for half in HALVES:
            for side in SIDES:
                for speed_band in SPEED_BANDS:
                    add(
                        panel="nominal",
                        family=family,
                        distance=distance,
                        motion=motion,
                        half=half,
                        side=side,
                        speed_band=speed_band,
                        shift_factor="nominal",
                    )

    shifted_assignments = {
        "distance-only": (("A", "east", "low"), ("B", "west", "high")),
        "clearance-speed": (("B", "east", "low"), ("A", "west", "high")),
        "load": (("A", "east", "high"), ("B", "west", "low")),
        "combined": (("B", "east", "high"), ("A", "west", "low")),
    }
    for family, distance, motion in CELLS:
        for shift_factor, assignments in shifted_assignments.items():
            for half, side, speed_band in assignments:
                add(
                    panel="shifted",
                    family=family,
                    distance=distance,
                    motion=motion,
                    half=half,
                    side=side,
                    speed_band=speed_band,
                    shift_factor=shift_factor,
                )
    if len(specs) != SCORED_CASE_COUNT:
        raise ValueError("scored schedule does not contain 96 independent scenarios")
    return specs


def _coverage_specs() -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for family in COVERAGE_FAMILIES:
        for index in range(6):
            seed = SEED_START + SCORED_CASE_COUNT + len(specs)
            side = SIDES[index % 2]
            target_sign = 1 if side == "east" else -1
            if family == "pad":
                motion = "rest"
                vx_sign = 0
            elif family == "descending":
                motion = "away"
                vx_sign = -target_sign
            else:
                motion = "toward" if index % 2 == 0 else "away"
                vx_sign = target_sign if motion == "toward" else -target_sign
            panel_shift = "nominal" if index < 3 else "shifted"
            case_id = f"entry-lateral-wide-coverage-{family}-{index + 1:02d}"
            specs.append(
                {
                    "id": case_id,
                    "block": case_id,
                    "panel": "coverage",
                    "family": family,
                    "distance": "coverage",
                    "motion": motion,
                    "half": HALVES[index % 2],
                    "side": side,
                    "speed_band": "probe",
                    "shift_factor": "probe",
                    "seed": seed,
                    "generator_shift": panel_shift,
                    "index": index,
                    "target_sign": target_sign,
                    "vx_sign": vx_sign,
                    "cell": "descending-away" if family == "descending" else family,
                }
            )
    if len(specs) != COVERAGE_CASE_COUNT:
        raise ValueError("coverage schedule does not contain 24 independent scenarios")
    return specs


def _set_cargo(scenario: dict[str, Any], cargo_kg: float) -> None:
    cargo_kg = float(cargo_kg)
    scenario["vehicle"]["dry_mass_kg"] = BASE_DRY_MASS_KG + cargo_kg
    scenario.setdefault("metadata", {})["cargo_kg"] = f"{cargo_kg:.3f}"
    tags = {str(tag) for tag in scenario.get("tags", [])}
    tags = {tag for tag in tags if not tag.startswith("cargo_")}
    tags.add(f"cargo_{cargo_kg:.3f}")
    scenario["tags"] = sorted(tags)


def _set_clearance(scenario: dict[str, Any], clearance_m: float) -> None:
    target = next(
        pad
        for pad in scenario["world"]["landing_pads"]
        if pad.get("id") == TARGET_PAD_ID
    )
    geometry = scenario["vehicle"]["geometry"]
    state = scenario["initial_state"]
    attitude = float(state["attitude_rad"])
    state["position_m"]["y"] = (
        float(target["surface_y_m"])
        + float(geometry["touchdown_base_offset_m"]) * math.cos(attitude)
        + float(geometry["touchdown_half_span_m"]) * abs(math.sin(attitude))
        + float(clearance_m)
    )


def _draw_m(seed: int, tag: str, limits: tuple[float, float]) -> float:
    low_mm, high_mm = (round(float(value) * 1_000) for value in limits)
    return mixed._uniform_int(seed, tag, low_mm, high_mm) / 1_000


def _draw_mps(seed: int, tag: str, limits: tuple[float, float]) -> float:
    low_mmps, high_mmps = (round(float(value) * 1_000) for value in limits)
    return mixed._uniform_int(seed, tag, low_mmps, high_mmps) / 1_000


def _draw_cargo(seed: int, tag: str, limits: tuple[float, float]) -> float:
    low_g, high_g = (round(float(value) * 1_000) for value in limits)
    return mixed._uniform_int(seed, tag, low_g, high_g) / 1_000


def _apply_scored_shift(scenario: dict[str, Any], spec: Mapping[str, Any]) -> None:
    family = str(spec["family"])
    shift_factor = str(spec["shift_factor"])
    seed = int(spec["seed"])
    tag = f"entry-lateral-wide/{spec['id']}"
    target = next(
        pad
        for pad in scenario["world"]["landing_pads"]
        if pad.get("id") == TARGET_PAD_ID
    )
    target_sign = 1 if spec["side"] == "east" else -1
    state = scenario["initial_state"]

    if shift_factor in ("distance-only", "combined"):
        distance = _draw_m(
            seed,
            f"{tag}/distance",
            DISTANCE_SHIFT_M[family][str(spec["distance"])],
        )
        state["position_m"]["x"] = round(
            float(target["center_x_m"]) - target_sign * distance, 3
        )

    if shift_factor in ("clearance-speed", "combined"):
        bands = (
            COMBINED_SHIFT[family]
            if shift_factor == "combined"
            else CLEARANCE_SPEED_SHIFT[family]
        )
        clearance_m = _draw_m(seed, f"{tag}/clearance", bands["clearance_m"])
        speed_abs_mps = _draw_mps(seed, f"{tag}/speed", bands["abs_vx_mps"])
        _set_clearance(scenario, clearance_m)
        speed_sign = target_sign if spec["motion"] == "toward" else -target_sign
        state["velocity_mps"]["x"] = round(speed_sign * speed_abs_mps, 3)

    if shift_factor == "load":
        cell_index = CELLS.index((family, str(spec["distance"]), str(spec["motion"])))
        high_side = "east" if cell_index % 2 == 0 else "west"
        cargo = LOAD_CARGO_KG["high" if spec["side"] == high_side else "low"]
        _set_cargo(scenario, cargo)
    elif shift_factor == "combined":
        cargo = _draw_cargo(seed, f"{tag}/cargo", COMBINED_SHIFT[family]["cargo_kg"])
        _set_cargo(scenario, cargo)


def _rename_and_annotate(
    scenario: dict[str, Any],
    spec: Mapping[str, Any],
    candidate: Mapping[str, Any] | None,
) -> None:
    scenario["id"] = str(spec["id"])
    scenario["name"] = (
        f"Wide lateral {spec['panel']} {spec['family']} {spec['distance']} "
        f"{spec['motion']} {spec['shift_factor']}"
    )
    metadata = scenario.setdefault("metadata", {})
    for key in tuple(metadata):
        if key.startswith("entry_lateral_"):
            metadata.pop(key)
    metadata.update(
        {
            "scenario_generation": SCHEMA,
            "entry_lateral_wide_roster_schema": SCHEMA,
            "entry_lateral_wide_panel": str(spec["panel"]),
            "entry_lateral_wide_shift_factor": str(spec["shift_factor"]),
            "entry_lateral_wide_generation_seed": str(spec["seed"]),
            "entry_lateral_wide_background_id": str(spec["block"]),
            "entry_lateral_wide_generator_shift": str(spec["generator_shift"]),
            "origin_group": str(spec["block"]),
            "origin_split": str(spec["half"]),
        }
    )
    if candidate is not None:
        metadata["entry_lateral_wide_source_candidate_id"] = str(candidate["id"])
        metadata["entry_lateral_wide_source_candidate_sha256"] = str(
            candidate["sha256"]
        )
    tags = {str(tag) for tag in scenario.get("tags", [])}
    tags.update({"entry_lateral_wide", str(spec["panel"])})
    tags.discard("nominal")
    tags.discard("shifted")
    tags.add(f"wide_{spec['panel']}")
    scenario["tags"] = sorted(tags)


def _case_row(
    scenario: Mapping[str, Any],
    spec: Mapping[str, Any],
    candidate: Mapping[str, Any] | None,
) -> dict[str, Any]:
    family = str(spec["family"])
    scenario_raw = json_bytes(scenario)
    return {
        "id": str(spec["id"]),
        "family": family,
        "block": str(spec["block"]),
        "half": str(spec["half"]),
        "distance": str(spec["distance"]),
        "motion": str(spec["motion"]),
        "side": str(spec["side"]),
        "speed_band": str(spec["speed_band"]),
        "scenario": f"scenarios/{spec['id']}.json",
        "sha256": sha256_bytes(scenario_raw),
        "cell": str(spec["cell"]),
        "panel": str(spec["panel"]),
        "shift_factor": str(spec["shift_factor"]),
        "generation_seed": int(spec["seed"]),
        "generator_shift": str(spec["generator_shift"]),
        "clearance_m": round(_foot_clearance(scenario), 9),
        "vertical_target_mps": None
        if spec["panel"] == "coverage"
        else VERTICAL_TARGET_MPS.get(family),
        "target_delta_x_m": round(_target_delta(scenario), 3),
        "speed_abs_mps": round(
            abs(float(scenario["initial_state"]["velocity_mps"]["x"])), 3
        ),
        "cargo_kg": round(
            float(scenario["vehicle"]["dry_mass_kg"]) - BASE_DRY_MASS_KG, 3
        ),
        "initial_fuel_kg": round(float(scenario["vehicle"]["initial_fuel_kg"]), 3),
        "normalized_background_sha256": _normalized_background_hash(scenario),
        "source_candidate_id": None if candidate is None else str(candidate["id"]),
        "source_candidate_sha256": None
        if candidate is None
        else str(candidate["sha256"]),
    }


def _make_scored_case_from_candidate(
    spec: Mapping[str, Any], inventory: Mapping[str, Any], candidate: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    background, cases = lateral._make_background(spec, candidate, inventory)
    selected = [
        item
        for item in cases
        if item["row"]["distance"] == spec["distance"]
        and item["row"]["motion"] == spec["motion"]
    ]
    if len(selected) != 1:
        raise ValueError(f"source background lacks one requested cell for {spec['id']}")
    scenario = deepcopy(selected[0]["scenario"])
    _apply_scored_shift(scenario, spec)
    _rename_and_annotate(scenario, spec, candidate)
    return background, dict(candidate), scenario


def _make_coverage_case(
    spec: Mapping[str, Any], inventory: Mapping[str, Any]
) -> tuple[dict[str, Any], None, dict[str, Any]]:
    family = str(spec["family"])
    original_seed = live.SEED
    try:
        live.SEED = int(spec["seed"])
        historical = inventory["families"][family]
        template = inventory["template"]["scenario"]
        base_sha256 = inventory["template"]["base_input_sha256"]
        scenario_candidate = live._make_case(
            template=template,
            base_sha256=base_sha256,
            family=family,
            shift=str(spec["generator_shift"]),
            index=int(spec["index"]),
            family_rows=inventory["rows"],
            historical_max_m=float(
                historical["historical_max_abs_target_displacement_m"]
            ),
            target_sign=int(spec["target_sign"]),
            vx_sign=int(spec["vx_sign"]),
        )
    finally:
        live.SEED = original_seed
    scenario = deepcopy(scenario_candidate["scenario_object"])
    _rename_and_annotate(scenario, spec, None)
    return scenario_candidate, None, scenario


def _helper_hashes(course_root: Path) -> dict[str, str]:
    modules = {
        "entry_away_roster.py": away,
        "entry_lateral_roster.py": lateral,
        "entry_lateral_confirm_roster.py": confirm,
        "entry_lateral_clearance_roster.py": clearance,
        "live_handoff_roster.py": live,
        "mixed_motion_draws.py": mixed,
        "entry_crossed_roster.py": confirm.crossed,
        "entry_lateral_student_roster.py": clearance.student,
    }
    hashes: dict[str, str] = {}
    for module in modules.values():
        path = Path(module.__file__).resolve(strict=True)
        relative = path.relative_to(course_root).as_posix()
        hashes[relative] = sha256_bytes(path.read_bytes())
    return dict(sorted(hashes.items()))


def _load_predecessors(
    evidence: Path,
) -> tuple[
    dict[str, list[dict[str, Any]]],
    dict[str, Any],
    dict[str, set[str]],
    dict[str, Any],
    dict[str, Any],
]:
    sources, provenance, screen_state = clearance._source_origins(evidence)
    source_origins = {
        name: [
            {
                "id": str(row["id"]),
                "signature": tuple(row["signature"]),
                "mirror": tuple(row["mirror"]),
            }
            for row in rows
        ]
        for name, rows in sources.items()
    }

    clearance_root = evidence / CLEARANCE_RELATIVE
    seal_raw, _seal = clearance._read_json(clearance_root / "input-seal.json")
    seal_digest = sha256_bytes(seal_raw)
    if seal_digest != CLEARANCE_INPUT_SEAL_SHA256:
        raise ValueError(
            "retained recent-clearance input seal differs from the registered digest"
        )
    plan_raw, plan = clearance._load_plan(clearance_root / "plan.json")
    prepared = clearance._prepare(evidence, plan_raw, plan)
    readback, readback_raw = clearance._verify_material(clearance_root, prepared)
    stored_readback_raw, stored_readback = clearance._read_json(
        clearance_root / "readback.json"
    )
    if stored_readback_raw != readback_raw or stored_readback != readback:
        raise ValueError(
            "retained recent-clearance readback differs from fresh verification"
        )
    if (
        clearance._verify_seal(clearance_root, readback_raw, plan_raw)
        != CLEARANCE_INPUT_SEAL_SHA256
    ):
        raise ValueError(
            "retained recent-clearance seal differs from fresh verification"
        )
    clearance_origins: list[dict[str, Any]] = []
    clearance_physical: set[str] = set()
    for row in prepared["rows"]:
        scenario_path = _safe_join(
            clearance_root, row["scenario"], "recent clearance scenario"
        )
        raw, scenario = clearance._read_json(scenario_path)
        if sha256_bytes(raw) != row["sha256"] or scenario.get("id") != row["id"]:
            raise ValueError(f"recent clearance scenario hash/ID mismatch: {row['id']}")
        clearance_origins.append(
            {
                "id": str(row["id"]),
                "signature": clearance._clearance_free_signature(scenario),
                "mirror": clearance._clearance_free_signature(scenario, mirror=True),
            }
        )
        clearance_physical.add(_normalized_background_hash(scenario))
    if len(clearance_origins) != 32:
        raise ValueError("retained recent-clearance cohort must contain 32 scenarios")
    source_origins["recent_clearance_32"] = clearance_origins

    physical_by_source = {
        name: set(values)
        for name, values in screen_state["prepared"]["source_physical_hashes"].items()
    }
    physical_by_source["final_independent_entry_lateral_48"] = set(
        clearance.student._load_final_test(evidence)["physical_hashes"]
    )
    student_root = evidence / clearance.STUDENT_ROSTER_RELATIVE
    _, student_manifest = clearance._read_json(student_root / "manifest.json")
    student_physical: set[str] = set()
    for row in student_manifest.get("cases", []):
        path = _safe_join(student_root, row.get("scenario"), "student prior scenario")
        raw, scenario = clearance._read_json(path)
        if sha256_bytes(raw) != row.get("sha256"):
            raise ValueError(f"pinned student scenario hash mismatch: {row.get('id')}")
        student_physical.add(_normalized_background_hash(scenario))
    if len(student_manifest.get("cases", [])) != 144:
        raise ValueError("pinned student roster must contain exactly 144 cases")
    physical_by_source["student_fit_test_144"] = student_physical
    physical_by_source["recent_clearance_32"] = clearance_physical

    source_counts = {name: len(rows) for name, rows in source_origins.items()}
    predecessor = {
        "screen": {
            "path": clearance.confirm.SCREEN_RELATIVE.as_posix(),
            "input_seal_sha256": screen_state["screen_seal_sha256"],
            "manifest_sha256": screen_state["screen_manifest_sha256"],
            "origin_exclusion_sha256": screen_state["screen_receipt_sha256"],
            "case_count": screen_state["readback"]["case_count"],
        },
        "final_independent_test": {
            "path": clearance.student.FINAL_TEST_RELATIVE.as_posix(),
            "input_seal_sha256": provenance["final_confirm"]["seal_sha256"],
            "manifest_sha256": provenance["final_confirm"]["manifest_sha256"],
            "origin_exclusion_sha256": provenance["final_confirm"][
                "origin_exclusion_sha256"
            ],
            "readback_sha256": provenance["final_confirm"]["readback_sha256"],
            "case_count": 48,
        },
        "student_fit_test": {
            "path": clearance.STUDENT_ROSTER_RELATIVE.as_posix(),
            "input_seal_sha256": provenance["student_fit_test"]["input_seal_sha256"],
            "manifest_sha256": provenance["student_fit_test"]["manifest_sha256"],
            "readback_sha256": provenance["student_fit_test"]["readback_sha256"],
            "case_count": 144,
        },
        "recent_clearance": {
            "path": CLEARANCE_RELATIVE.as_posix(),
            "input_seal_sha256": seal_digest,
            "manifest_sha256": readback["manifest_sha256"],
            "origin_exclusion_sha256": readback["origin_exclusion_sha256"],
            "readback_sha256": sha256_bytes(readback_raw),
            "case_count": readback["case_count"],
            "background_count": readback["background_count"],
        },
        "origin_source_case_counts": dict(sorted(source_counts.items())),
    }
    return source_origins, predecessor, physical_by_source, screen_state, prepared


def _collect_input_hashes(
    evidence: Path,
    course_root: Path,
    screen_state: Mapping[str, Any],
    predecessor: Mapping[str, Any],
) -> list[dict[str, str]]:
    hashes: dict[tuple[str, str], str] = {}

    def add(
        root_name: str, root: Path, relative: object, expected: object | None = None
    ) -> None:
        path_text = str(relative)
        path = _safe_join(root, path_text, "wide roster source input")
        actual = sha256_bytes(path.read_bytes())
        if expected is not None and actual != expected:
            raise ValueError(f"sealed predecessor input hash mismatch: {path_text}")
        hashes[(root_name, path_text)] = actual

    generator_path = Path(__file__).resolve(strict=True)
    add(
        "course_planner_repo",
        course_root,
        generator_path.relative_to(course_root),
        sha256_bytes(generator_path.read_bytes()),
    )
    for relative, digest in _helper_hashes(course_root).items():
        add("course_planner_repo", course_root, relative, digest)

    for item in screen_state["screen_source_inputs"]:
        root_name = str(item["root"])
        root = course_root if root_name == "course_planner_repo" else evidence
        add(root_name, root, item["path"], item["sha256"])

    fixed_artifacts = (
        ("final_independent_test", "input-seal.json"),
        ("final_independent_test", "manifest.json"),
        ("final_independent_test", "origin-exclusion.json"),
        ("final_independent_test", "readback.json"),
        ("student_fit_test", "plan.json"),
        ("student_fit_test", "input-seal.json"),
        ("student_fit_test", "manifest.json"),
        ("student_fit_test", "origin-exclusion.json"),
        ("student_fit_test", "readback.json"),
        ("recent_clearance", "plan.json"),
        ("recent_clearance", "input-seal.json"),
        ("recent_clearance", "manifest.json"),
        ("recent_clearance", "origin-exclusion.json"),
        ("recent_clearance", "readback.json"),
    )
    roots = {
        "final_independent_test": evidence / clearance.student.FINAL_TEST_RELATIVE,
        "student_fit_test": evidence / clearance.STUDENT_ROSTER_RELATIVE,
        "recent_clearance": evidence / CLEARANCE_RELATIVE,
    }
    for name, filename in fixed_artifacts:
        root = roots[name]
        raw = (root / filename).read_bytes()
        add(
            "evidence_repo",
            evidence,
            (Path(root.relative_to(evidence)) / filename).as_posix(),
            sha256_bytes(raw),
        )

    for name, root in roots.items():
        _, manifest = clearance._read_json(root / "manifest.json")
        for row in manifest.get("cases", []):
            relative = (root.relative_to(evidence) / str(row["scenario"])).as_posix()
            add("evidence_repo", evidence, relative, row["sha256"])

    return [
        {"root": root_name, "path": path, "sha256": digest}
        for (root_name, path), digest in sorted(hashes.items())
    ]


def _source_match_names(
    signature: tuple[int, ...],
    mirror: tuple[int, ...],
    source_origins: Mapping[str, list[dict[str, Any]]],
) -> list[str]:
    matches = []
    for name, rows in source_origins.items():
        known = {
            tuple(origin[key]) for origin in rows for key in ("signature", "mirror")
        }
        if signature in known or mirror in known:
            matches.append(name)
    return sorted(matches)


def _physical_match_names(
    physical_hash: str, physical_by_source: Mapping[str, set[str]]
) -> list[str]:
    return sorted(
        name for name, hashes in physical_by_source.items() if physical_hash in hashes
    )


def _verify_native_parameters(
    scenario: Mapping[str, Any], template: Mapping[str, Any]
) -> None:
    vehicle = scenario["vehicle"]
    base = template["vehicle"]
    for key, value in base.items():
        if key in ("dry_mass_kg", "initial_fuel_kg"):
            continue
        if vehicle.get(key) != value:
            raise ValueError(
                f"scenario {scenario.get('id')} changes native ship parameter {key}"
            )
    if float(vehicle["max_fuel_kg"]) != float(base["max_fuel_kg"]):
        raise ValueError(f"scenario {scenario.get('id')} changes native tank capacity")
    if not 0.0 <= float(vehicle["initial_fuel_kg"]) <= float(vehicle["max_fuel_kg"]):
        raise ValueError(
            f"scenario {scenario.get('id')} has fuel outside the native tank bounds"
        )
    cargo = float(vehicle["dry_mass_kg"]) - BASE_DRY_MASS_KG
    if not 0.0 <= cargo <= 4_500.0:
        raise ValueError(
            f"scenario {scenario.get('id')} has cargo outside the native load bounds"
        )


def _validate_scenario(
    row: Mapping[str, Any],
    scenario: Mapping[str, Any],
    *,
    template: Mapping[str, Any],
    source_origins: Mapping[str, list[dict[str, Any]]],
    physical_by_source: Mapping[str, set[str]],
    used_origins: set[tuple[int, ...]],
    used_physical: set[str],
) -> dict[str, Any]:
    case_id = str(row["id"])
    family = str(row["family"])
    if scenario.get("id") != case_id:
        raise ValueError(f"scenario ID differs from its manifest row: {case_id}")
    if scenario.get("mission", {}).get("goal", {}).get("kind") != "landing_on_pad":
        raise ValueError(f"scenario {case_id} is not a pad-landing mission")
    if (
        scenario.get("mission", {}).get("goal", {}).get("target_pad_id")
        != TARGET_PAD_ID
    ):
        raise ValueError(f"scenario {case_id} does not target {TARGET_PAD_ID}")
    if "transfer_route" in scenario.get("mission", {}):
        raise ValueError(f"scenario {case_id} contains a transfer route")
    if len(scenario.get("world", {}).get("landing_pads", [])) != 2:
        raise ValueError(f"scenario {case_id} does not have exactly two pads")
    if scenario.get("sim", {}).get("physics_hz") != PHYSICS_HZ:
        raise ValueError(f"scenario {case_id} is not at {PHYSICS_HZ} Hz")
    if scenario.get("sim", {}).get("controller_hz") != CONTROLLER_HZ:
        raise ValueError(f"scenario {case_id} is not at {CONTROLLER_HZ} Hz")
    _verify_native_parameters(scenario, template)

    origin = live._validate_historical_scenario(scenario, family, "wide lateral case")
    delta = _target_delta(scenario)
    vx = float(scenario["initial_state"]["velocity_mps"]["x"])
    if (str(row["side"]) == "east" and delta <= 0) or (
        str(row["side"]) == "west" and delta >= 0
    ):
        raise ValueError(f"scenario {case_id} violates its displacement direction")
    if str(row["panel"]) != "coverage":
        expected_motion = "toward" if delta * vx > 0 else "away"
        if expected_motion != row["motion"]:
            raise ValueError(
                f"scenario {case_id} does not match its lateral motion label"
            )
        if family == "descending" and row["motion"] == "toward" and delta * vx <= 0:
            raise ValueError(
                f"descending scenario {case_id} is not moving toward its target"
            )
    elif family == "descending" and delta * vx >= 0:
        raise ValueError(
            f"descending-away coverage scenario {case_id} is not moving away"
        )

    clearance_m = _foot_clearance(scenario)
    cargo_kg = float(scenario["vehicle"]["dry_mass_kg"]) - BASE_DRY_MASS_KG
    speed_abs_mps = abs(vx)
    signature = tuple(lateral.roster._origin_signature(scenario, family))
    mirror = tuple(lateral.roster._origin_signature(scenario, family, mirror=True))
    normalized_origin = (*signature[:1], *signature[2:])
    normalized_mirror = (*mirror[:1], *mirror[2:])
    if signature == mirror or normalized_origin == normalized_mirror:
        raise ValueError(f"scenario {case_id} is its own reflected origin")
    source_matches = _source_match_names(
        normalized_origin, normalized_mirror, source_origins
    )
    if source_matches:
        raise ValueError(
            f"scenario {case_id} overlaps predecessor origins: {source_matches}"
        )
    if normalized_origin in used_origins or normalized_mirror in used_origins:
        raise ValueError(f"scenario {case_id} repeats or reflects a new roster origin")
    physical_hash = _normalized_background_hash(scenario)
    if row.get("normalized_background_sha256") != physical_hash:
        raise ValueError(f"manifest background hash differs from scenario {case_id}")
    physical_matches = _physical_match_names(physical_hash, physical_by_source)
    if physical_matches:
        raise ValueError(
            f"scenario {case_id} duplicates predecessor physical backgrounds: {physical_matches}"
        )
    if physical_hash in used_physical:
        raise ValueError(f"scenario {case_id} repeats a new roster physical background")

    if not math.isclose(
        float(row["clearance_m"]), clearance_m, rel_tol=0.0, abs_tol=0.0005
    ):
        raise ValueError(f"manifest foot clearance differs from scenario {case_id}")
    if not math.isclose(
        float(row["target_delta_x_m"]), delta, rel_tol=0.0, abs_tol=0.0005
    ):
        raise ValueError(
            f"manifest target displacement differs from scenario {case_id}"
        )
    if not math.isclose(
        float(row["speed_abs_mps"]), speed_abs_mps, rel_tol=0.0, abs_tol=0.0005
    ):
        raise ValueError(f"manifest speed differs from scenario {case_id}")
    if not math.isclose(float(row["cargo_kg"]), cargo_kg, rel_tol=0.0, abs_tol=0.0005):
        raise ValueError(f"manifest cargo differs from scenario {case_id}")
    if not math.isclose(
        float(row["initial_fuel_kg"]),
        float(scenario["vehicle"]["initial_fuel_kg"]),
        rel_tol=0.0,
        abs_tol=0.0005,
    ):
        raise ValueError(f"manifest fuel differs from scenario {case_id}")
    if row["panel"] == "coverage":
        if row["vertical_target_mps"] is not None:
            raise ValueError(f"coverage scenario {case_id} has a target-speed preset")
        metadata = scenario.get("metadata", {})
        preset_keys = {"vertical_target_mps", "target_speed_mps", "descent_target_mps"}
        if preset_keys.intersection(str(key).lower() for key in metadata):
            raise ValueError(
                f"coverage scenario {case_id} contains target-preset metadata"
            )
    else:
        expected_target = VERTICAL_TARGET_MPS[family]
        if row["vertical_target_mps"] != expected_target:
            raise ValueError(
                f"scored scenario {case_id} has an unexpected vertical target"
            )

    return {
        "signature": signature,
        "mirror": mirror,
        "normalized_origin": normalized_origin,
        "normalized_mirror": normalized_mirror,
        "normalized_background_sha256": physical_hash,
        "origin": origin,
        "clearance_m": clearance_m,
        "target_delta_x_m": delta,
        "speed_abs_mps": speed_abs_mps,
        "cargo_kg": cargo_kg,
    }


def _expect_scored_ranges(row: Mapping[str, Any]) -> None:
    family = str(row["family"])
    distance = str(row["distance"])
    shift_factor = str(row["shift_factor"])
    distance_abs = abs(float(row["target_delta_x_m"]))
    speed = float(row["speed_abs_mps"])
    clearance_m = float(row["clearance_m"])
    cargo = float(row["cargo_kg"])
    if shift_factor in ("distance-only", "combined"):
        d_low, d_high = DISTANCE_SHIFT_M[family][distance]
    else:
        raw = lateral.DISTANCE_SUPPORT_MM[family][distance]
        d_low, d_high = raw[0] / 1_000, raw[1] / 1_000
    if not d_low - 0.001 <= distance_abs <= d_high + 0.001:
        raise ValueError(f"case {row['id']} is outside its distance support")
    if shift_factor in ("clearance-speed", "combined"):
        bands = (
            COMBINED_SHIFT[family]
            if shift_factor == "combined"
            else CLEARANCE_SPEED_SHIFT[family]
        )
        if (
            not bands["clearance_m"][0] - 0.001
            <= clearance_m
            <= bands["clearance_m"][1] + 0.001
        ):
            raise ValueError(f"case {row['id']} is outside its clearance support")
        if (
            not bands["abs_vx_mps"][0] - 0.001
            <= speed
            <= bands["abs_vx_mps"][1] + 0.001
        ):
            raise ValueError(f"case {row['id']} is outside its shifted speed support")
    else:
        speed_low, speed_high = lateral.SPEED_SUPPORT_MMPS[str(row["speed_band"])]
        if not speed_low / 1_000 - 0.001 <= speed <= speed_high / 1_000 + 0.001:
            raise ValueError(f"case {row['id']} is outside its nominal speed band")
    if shift_factor == "load":
        if cargo not in LOAD_CARGO_KG.values():
            raise ValueError(f"case {row['id']} is outside the registered load levels")
    elif shift_factor == "combined":
        low, high = COMBINED_SHIFT[family]["cargo_kg"]
        if not low - 0.001 <= cargo <= high + 0.001:
            raise ValueError(f"case {row['id']} is outside the combined load support")


def _validate_design(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if len(rows) != CASE_COUNT or any(set(row) != CASE_FIELDS for row in rows):
        raise ValueError(
            "wide roster rows do not match the registered count and schema"
        )
    ids = [str(row["id"]) for row in rows]
    if len(set(ids)) != CASE_COUNT:
        raise ValueError("wide roster contains duplicate case IDs")
    seed_values = [int(row["generation_seed"]) for row in rows]
    if seed_values != list(range(SEED_START, SEED_START + CASE_COUNT)):
        raise ValueError("wide roster does not use its contiguous fresh seed schedule")
    panel_counts = Counter(str(row["panel"]) for row in rows)
    if panel_counts != Counter({"nominal": 48, "shifted": 48, "coverage": 24}):
        raise ValueError(f"wide roster panel counts differ: {panel_counts}")
    by_cell_panel: Counter[tuple[str, str, str, str]] = Counter(
        (
            str(row["panel"]),
            str(row["family"]),
            str(row["distance"]),
            str(row["motion"]),
        )
        for row in rows
        if row["panel"] != "coverage"
    )
    if by_cell_panel != Counter(
        {(panel, *cell): 8 for panel in ("nominal", "shifted") for cell in CELLS}
    ):
        raise ValueError(
            "scored cases do not provide eight independent scenarios per cell and panel"
        )
    factor_counts = Counter(
        (
            str(row["family"]),
            str(row["distance"]),
            str(row["motion"]),
            str(row["shift_factor"]),
        )
        for row in rows
        if row["panel"] == "shifted"
    )
    expected_factors = {
        (family, distance, motion, factor): 2
        for family, distance, motion in CELLS
        for factor in ("distance-only", "clearance-speed", "load", "combined")
    }
    if factor_counts != Counter(expected_factors):
        raise ValueError(
            "shifted panels do not provide two cases per registered factor"
        )
    coverage = Counter(
        "descending-away" if row["family"] == "descending" else str(row["family"])
        for row in rows
        if row["panel"] == "coverage"
    )
    if coverage != Counter(
        {name: 6 for name in ("pad", "rising", "contact", "descending-away")}
    ):
        raise ValueError(f"coverage family counts differ: {coverage}")

    direction_counts: dict[str, dict[str, int]] = {}
    for panel in ("nominal", "shifted"):
        for family, distance, motion in CELLS:
            group = [
                row
                for row in rows
                if row["panel"] == panel
                and row["family"] == family
                and row["distance"] == distance
                and row["motion"] == motion
            ]
            counts = Counter(str(row["side"]) for row in group)
            if counts != Counter({"east": 4, "west": 4}):
                raise ValueError(
                    f"{panel}/{family}/{distance}/{motion} displacement directions are unbalanced"
                )
            halves = Counter(str(row["half"]) for row in group)
            bands = Counter(str(row["speed_band"]) for row in group)
            if halves != Counter({"A": 4, "B": 4}) or bands != Counter(
                {"low": 4, "high": 4}
            ):
                raise ValueError(
                    f"{panel}/{family}/{distance}/{motion} background quotas are unbalanced"
                )
            direction_counts[f"{panel}/{family}/{distance}/{motion}"] = dict(
                sorted(counts.items())
            )
    for family in ("pad", "rising", "contact", "descending"):
        group = [
            row
            for row in rows
            if row["panel"] == "coverage" and row["family"] == family
        ]
        counts = Counter(str(row["side"]) for row in group)
        if counts != Counter({"east": 3, "west": 3}):
            raise ValueError(
                f"coverage {family} does not balance target displacement direction"
            )
        direction_counts[f"coverage/{family}"] = dict(sorted(counts.items()))
    return {
        "panel_counts": dict(sorted(panel_counts.items())),
        "factor_counts": dict(
            sorted(Counter(str(row["shift_factor"]) for row in rows).items())
        ),
        "cell_panel_counts": {
            f"{panel}/{family}/{distance}/{motion}": count
            for (panel, family, distance, motion), count in sorted(
                by_cell_panel.items()
            )
        },
        "coverage_family_counts": dict(sorted(coverage.items())),
        "direction_counts": direction_counts,
    }


def _prepare(evidence: Path) -> dict[str, Any]:
    evidence = evidence.expanduser().resolve(strict=True)
    repo_root, output_course_root = live._evidence_layout(evidence)
    source_root = Path(__file__).resolve(strict=True).parents[2]
    inventory = live._inventory(repo_root, output_course_root)
    (
        source_origins,
        predecessors,
        physical_by_source,
        screen_state,
        _clearance_prepared,
    ) = _load_predecessors(repo_root)
    input_hashes = _collect_input_hashes(
        repo_root, source_root, screen_state, predecessors
    )
    used_origins: set[tuple[int, ...]] = set()
    used_physical: set[str] = set()
    rows: list[dict[str, Any]] = []
    backgrounds: list[dict[str, Any]] = []
    scenario_files: dict[str, bytes] = {}
    candidate_exclusions: list[dict[str, Any]] = []
    overlap_counts: Counter[str] = Counter()
    physical_overlap_counts: Counter[str] = Counter()
    source_inventory_counts = {
        name: len(values) for name, values in source_origins.items()
    }
    template = inventory["template"]["scenario"]

    for spec in [*_scored_specs(), *_coverage_specs()]:
        if spec["panel"] == "coverage":
            background, candidate, scenario = _make_coverage_case(spec, inventory)
            # Probe direction and label come from the realized starting state.
            delta = _target_delta(scenario)
            vx = float(scenario["initial_state"]["velocity_mps"]["x"])
            actual_motion = (
                "rest"
                if spec["family"] == "pad"
                else ("toward" if delta * vx > 0 else "away")
            )
            if spec["family"] == "descending" and actual_motion != "away":
                raise ValueError(f"coverage probe {spec['id']} is not descending away")
            spec = dict(spec)
            spec["side"] = "east" if delta > 0 else "west"
            spec["motion"] = actual_motion
            selected = (background, candidate, scenario)
        else:
            # The source sampler is deterministic and outcome-blind. Try its
            # eight same-family/shift candidates in seeded order, rejecting
            # any predecessor or within-roster origin/background collision.
            family = str(spec["family"])
            seed = int(spec["seed"])
            source_candidates = lateral._source_candidates(inventory, family, seed)
            matching = [
                candidate
                for candidate in source_candidates
                if candidate["family"] == family
                and candidate["shift"] == spec["generator_shift"]
            ]
            if len(matching) != live.CASES_PER_FAMILY_SHIFT:
                raise ValueError(f"source sampler count differs for {spec['id']}")
            start = mixed._randbelow(
                seed, f"entry-lateral-wide/{spec['id']}/candidate-index", len(matching)
            )
            selected = None
            for offset in range(len(matching)):
                candidate = matching[(start + offset) % len(matching)]
                background, candidate, scenario = _make_scored_case_from_candidate(
                    spec, inventory, candidate
                )
                family_name = str(spec["family"])
                origin_signature = tuple(
                    lateral.roster._origin_signature(scenario, family_name)
                )
                origin_mirror = tuple(
                    lateral.roster._origin_signature(scenario, family_name, mirror=True)
                )
                # Reflection preserves clearance, so derive the normalized
                # mirror by dropping that coordinate from the native signature.
                signature = (*origin_signature[:1], *origin_signature[2:])
                mirror_signature = (*origin_mirror[:1], *origin_mirror[2:])
                source_matches = _source_match_names(
                    signature, mirror_signature, source_origins
                )
                physical_hash = _normalized_background_hash(scenario)
                physical_matches = _physical_match_names(
                    physical_hash, physical_by_source
                )
                new_origin_match = (
                    signature in used_origins or mirror_signature in used_origins
                )
                new_physical_match = physical_hash in used_physical
                if (
                    source_matches
                    or physical_matches
                    or new_origin_match
                    or new_physical_match
                    or signature == mirror_signature
                ):
                    reasons = []
                    if source_matches:
                        reasons.extend(
                            f"direct_or_reflected_origin_overlap:{name}"
                            for name in source_matches
                        )
                        for name in source_matches:
                            overlap_counts[name] += 1
                    if physical_matches:
                        reasons.extend(
                            f"normalized_background_overlap:{name}"
                            for name in physical_matches
                        )
                        for name in physical_matches:
                            physical_overlap_counts[name] += 1
                    if new_origin_match:
                        reasons.append(
                            "direct_or_reflected_origin_overlap:new_wide_roster"
                        )
                    if new_physical_match:
                        reasons.append("normalized_background_overlap:new_wide_roster")
                    if signature == mirror_signature:
                        reasons.append("self_reflected_origin")
                    candidate_exclusions.append(
                        {
                            "block": str(spec["block"]),
                            "generation_seed": seed,
                            "candidate_index": int(candidate["index"]),
                            "candidate_id": str(candidate["id"]),
                            "reasons": reasons,
                        }
                    )
                    continue
                selected = (background, candidate, scenario)
                break
            if selected is None:
                raise ValueError(
                    f"no admissible outcome-blind background for {spec['id']}"
                )

        background, candidate, scenario = selected
        row = _case_row(
            scenario, spec, candidate if spec["panel"] != "coverage" else None
        )
        scenario_raw = json_bytes(scenario)
        row["sha256"] = sha256_bytes(scenario_raw)
        row["normalized_background_sha256"] = _normalized_background_hash(scenario)
        validation = _validate_scenario(
            row,
            scenario,
            template=template,
            source_origins=source_origins,
            physical_by_source=physical_by_source,
            used_origins=used_origins,
            used_physical=used_physical,
        )
        _expect_scored_ranges(row) if row["panel"] != "coverage" else None
        used_origins.update(
            (validation["normalized_origin"], validation["normalized_mirror"])
        )
        used_physical.add(validation["normalized_background_sha256"])
        rows.append(row)
        scenario_files[str(row["scenario"])] = scenario_raw
        backgrounds.append(
            {
                "block": str(row["block"]),
                "case_id": str(row["id"]),
                "family": str(row["family"]),
                "cell": str(row["cell"]),
                "panel": str(row["panel"]),
                "shift_factor": str(row["shift_factor"]),
                "half": str(row["half"]),
                "side": str(row["side"]),
                "speed_band": str(row["speed_band"]),
                "generation_seed": int(row["generation_seed"]),
                "generator_shift": str(row["generator_shift"]),
                "source_candidate_id": None
                if candidate is None
                else str(candidate["id"]),
                "source_candidate_sha256": None
                if candidate is None
                else str(candidate["sha256"]),
                "normalized_background_sha256": row["normalized_background_sha256"],
            }
        )

    design_counts = _validate_design(rows)
    if (
        len(backgrounds) != CASE_COUNT
        or len({row["normalized_background_sha256"] for row in rows}) != CASE_COUNT
    ):
        raise ValueError(
            "wide roster does not contain 120 genuinely distinct physical backgrounds"
        )
    origin_receipt = {
        "schema": "entry-lateral-wide-origin-exclusion-v1",
        "selected_case_count": len(rows),
        "selected_background_count": len(backgrounds),
        "prior_source_case_counts": source_inventory_counts,
        "candidate_exclusions": candidate_exclusions,
        "candidate_overlap_case_counts_by_source": dict(sorted(overlap_counts.items())),
        "normalized_background_overlap_counts_by_source": dict(
            sorted(physical_overlap_counts.items())
        ),
        "direct_or_reflected_overlaps_by_source": {
            name: 0 for name in sorted(source_inventory_counts)
        },
        "normalized_background_overlaps_by_source": {
            name: 0 for name in sorted(physical_by_source)
        },
        "direct_or_reflected_overlaps_between_new_backgrounds": 0,
        "normalized_background_overlaps_between_new_backgrounds": 0,
        "all_direct_and_reflected_origin_twins": 0,
        "origin_normalization": "target-relative displacement, clearance, vx, vy, attitude, angular rate, cargo, fuel, and signed pad separation at 1 mm / 1 microradian; predecessor comparison drops clearance to exclude paired-height reuse",
        "background_normalization": "entry-away physical normalization removes labels, metadata, and initial x/vx",
        "selected_cases": [
            {
                "id": str(row["id"]),
                "family": str(row["family"]),
                "panel": str(row["panel"]),
                "origin_signature_mm_urad": list(
                    lateral.roster._origin_signature(
                        json.loads(scenario_files[str(row["scenario"])]),
                        str(row["family"]),
                    )
                ),
                "clearance_free_origin_signature_mm_urad": list(
                    _clearance_free_signature(
                        json.loads(scenario_files[str(row["scenario"])]),
                        str(row["family"]),
                    )
                ),
                "normalized_background_sha256": str(
                    row["normalized_background_sha256"]
                ),
            }
            for row in rows
        ],
    }
    origin_raw = json_bytes(origin_receipt)
    helper_hashes = _helper_hashes(source_root)
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "generator": {
            "path": GENERATOR_RELATIVE,
            "sha256": sha256_bytes(Path(__file__).read_bytes()),
        },
        "helpers": helper_hashes,
        "plan_sha256": sha256_bytes(_plan_bytes()),
        "plan": PLAN,
        "design": {
            "outcome_blind": True,
            "game_or_simulator_runs": False,
            "case_count": CASE_COUNT,
            "background_count": CASE_COUNT,
            "scored_case_count": SCORED_CASE_COUNT,
            "coverage_case_count": COVERAGE_CASE_COUNT,
            "panel_counts": design_counts["panel_counts"],
            "cases_per_cell_panel": 8,
            "shifted_factors_per_cell": PLAN["shifted_factors_per_cell"],
            "coverage_cases_per_family": PLAN["coverage_cases_per_family"],
            "vertical_target_mps": VERTICAL_TARGET_MPS,
            "coverage_target_presets": None,
            "physics_hz": PHYSICS_HZ,
            "controller_hz": CONTROLLER_HZ,
            "native_ship_parameters": "vehicle geometry, thrust, fuel-burn, throttle, rotation, and touchdown limits are inherited from the retained game template; only dry mass changes with declared cargo",
            "range_basis": {
                "nominal_distance_m": PLAN["nominal_distance_support_m"],
                "nominal_speed_mps": PLAN["nominal_speed_support_mps"],
                "historical_family_clearance_and_speed_mps": {
                    family: {
                        "clearance_m": [
                            min(
                                float(row["origin"]["clearance_m"])
                                for row in inventory["rows"]
                                if row["family"] == family
                            ),
                            max(
                                float(row["origin"]["clearance_m"])
                                for row in inventory["rows"]
                                if row["family"] == family
                            ),
                        ],
                        "abs_vx_mps": [
                            min(
                                abs(float(row["origin"]["vx_mps"]))
                                for row in inventory["rows"]
                                if row["family"] == family
                            ),
                            max(
                                abs(float(row["origin"]["vx_mps"]))
                                for row in inventory["rows"]
                                if row["family"] == family
                            ),
                        ],
                    }
                    for family in ("apex", "descending")
                },
                "shifted_ranges": {
                    "distance_only_m": DISTANCE_SHIFT_M,
                    "clearance_speed": CLEARANCE_SPEED_SHIFT,
                    "cargo_kg": LOAD_CARGO_KG,
                    "combined": COMBINED_SHIFT,
                },
            },
            "quota_checks": design_counts,
            "origin_twin_rule": "direct/reflected normalized-origin signatures compared with every sealed predecessor source, including fit/test and recent clearance; selected backgrounds also require distinct physical normalization hashes",
        },
        "predecessors": predecessors,
        "input_hashes": input_hashes,
        "backgrounds": backgrounds,
        "cases": rows,
        "origin_exclusion": {
            "path": "origin-exclusion.json",
            "sha256": sha256_bytes(origin_raw),
        },
    }
    manifest_raw = json_bytes(manifest)
    return {
        "plan_raw": _plan_bytes(),
        "manifest": manifest,
        "manifest_raw": manifest_raw,
        "origin_exclusion": origin_receipt,
        "origin_exclusion_raw": origin_raw,
        "rows": rows,
        "backgrounds": backgrounds,
        "scenario_files": scenario_files,
        "source_origins": source_origins,
        "physical_by_source": physical_by_source,
        "inventory": inventory,
        "design_counts": design_counts,
        "candidate_exclusions": candidate_exclusions,
        "overlap_counts": dict(sorted(overlap_counts.items())),
        "physical_overlap_counts": dict(sorted(physical_overlap_counts.items())),
        "source_inventory_counts": source_inventory_counts,
    }


def _readback_from_disk(
    output: Path, prepared: Mapping[str, Any]
) -> tuple[dict[str, Any], bytes]:
    plan_raw, plan = _read_json(output / "plan.json")
    if plan_raw != prepared["plan_raw"] or plan.get("schema") != PLAN_SCHEMA:
        raise ValueError("written plan differs from the fixed wide-roster plan")
    manifest_raw, manifest = _read_json(output / "manifest.json")
    receipt_raw, receipt = _read_json(output / "origin-exclusion.json")
    if manifest_raw != prepared["manifest_raw"]:
        raise ValueError("written manifest differs from fresh deterministic preflight")
    if receipt_raw != prepared["origin_exclusion_raw"]:
        raise ValueError("written origin-exclusion receipt differs from preflight")
    if manifest.get("schema") != SCHEMA:
        raise ValueError("wide manifest has an unexpected schema")
    if receipt.get("schema") != "entry-lateral-wide-origin-exclusion-v1":
        raise ValueError("wide origin receipt has an unexpected schema")
    if manifest.get("generator") != {
        "path": GENERATOR_RELATIVE,
        "sha256": sha256_bytes(Path(__file__).read_bytes()),
    }:
        raise ValueError("wide manifest does not bind the current generator")
    if manifest.get("origin_exclusion") != {
        "path": "origin-exclusion.json",
        "sha256": sha256_bytes(receipt_raw),
    }:
        raise ValueError("wide manifest origin receipt reference/hash mismatch")
    if manifest.get("plan_sha256") != sha256_bytes(plan_raw):
        raise ValueError("wide manifest plan hash mismatch")

    rows = manifest.get("cases")
    if not isinstance(rows, list) or len(rows) != CASE_COUNT:
        raise ValueError("wide manifest does not contain exactly 120 case rows")
    if any(set(row) != CASE_FIELDS for row in rows):
        raise ValueError("wide manifest row schema differs from the declared fields")
    if any(
        row.get("vertical_target_mps") is not None
        for row in rows
        if row.get("panel") == "coverage"
    ):
        raise ValueError("coverage probes have a vertical target preset")

    used_origins: set[tuple[int, ...]] = set()
    used_physical: set[str] = set()
    scenarios: dict[str, dict[str, Any]] = {}
    selected_origins: list[dict[str, Any]] = []
    for row in rows:
        relative = str(row["scenario"])
        path = _safe_join(output, relative, "wide scenario")
        raw, scenario = _read_json(path)
        if sha256_bytes(raw) != row.get("sha256") or scenario.get("id") != row.get(
            "id"
        ):
            raise ValueError(f"wide scenario hash/ID mismatch: {row.get('id')}")
        expected = prepared["scenario_files"].get(relative)
        if expected is None or raw != expected:
            raise ValueError(
                f"written scenario differs from fresh deterministic preflight: {relative}"
            )
        check = _validate_scenario(
            row,
            scenario,
            template=prepared["inventory"]["template"]["scenario"],
            source_origins=prepared["source_origins"],
            physical_by_source=prepared["physical_by_source"],
            used_origins=used_origins,
            used_physical=used_physical,
        )
        if row["panel"] != "coverage":
            _expect_scored_ranges(row)
        used_origins.update((check["normalized_origin"], check["normalized_mirror"]))
        used_physical.add(check["normalized_background_sha256"])
        scenarios[relative] = scenario
        selected_origins.append(
            {
                "id": str(row["id"]),
                "signature": list(check["signature"]),
                "mirror": list(check["mirror"]),
                "normalized_origin": list(check["normalized_origin"]),
                "normalized_mirror": list(check["normalized_mirror"]),
                "normalized_background_sha256": check["normalized_background_sha256"],
            }
        )
    if len({str(row["scenario"]) for row in rows}) != CASE_COUNT:
        raise ValueError("wide manifest repeats a scenario path")
    if len(list((output / "scenarios").glob("*.json"))) != CASE_COUNT:
        raise ValueError(
            "wide scenario directory contains missing or extra JSON inputs"
        )
    design_counts = _validate_design(rows)
    for name, count in receipt.get(
        "direct_or_reflected_overlaps_by_source", {}
    ).items():
        if name not in prepared["source_origins"] or count != 0:
            raise ValueError(
                f"origin receipt contains a nonzero or unknown source count: {name}"
            )
    if receipt.get("direct_or_reflected_overlaps_by_source") != {
        name: 0 for name in sorted(prepared["source_origins"])
    }:
        raise ValueError(
            "origin receipt predecessor source list differs from fresh verification"
        )
    if receipt.get("normalized_background_overlaps_by_source") != {
        name: 0 for name in sorted(prepared["physical_by_source"])
    }:
        raise ValueError(
            "normalized-background receipt source list differs from fresh verification"
        )
    if receipt.get("all_direct_and_reflected_origin_twins") != 0:
        raise ValueError("origin receipt reports a direct/reflected twin")

    case_hashes = [
        {
            "id": str(row["id"]),
            "scenario": str(row["scenario"]),
            "sha256": str(row["sha256"]),
        }
        for row in rows
    ]
    readback = {
        "schema": "entry-lateral-wide-readback-v1",
        "status": "verified",
        "case_count": len(rows),
        "background_count": len(used_physical),
        "scored_case_count": SCORED_CASE_COUNT,
        "coverage_case_count": COVERAGE_CASE_COUNT,
        "panel_counts": design_counts["panel_counts"],
        "factor_counts": design_counts["factor_counts"],
        "cell_panel_counts": design_counts["cell_panel_counts"],
        "coverage_family_counts": design_counts["coverage_family_counts"],
        "direction_counts": design_counts["direction_counts"],
        "case_hashes": case_hashes,
        "manifest_sha256": sha256_bytes(manifest_raw),
        "origin_exclusion_sha256": sha256_bytes(receipt_raw),
        "all_direct_and_reflected_origin_twins": 0,
        "normalized_origin_overlaps_by_source": {
            name: 0 for name in sorted(prepared["source_origins"])
        },
        "normalized_background_overlaps_by_source": {
            name: 0 for name in sorted(prepared["physical_by_source"])
        },
        "direct_or_reflected_overlaps_between_new_backgrounds": 0,
        "normalized_background_overlaps_between_new_backgrounds": 0,
        "selected_origin_count": len(selected_origins),
        "selected_background_count": len(used_physical),
    }
    return readback, json_bytes(readback)


def _verify_seal(output: Path, readback_raw: bytes, plan_raw: bytes) -> str:
    seal_raw, seal = _read_json(output / "input-seal.json")
    if seal.get("schema") != "entry-lateral-wide-input-seal-v1":
        raise ValueError("wide input seal has an unexpected schema")
    if (
        seal.get("case_count") != CASE_COUNT
        or seal.get("background_count") != CASE_COUNT
    ):
        raise ValueError("wide input seal has unexpected case/background counts")
    expected_refs = {
        "plan": ("plan.json", sha256_bytes(plan_raw)),
        "manifest": (
            "manifest.json",
            sha256_bytes((output / "manifest.json").read_bytes()),
        ),
        "origin_exclusion": (
            "origin-exclusion.json",
            sha256_bytes((output / "origin-exclusion.json").read_bytes()),
        ),
        "readback": ("readback.json", sha256_bytes(readback_raw)),
    }
    for name, (filename, digest) in expected_refs.items():
        ref = seal.get(name, {})
        path = _safe_join(output, ref.get("path"), f"wide seal {name}")
        if (
            path.name != filename
            or sha256_bytes(path.read_bytes()) != digest
            or ref.get("sha256") != digest
        ):
            raise ValueError(f"wide input seal {name} reference/hash mismatch")
    if seal.get("case_hashes") != json.loads(readback_raw).get("case_hashes"):
        raise ValueError(
            "wide input seal case hashes differ from the verified readback"
        )
    return sha256_bytes(seal_raw)


def _summary(
    output: Path, prepared: Mapping[str, Any], *, dry_run: bool
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "status": "preflight" if dry_run else "verified",
        "output": str(output),
        "case_count": CASE_COUNT,
        "background_count": CASE_COUNT,
        "scored_case_count": SCORED_CASE_COUNT,
        "coverage_case_count": COVERAGE_CASE_COUNT,
        "panel_counts": prepared["design_counts"]["panel_counts"],
        "factor_counts": prepared["design_counts"]["factor_counts"],
        "manifest_sha256": sha256_bytes(prepared["manifest_raw"]),
        "origin_exclusion_sha256": sha256_bytes(prepared["origin_exclusion_raw"]),
        "case_fields": sorted(CASE_FIELDS),
        "dry_run": dry_run,
    }


def generate(evidence: Path, output: Path, *, dry_run: bool = False) -> dict[str, Any]:
    evidence = evidence.expanduser().resolve(strict=True)
    output = output.expanduser().resolve()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"create-only output path already exists: {output}")
    prepared = _prepare(evidence)
    summary = _summary(output, prepared, dry_run=dry_run)
    if dry_run:
        return summary
    output.mkdir(parents=True, exist_ok=False)
    (output / "scenarios").mkdir()
    _write_new(output / "plan.json", prepared["plan_raw"])
    for relative, data in sorted(prepared["scenario_files"].items()):
        _write_new(output / relative, data)
    _write_new(output / "origin-exclusion.json", prepared["origin_exclusion_raw"])
    _write_new(output / "manifest.json", prepared["manifest_raw"])
    readback, readback_raw = _readback_from_disk(output, prepared)
    _write_new(output / "readback.json", readback_raw)
    seal = {
        "schema": "entry-lateral-wide-input-seal-v1",
        "case_count": CASE_COUNT,
        "background_count": CASE_COUNT,
        "plan": {
            "path": "plan.json",
            "sha256": sha256_bytes((output / "plan.json").read_bytes()),
        },
        "manifest": {
            "path": "manifest.json",
            "sha256": sha256_bytes((output / "manifest.json").read_bytes()),
        },
        "origin_exclusion": {
            "path": "origin-exclusion.json",
            "sha256": sha256_bytes((output / "origin-exclusion.json").read_bytes()),
        },
        "readback": {
            "path": "readback.json",
            "sha256": sha256_bytes((output / "readback.json").read_bytes()),
        },
        "case_hashes": readback["case_hashes"],
    }
    _write_new(output / "input-seal.json", json_bytes(seal))
    seal_digest = _verify_seal(output, readback_raw, prepared["plan_raw"])
    summary.update(
        {
            "status": "verified",
            "input_seal_sha256": seal_digest,
            "readback_sha256": sha256_bytes(readback_raw),
            "all_direct_and_reflected_origin_twins": readback[
                "all_direct_and_reflected_origin_twins"
            ],
            "normalized_background_overlaps_between_new_backgrounds": readback[
                "normalized_background_overlaps_between_new_backgrounds"
            ],
            "dry_run": False,
        }
    )
    return summary


def verify(evidence: Path, output: Path) -> dict[str, Any]:
    evidence = evidence.expanduser().resolve(strict=True)
    output = output.expanduser().resolve(strict=True)
    if output.is_symlink() or not output.is_dir():
        raise ValueError(f"expected a regular wide-roster directory: {output}")
    prepared = _prepare(evidence)
    readback, readback_raw = _readback_from_disk(output, prepared)
    stored_readback_raw, stored_readback = _read_json(output / "readback.json")
    if stored_readback_raw != readback_raw or stored_readback != readback:
        raise ValueError(
            "stored wide-roster readback differs from fresh disk verification"
        )
    seal_digest = _verify_seal(output, readback_raw, prepared["plan_raw"])
    return {
        "schema": SCHEMA,
        "status": "verified",
        "output": str(output),
        "case_count": readback["case_count"],
        "background_count": readback["background_count"],
        "scored_case_count": readback["scored_case_count"],
        "coverage_case_count": readback["coverage_case_count"],
        "panel_counts": readback["panel_counts"],
        "factor_counts": readback["factor_counts"],
        "cell_panel_counts": readback["cell_panel_counts"],
        "coverage_family_counts": readback["coverage_family_counts"],
        "direction_counts": readback["direction_counts"],
        "input_seal_sha256": seal_digest,
        "manifest_sha256": readback["manifest_sha256"],
        "origin_exclusion_sha256": readback["origin_exclusion_sha256"],
        "readback_sha256": sha256_bytes(readback_raw),
        "case_fields": sorted(CASE_FIELDS),
        "all_direct_and_reflected_origin_twins": readback[
            "all_direct_and_reflected_origin_twins"
        ],
        "normalized_origin_overlaps_by_source": readback[
            "normalized_origin_overlaps_by_source"
        ],
        "normalized_background_overlaps_by_source": readback[
            "normalized_background_overlaps_by_source"
        ],
        "normalized_background_overlaps_between_new_backgrounds": readback[
            "normalized_background_overlaps_between_new_backgrounds"
        ],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("generate", "verify"):
        child = subparsers.add_parser(command)
        child.add_argument("--evidence", type=Path, required=True)
        child.add_argument("--output", type=Path, required=True)
        if command == "generate":
            child.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = (
            generate(args.evidence, args.output, dry_run=args.dry_run)
            if args.command == "generate"
            else verify(args.evidence, args.output)
        )
        print(json.dumps(result, indent=2, sort_keys=True))
    except (
        FileExistsError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AssertionError,
    ) as error:
        print(f"entry lateral wide roster: error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
