"""Create a fresh, outcome-free roster for the 2D game-control handoff study.

The roster is derived from inventoried whole-motion scenarios. It does not run
the simulator or read controller outcomes. Scenario and manifest writes are
create-only. Run with ``--evidence REPO_ROOT --output NEW_DIRECTORY``.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any, Iterable, Mapping

import mixed_motion_draws as mixed


SCHEMA = "live-handoff-roster-v1"
GENERATOR_RELATIVE = "experiments/course-planner/live_handoff_roster.py"
SEED = 20261130
FAMILIES = ("pad", "rising", "apex", "descending", "contact")
SHIFTS = ("nominal", "shifted")
CASES_PER_FAMILY_SHIFT = 8
PHYSICS_HZ = 120
CONTROLLER_HZ = 60
BASE_DRY_MASS_KG = 7_200.0
SOURCE_PAD_ID = "pad_source"
TARGET_PAD_ID = "pad_main"
FAMILY_ALIASES = {
    "pad-source-rest": "pad",
    "rising-near-same-position": "rising",
    "near-apex-coast": "apex",
    "descending-recovery": "descending",
    "near-contact": "contact",
}
LEGACY_FAMILY_BY_ID = {
    "pad-light-source-rest-474m": "pad",
    "pad-full-cargo-mirrored-rest-474m": "pad",
    "rising-normal-full-fuel": "rising",
    "rising-heavy-slow-partial-fuel": "rising",
    "near-apex-east-fast-coast": "apex",
    "near-apex-west-slower-coast": "apex",
    "descending-undershoot": "descending",
    "descending-beyond-pad-moving-away": "descending",
    "near-contact-nominal": "contact",
    "near-contact-drifting": "contact",
}
SCALED_FIELDS = {
    "clearance_m": ("clearance_m", 1_000),
    "vx_mps": ("vx_mps", 1_000),
    "vy_mps": ("vy_mps", 1_000),
    "attitude_rad": ("attitude_rad", 1_000_000),
    "angular_rate_radps": ("angular_rate_radps", 1_000_000),
    "cargo_kg": ("cargo_kg", 1_000),
    "fuel_kg": ("fuel_kg", 1),
    "pad_separation_m": ("pad_separation_m", 1_000),
    "target_pad_center_x_m": ("target_pad_center_x_m", 1_000),
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n").encode()


def write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def read_json(path: Path) -> tuple[bytes, dict[str, Any]]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular non-symlink JSON file: {path}")
    raw = path.read_bytes()
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return raw, value


def _read_list_json(path: Path) -> tuple[bytes, list[dict[str, Any]]]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular non-symlink JSON file: {path}")
    raw = path.read_bytes()
    value = json.loads(raw)
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError(f"expected a JSON array of objects: {path}")
    return raw, value


def _evidence_layout(evidence: Path) -> tuple[Path, Path]:
    evidence = evidence.resolve(strict=True)
    if (evidence / "outputs" / "course-planner").is_dir():
        return evidence, evidence / "outputs" / "course-planner"
    if evidence.name == "course-planner" and evidence.is_dir():
        return evidence.parent.parent, evidence
    raise ValueError(
        "--evidence must be a repository root containing outputs/course-planner"
    )


def _relative(path: Path, repo_root: Path) -> str:
    return path.resolve(strict=True).relative_to(repo_root).as_posix()


def _safe_join(root: Path, relative: object, label: str) -> Path:
    rel = Path(str(relative))
    if rel.is_absolute() or not rel.parts or ".." in rel.parts:
        raise ValueError(f"{label} must be a safe relative path: {relative!r}")
    path = root / rel
    if path.is_symlink():
        raise ValueError(f"{label} must not be a symlink: {path}")
    return path


def _canonical_family(value: object) -> str:
    family = str(value)
    family = FAMILY_ALIASES.get(family, family)
    if family not in FAMILIES:
        raise ValueError(f"unknown historical family: {value!r}")
    return family


def _scenario_origin(scenario: Mapping[str, Any], family: str) -> dict[str, float]:
    pads = {
        str(pad.get("id")): pad
        for pad in scenario.get("world", {}).get("landing_pads", [])
        if isinstance(pad, Mapping)
    }
    if SOURCE_PAD_ID not in pads or TARGET_PAD_ID not in pads:
        raise ValueError(f"scenario {scenario.get('id')} lacks source/target pads")
    source = pads[SOURCE_PAD_ID]
    target = pads[TARGET_PAD_ID]
    state = scenario.get("initial_state", {})
    position = state.get("position_m", {})
    velocity = state.get("velocity_mps", {})
    vehicle = scenario.get("vehicle", {})
    geometry = vehicle.get("geometry", {})
    clearance = (
        float(position["y"])
        - float(geometry["touchdown_base_offset_m"])
        - float(target["surface_y_m"])
    )
    target_delta = (
        float(target["center_x_m"]) - float(source["center_x_m"])
        if family == "pad"
        else float(target["center_x_m"]) - float(position["x"])
    )
    values = {
        "target_delta_x_m": round(target_delta, 3),
        "clearance_m": round(clearance, 3),
        "vx_mps": round(float(velocity["x"]), 3),
        "vy_mps": round(float(velocity["y"]), 3),
        "attitude_rad": round(float(state["attitude_rad"]), 6),
        "angular_rate_radps": round(float(state["angular_rate_radps"]), 6),
        "cargo_kg": round(float(vehicle["dry_mass_kg"]) - BASE_DRY_MASS_KG, 3),
        "fuel_kg": round(float(vehicle["initial_fuel_kg"]), 3),
        "pad_separation_m": round(
            abs(float(target["center_x_m"]) - float(source["center_x_m"])), 3
        ),
        "signed_pad_separation_m": round(
            float(target["center_x_m"]) - float(source["center_x_m"]), 3
        ),
        "target_pad_center_x_m": round(float(target["center_x_m"]), 3),
    }
    if not all(math.isfinite(value) for value in values.values()):
        raise ValueError(f"scenario {scenario.get('id')} contains non-finite origin data")
    return values


def _validate_historical_scenario(
    scenario: Mapping[str, Any], family: str, label: str
) -> dict[str, float]:
    scenario_id = str(scenario.get("id", ""))
    if not scenario_id:
        raise ValueError(f"{label} scenario has no ID")
    mission = scenario.get("mission", {})
    if "transfer_route" in mission or mission.get("goal", {}).get("kind") != "landing_on_pad":
        raise ValueError(f"{label} scenario is not a route-free pad-landing start: {scenario_id}")
    if mission.get("goal", {}).get("target_pad_id") != TARGET_PAD_ID:
        raise ValueError(f"{label} scenario does not target {TARGET_PAD_ID}: {scenario_id}")
    if len(scenario.get("world", {}).get("landing_pads", [])) != 2:
        raise ValueError(f"{label} scenario must contain exactly two pads: {scenario_id}")
    sim = scenario.get("sim", {})
    if sim.get("physics_hz") != PHYSICS_HZ:
        raise ValueError(f"{label} scenario is not at {PHYSICS_HZ} Hz: {scenario_id}")
    origin = _scenario_origin(scenario, family)
    if origin["pad_separation_m"] <= 0:
        raise ValueError(f"{label} scenario has coincident pads: {scenario_id}")
    if not 0.0 <= origin["cargo_kg"] <= 4_500.0:
        raise ValueError(f"{label} scenario cargo is outside game bounds: {scenario_id}")
    vehicle = scenario["vehicle"]
    if not 0.0 < origin["fuel_kg"] <= float(vehicle["max_fuel_kg"]):
        raise ValueError(f"{label} scenario fuel is outside tank bounds: {scenario_id}")
    if sim.get("controller_hz") != CONTROLLER_HZ:
        raise ValueError(f"{label} scenario is not at {CONTROLLER_HZ} Hz command cadence: {scenario_id}")
    return origin


def _inventory(evidence: Path, course_root: Path) -> dict[str, Any]:
    inventory_rows: list[dict[str, Any]] = []
    source_records: list[dict[str, Any]] = []

    def add(
        *,
        scenario_path: Path,
        family: str,
        cohort: str,
        expected_sha256: str | None,
        source_path: Path,
        row_id: str | None = None,
    ) -> None:
        raw, scenario = read_json(scenario_path)
        digest = sha256_bytes(raw)
        if expected_sha256 is not None and digest != expected_sha256:
            raise ValueError(f"historical scenario hash mismatch: {scenario_path}")
        family = _canonical_family(family)
        if row_id is not None and scenario.get("id") != row_id:
            raise ValueError(f"historical ID mismatch: expected {row_id}, got {scenario.get('id')}")
        origin = _validate_historical_scenario(scenario, family, cohort)
        inventory_rows.append(
            {
                "cohort": cohort,
                "family": family,
                "id": str(scenario["id"]),
                "path": _relative(scenario_path, evidence),
                "sha256": digest,
                "scenario": scenario,
                "origin": origin,
                "source_path": _relative(source_path, evidence),
            }
        )

    legacy_root = course_root / "whole-flight-motion.x2rUyGGb"
    legacy_scenarios = legacy_root / "scenarios"
    legacy_roster_path = legacy_scenarios / "roster.json"
    legacy_roster_bytes, legacy_roster = read_json(legacy_roster_path)
    if legacy_roster.get("schema") != "whole-flight-motion-roster-v1":
        raise ValueError("legacy whole-flight roster has an unexpected schema")
    legacy_cases = legacy_roster.get("cases")
    if not isinstance(legacy_cases, list) or len(legacy_cases) != 10:
        raise ValueError("legacy whole-flight roster must contain ten physical cases")
    legacy_counts: Counter[str] = Counter()
    for row in legacy_cases:
        family = LEGACY_FAMILY_BY_ID.get(str(row.get("id")))
        if family is None:
            raise ValueError(f"unrecognized legacy whole-flight case: {row.get('id')}")
        family_name = _canonical_family(row.get("family"))
        if family_name != family:
            raise ValueError(f"legacy family mismatch for {row.get('id')}")
        scenario_path = _safe_join(legacy_root, row.get("path"), "legacy scenario path")
        add(
            scenario_path=scenario_path,
            family=family,
            cohort="whole-flight-motion-legacy",
            expected_sha256=str(row.get("scenario_sha256")),
            source_path=legacy_roster_path,
            row_id=str(row.get("id")),
        )
        legacy_counts[family] += 1
    if legacy_counts != Counter({family: 2 for family in FAMILIES}):
        raise ValueError("legacy roster must contain two physical cases per family")
    source_records.append(
        {
            "cohort": "whole-flight-motion-legacy",
            "manifest": _relative(legacy_roster_path, evidence),
            "manifest_sha256": sha256_bytes(legacy_roster_bytes),
            "referenced_case_count": len(legacy_cases),
            "family_counts": dict(sorted(legacy_counts.items())),
            "status": "inventoried-and-hash-verified",
        }
    )

    ppo_root = course_root / "whole-motion-ppo.PKEhnc5z" / "roster-v2"
    ppo_rows = 0
    ppo_counts: Counter[str] = Counter()
    ppo_split_counts: dict[str, int] = {}
    for split, expected_count in (("train", 400), ("dev", 10), ("panel", 40), ("legacy", 10)):
        manifest_path = ppo_root / "inputs" / f"{split}.json"
        manifest_bytes, rows = _read_list_json(manifest_path)
        if len(rows) != expected_count:
            raise ValueError(f"PPO roster-v2 {split} manifest expected {expected_count} rows, got {len(rows)}")
        ppo_split_counts[split] = len(rows)
        for row in rows:
            family = _canonical_family(row.get("family"))
            scenario_path = _safe_join(ppo_root, row.get("path"), "PPO scenario path")
            add(
                scenario_path=scenario_path,
                family=family,
                cohort=f"whole-motion-ppo-roster-v2-{split}",
                expected_sha256=str(row.get("scenario_sha256")),
                source_path=manifest_path,
                row_id=str(row.get("id")),
            )
            ppo_counts[family] += 1
            ppo_rows += 1
        source_records.append(
            {
                "cohort": f"whole-motion-ppo-roster-v2-{split}",
                "manifest": _relative(manifest_path, evidence),
                "manifest_sha256": sha256_bytes(manifest_bytes),
                "referenced_case_count": len(rows),
                "family_counts": dict(sorted(Counter(_canonical_family(row["family"]) for row in rows).items())),
                "status": "inventoried-and-hash-verified",
            }
        )
    if ppo_counts != Counter({family: 92 for family in FAMILIES}):
        raise ValueError("PPO roster-v2 must expose 92 inputs per family across all four splits")
    ppo_verification_path = ppo_root / "inputs" / "verification.json"
    ppo_verification_bytes, ppo_verification = read_json(ppo_verification_path)
    if ppo_verification.get("schema") != "mixed-motion-input-verification-v1":
        raise ValueError("PPO roster-v2 verification record has an unexpected schema")
    source_records.append(
        {
            "cohort": "whole-motion-ppo-roster-v2-verification",
            "manifest": _relative(ppo_verification_path, evidence),
            "manifest_sha256": sha256_bytes(ppo_verification_bytes),
            "referenced_case_count": ppo_verification.get("fresh_scenarios"),
            "family_counts": {},
            "status": "schema-checked; scenario files verified through split manifests",
        }
    )

    imitation_root = course_root / "whole-motion-imitation.S1r32khy"
    imitation_manifest_path = imitation_root / "dev" / "manifest.json"
    imitation_manifest_bytes, imitation_manifest = read_json(imitation_manifest_path)
    imitation_rows = imitation_manifest.get("rows")
    if (
        imitation_manifest.get("schema") != "whole-motion-imitation-dev-roster-v1"
        or not isinstance(imitation_rows, list)
        or len(imitation_rows) != 20
    ):
        raise ValueError("imitation dev roster is missing or has an unexpected shape")
    imitation_counts: Counter[str] = Counter()
    for row in imitation_rows:
        family = _canonical_family(row.get("family"))
        scenario_path = _safe_join(imitation_root, row.get("path"), "imitation scenario path")
        add(
            scenario_path=scenario_path,
            family=family,
            cohort="whole-motion-imitation-dev",
            expected_sha256=str(row.get("sha256")),
            source_path=imitation_manifest_path,
            row_id=str(row.get("id")),
        )
        imitation_counts[family] += 1
    if imitation_counts != Counter({family: 4 for family in FAMILIES}):
        raise ValueError("imitation dev roster must expose four inputs per family")
    source_records.append(
        {
            "cohort": "whole-motion-imitation-dev",
            "manifest": _relative(imitation_manifest_path, evidence),
            "manifest_sha256": sha256_bytes(imitation_manifest_bytes),
            "referenced_case_count": len(imitation_rows),
            "family_counts": dict(sorted(imitation_counts.items())),
            "status": str(imitation_manifest.get("status")),
        }
    )

    reflection_root = course_root / "whole-motion-reflection.PVdcYk3k" / "reflected-inputs"
    if reflection_root.is_dir():
        reflection_paths = sorted(reflection_root.glob("*.json"))
        if len(reflection_paths) != 20:
            raise ValueError(f"reflected-input inventory expected 20 cases, got {len(reflection_paths)}")
        reflection_counts: Counter[str] = Counter()
        for scenario_path in reflection_paths:
            _, scenario = read_json(scenario_path)
            metadata = scenario.get("metadata", {})
            family = _canonical_family(metadata.get("roster_family"))
            scenario_id = str(scenario.get("id", ""))
            if not scenario_id.endswith("-reflected"):
                raise ValueError(f"reflected input lacks the reflected ID marker: {scenario_id}")
            add(
                scenario_path=scenario_path,
                family=family,
                cohort="whole-motion-reflection-dev",
                expected_sha256=None,
                source_path=scenario_path,
                row_id=scenario_id,
            )
            reflection_counts[family] += 1
        if reflection_counts != Counter({family: 4 for family in FAMILIES}):
            raise ValueError("reflection roster must expose four inputs per family")
        source_records.append(
            {
                "cohort": "whole-motion-reflection-dev",
                "manifest": _relative(reflection_root, evidence),
                "manifest_sha256": None,
                "referenced_case_count": len(reflection_paths),
                "family_counts": dict(sorted(reflection_counts.items())),
                "status": "inventoried; direct scenario hashes recorded",
            }
        )
    else:
        source_records.append(
            {
                "cohort": "whole-motion-reflection-dev",
                "manifest": _relative(reflection_root, evidence),
                "manifest_sha256": None,
                "referenced_case_count": 0,
                "family_counts": {},
                "status": "absent",
            }
        )

    unique_by_hash: dict[str, dict[str, Any]] = {}
    for row in inventory_rows:
        record = unique_by_hash.setdefault(
            row["sha256"],
            {
                "cohort": row["cohort"],
                "family": row["family"],
                "id": row["id"],
                "path": row["path"],
                "sha256": row["sha256"],
                "origin": row["origin"],
                "scenario": row["scenario"],
                "source_path": row["source_path"],
                "source_refs": [],
            },
        )
        if record["family"] != row["family"]:
            raise ValueError(f"identical historical bytes have conflicting families: {row['sha256']}")
        record["source_refs"].append(
            {"cohort": row["cohort"], "path": row["path"], "source_path": row["source_path"]}
        )
    unique_rows = list(unique_by_hash.values())
    expected_total = 500 if reflection_root.is_dir() else 480
    if len(unique_rows) != expected_total:
        raise ValueError(f"historical unique scenario count expected {expected_total}, got {len(unique_rows)}")
    family_counts = Counter(row["family"] for row in unique_rows)
    expected_family_count = expected_total // len(FAMILIES)
    if family_counts != Counter({family: expected_family_count for family in FAMILIES}):
        raise ValueError(f"historical unique family counts differ from expectation: {family_counts}")

    grouped: dict[str, list[dict[str, Any]]] = {family: [] for family in FAMILIES}
    for row in unique_rows:
        grouped[row["family"]].append(row)
    family_summary: dict[str, Any] = {}
    for family, rows in grouped.items():
        deltas = [row["origin"]["target_delta_x_m"] for row in rows]
        max_abs = max(abs(value) for value in deltas)
        maximum_sources = [
            {
                "id": row["id"],
                "cohort": row["cohort"],
                "path": row["path"],
                "sha256": row["sha256"],
                "value_m": row["origin"]["target_delta_x_m"],
                "source_path": row["source_path"],
            }
            for row in rows
            if math.isclose(abs(row["origin"]["target_delta_x_m"]), max_abs, abs_tol=1e-9)
        ]
        feature_ranges: dict[str, dict[str, float]] = {}
        for feature, (source_key, _scale) in SCALED_FIELDS.items():
            values = [row["origin"][source_key] for row in rows]
            feature_ranges[feature] = {"min": min(values), "max": max(values)}
        feature_ranges["target_delta_x_m"] = {"min": min(deltas), "max": max(deltas)}
        negative = [value for value in deltas if value < 0]
        positive = [value for value in deltas if value > 0]
        if not negative or not positive:
            raise ValueError(f"historical family lacks both displacement directions: {family}")
        family_summary[family] = {
            "unique_scenario_count": len(rows),
            "historical_max_abs_target_displacement_m": max_abs,
            "maximum_sources": maximum_sources,
            "signed_target_displacement_ranges_m": {
                "negative": {"min": min(negative), "max": max(negative)},
                "positive": {"min": min(positive), "max": max(positive)},
            },
            "feature_ranges": feature_ranges,
        }

    return {
        "source_references": len(inventory_rows),
        "unique_scenario_count": len(unique_rows),
        "deduplicated_reference_count": len(inventory_rows) - len(unique_rows),
        "family_counts": dict(sorted(family_counts.items())),
        "sources": source_records,
        "families": family_summary,
        "rows": unique_rows,
        "template": _select_template(inventory_rows),
    }


def _select_template(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    selected = next(
        (
            row
            for row in rows
            if row["cohort"] == "whole-flight-motion-legacy"
            and row["id"] == "pad-light-source-rest-474m"
        ),
        None,
    )
    if selected is None:
        raise ValueError("missing retained pad-light scenario template")
    scenario = selected["scenario"]
    if scenario.get("metadata", {}).get("base_scenario_id") != mixed.BASE_SCENARIO_ID:
        raise ValueError("retained pad template does not derive from the expected game scenario")
    pads = {pad.get("id"): pad for pad in scenario["world"]["landing_pads"]}
    if SOURCE_PAD_ID not in pads or TARGET_PAD_ID not in pads:
        raise ValueError("retained pad template lacks explicit pad IDs")
    vehicle = scenario["vehicle"]
    if not math.isclose(float(vehicle["dry_mass_kg"]), BASE_DRY_MASS_KG, abs_tol=1e-9):
        raise ValueError("retained pad template is not the empty game vehicle")
    return {
        "scenario": deepcopy(scenario),
        "id": str(selected["id"]),
        "path": str(selected["path"]),
        "sha256": str(selected["sha256"]),
        "base_input_sha256": str(scenario["metadata"]["base_input_sha256"]),
    }


def _scaled_limits(rows: Iterable[Mapping[str, Any]], family: str, key: str, scale: int) -> tuple[int, int]:
    values = [int(round(float(row["origin"][key]) * scale)) for row in rows if row["family"] == family]
    if not values:
        raise ValueError(f"no historical values for {family}.{key}")
    return min(values), max(values)


def _signed_delta_limits(rows: Iterable[Mapping[str, Any]], family: str, sign: int) -> tuple[int, int]:
    values = [
        int(round(float(row["origin"]["target_delta_x_m"]) * 1_000))
        for row in rows
        if row["family"] == family and math.copysign(1, row["origin"]["target_delta_x_m"]) == sign
    ]
    magnitudes = [abs(value) for value in values]
    if not magnitudes:
        raise ValueError(f"historical family {family} lacks displacement direction {sign:+d}")
    return min(magnitudes), max(magnitudes)


def _range_draw(family_rows: Iterable[Mapping[str, Any]], family: str, key: str, scale: int, tag: str) -> int:
    low, high = _scaled_limits(family_rows, family, key, scale)
    return mixed._uniform_int(SEED, tag, low, high)


def _origin_signature(scenario: Mapping[str, Any], family: str, *, mirror: bool = False) -> tuple[int, ...]:
    origin = _scenario_origin(scenario, family)
    values = (
        round(origin["target_delta_x_m"] * 1_000),
        round(origin["clearance_m"] * 1_000),
        round(origin["vx_mps"] * 1_000),
        round(origin["vy_mps"] * 1_000),
        round(origin["attitude_rad"] * 1_000_000),
        round(origin["angular_rate_radps"] * 1_000_000),
        round(origin["cargo_kg"] * 1_000),
        round(origin["fuel_kg"]),
        round(origin["signed_pad_separation_m"] * 1_000),
    )
    if not mirror:
        return values
    return (-values[0], values[1], -values[2], values[3], -values[4], -values[5], values[6], values[7], -values[8])


def _shifted_delta_limits(max_abs_m: float) -> tuple[int, int]:
    maximum_mm = round(max_abs_m * 1_000)
    low = int((Decimal(maximum_mm) * Decimal("1.05")).to_integral_value(rounding=ROUND_CEILING))
    high = int((Decimal(maximum_mm) * Decimal("1.15")).to_integral_value(rounding=ROUND_FLOOR))
    if low > high:
        raise ValueError(f"no 1 mm displacement fits the 105%-115% band above {max_abs_m:g} m")
    return low, high


def _make_case(
    *,
    template: Mapping[str, Any],
    base_sha256: str,
    family: str,
    shift: str,
    index: int,
    family_rows: list[dict[str, Any]],
    historical_max_m: float,
    target_sign: int,
    vx_sign: int,
) -> dict[str, Any]:
    case_id = f"handoff-{family}-{shift}-{index:03d}"
    if shift == "shifted":
        delta_low, delta_high = _shifted_delta_limits(historical_max_m)
    else:
        delta_low, delta_high = _signed_delta_limits(family_rows, family, target_sign)
    magnitude_mm = mixed._uniform_int(SEED, f"{case_id}/target-delta", delta_low, delta_high)
    target_delta_mm = target_sign * magnitude_mm

    if family == "pad":
        pad_separation_mm = magnitude_mm
        clearance_mm = 0
        vx_mmps = 0
        vy_mmps = 0
        attitude_urad = 0
        angular_rate_uradps = 0
    else:
        pad_low, pad_high = _scaled_limits(family_rows, family, "pad_separation_m", 1_000)
        pad_separation_mm = mixed._uniform_int(SEED, f"{case_id}/pad-separation", pad_low, pad_high)
        clearance_mm = _range_draw(family_rows, family, "clearance_m", 1_000, f"{case_id}/clearance")
        vx_key = "vx_mps"
        vx_values = [
            int(round(row["origin"][vx_key] * 1_000))
            for row in family_rows
            if row["family"] == family and math.copysign(1, row["origin"][vx_key]) == vx_sign
        ]
        if not vx_values:
            raise ValueError(f"historical family {family} lacks horizontal velocity sign {vx_sign:+d}")
        vx_mmps = mixed._uniform_int(
            SEED, f"{case_id}/vx", min(vx_values), max(vx_values)
        )
        vy_mmps = _range_draw(family_rows, family, "vy_mps", 1_000, f"{case_id}/vy")
        attitude_urad = _range_draw(family_rows, family, "attitude_rad", 1_000_000, f"{case_id}/attitude")
        angular_rate_uradps = _range_draw(
            family_rows, family, "angular_rate_radps", 1_000_000, f"{case_id}/angular-rate"
        )

    cargo_g = _range_draw(family_rows, family, "cargo_kg", 1_000, f"{case_id}/cargo")
    fuel_kg = _range_draw(family_rows, family, "fuel_kg", 1, f"{case_id}/fuel")
    target_x_mm = _range_draw(family_rows, family, "target_pad_center_x_m", 1_000, f"{case_id}/target-pad-x")
    source_x_mm = target_x_mm - target_sign * pad_separation_mm
    values = {
        "target_delta_mm": target_delta_mm,
        "clearance_mm": clearance_mm,
        "vx_mmps": vx_mmps,
        "vy_mmps": vy_mmps,
        "attitude_urad": attitude_urad,
        "angular_rate_uradps": angular_rate_uradps,
        "cargo_kg": cargo_g / 1_000,
        "fuel_kg": fuel_kg,
    }
    scenario = mixed._scenario(
        template,
        seed=SEED,
        base_sha256=base_sha256,
        split=f"live-{shift}",
        group_id=case_id,
        family=family,
        source_x_mm=source_x_mm,
        target_x_mm=target_x_mm,
        values=values,
    )
    scenario["id"] = case_id
    scenario["name"] = f"Live handoff fresh parent: {family} {shift} {index:03d}"
    metadata = scenario["metadata"]
    metadata.update(
        {
            "scenario_generation": SCHEMA,
            "source_generator_schema": mixed.SCHEMA,
            "source_generator_path": mixed.GENERATOR_RELATIVE,
            "roster_family": family,
            "origin_group": case_id,
            "origin_split": shift,
            "fresh_parent": "true",
            "displacement_rule": "historical-max-abs-target-delta",
            "historical_max_abs_target_displacement_m": f"{historical_max_m:.3f}",
        }
    )
    scenario["tags"] = sorted(set(scenario.get("tags", [])) | {"live_handoff_parent", shift})
    origin = _scenario_origin(scenario, family)
    return {
        "id": case_id,
        "family": family,
        "shift": shift,
        "scenario": f"scenarios/{case_id}.json",
        "parent_id": case_id,
        "scenario_object": scenario,
        "origin": origin,
        "target_sign": target_sign,
        "vx_sign": vx_sign,
        "target_delta_mm": target_delta_mm,
        "pad_separation_mm": pad_separation_mm,
    }


def _all_other_feature_ranges(family_rows: list[dict[str, Any]], family: str) -> dict[str, dict[str, float]]:
    source_keys = {
        "clearance_m": "clearance_m",
        "vx_mps": "vx_mps",
        "vy_mps": "vy_mps",
        "attitude_rad": "attitude_rad",
        "angular_rate_radps": "angular_rate_radps",
        "cargo_kg": "cargo_kg",
        "fuel_kg": "fuel_kg",
        "pad_separation_m": "pad_separation_m",
        "target_pad_center_x_m": "target_pad_center_x_m",
    }
    ranges = {
        field: {
            "min": min(row["origin"][key] for row in family_rows if row["family"] == family),
            "max": max(row["origin"][key] for row in family_rows if row["family"] == family),
        }
        for field, key in source_keys.items()
        if not (family == "pad" and field == "pad_separation_m")
    }
    return ranges


def _build_cases(inventory: Mapping[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    coverage: dict[str, Any] = {}
    template = inventory["template"]["scenario"]
    base_sha256 = inventory["template"]["base_input_sha256"]
    family_rows = inventory["rows"]

    for family in FAMILIES:
        historical = inventory["families"][family]
        maximum = float(historical["historical_max_abs_target_displacement_m"])
        group_rows: list[dict[str, Any]] = []
        for shift in SHIFTS:
            target_signs = mixed._balanced_signs(SEED, f"{family}/{shift}/target-directions", CASES_PER_FAMILY_SHIFT)
            vx_signs = (
                [0] * CASES_PER_FAMILY_SHIFT
                if family == "pad"
                else mixed._balanced_signs(SEED, f"{family}/{shift}/vx-directions", CASES_PER_FAMILY_SHIFT)
            )
            for index, (target_sign, vx_sign) in enumerate(zip(target_signs, vx_signs, strict=True)):
                case = _make_case(
                    template=template,
                    base_sha256=base_sha256,
                    family=family,
                    shift=shift,
                    index=index,
                    family_rows=family_rows,
                    historical_max_m=maximum,
                    target_sign=target_sign,
                    vx_sign=vx_sign,
                )
                case["sha256"] = sha256_bytes(json_bytes(case["scenario_object"]))
                group_rows.append(case)
                cases.append(case)

        family_coverage: dict[str, Any] = {}
        history_signed = historical["signed_target_displacement_ranges_m"]
        history_other = _all_other_feature_ranges(family_rows, family)
        for shift in SHIFTS:
            selected = [row for row in group_rows if row["shift"] == shift]
            deltas = [row["origin"]["target_delta_x_m"] for row in selected]
            directions = Counter("positive" if value > 0 else "negative" for value in deltas)
            ratios = [abs(value) / maximum for value in deltas]
            fields: dict[str, Any] = {}
            all_within = True
            for key, bounds in history_other.items():
                values = [row["origin"][key] for row in selected]
                within = all(bounds["min"] - 1e-9 <= value <= bounds["max"] + 1e-9 for value in values)
                fields[key] = {
                    "historical_range": bounds,
                    "generated_range": {"min": min(values), "max": max(values)},
                    "within_historical_range": within,
                }
                all_within = all_within and within
            if directions != Counter({"negative": 4, "positive": 4}):
                raise ValueError(f"{family}/{shift} does not cover both displacement directions evenly")
            if family != "pad":
                velocity_directions = Counter("positive" if row["origin"]["vx_mps"] > 0 else "negative" for row in selected)
                if velocity_directions != Counter({"negative": 4, "positive": 4}):
                    raise ValueError(f"{family}/{shift} does not cover horizontal velocity directions evenly")
            if not all_within:
                raise ValueError(f"{family}/{shift} has a non-displacement feature outside history")
            if shift == "nominal":
                for value in deltas:
                    signed_limits = history_signed["positive" if value > 0 else "negative"]
                    low_magnitude = min(abs(signed_limits["min"]), abs(signed_limits["max"]))
                    high_magnitude = max(abs(signed_limits["min"]), abs(signed_limits["max"]))
                    if not low_magnitude - 1e-9 <= abs(value) <= high_magnitude + 1e-9:
                        raise ValueError(f"{family}/nominal displacement escaped its historical signed range")
            else:
                if not all(1.05 - 1e-9 <= ratio <= 1.15 + 1e-9 for ratio in ratios):
                    raise ValueError(f"{family}/shifted displacement escaped the 105%-115% band")
            family_coverage[shift] = {
                "count": len(selected),
                "target_displacement_range_m": {"min": min(deltas), "max": max(deltas)},
                "absolute_displacement_range_m": {
                    "min": min(abs(value) for value in deltas),
                    "max": max(abs(value) for value in deltas),
                },
                "ratio_to_historical_max_range": {"min": min(ratios), "max": max(ratios)},
                "direction_counts": dict(sorted(directions.items())),
                "other_feature_coverage": fields,
                "all_other_features_within_historical_ranges": all_within,
            }
        coverage[family] = {
            "historical_max_abs_target_displacement_m": maximum,
            "maximum_sources": historical["maximum_sources"],
            "nominal_and_shifted": family_coverage,
        }
    return cases, coverage


def _validate_origin_uniqueness(cases: list[dict[str, Any]], history: list[dict[str, Any]]) -> dict[str, Any]:
    historical_origins: dict[str, set[tuple[int, ...]]] = {family: set() for family in FAMILIES}
    for row in history:
        family = row["family"]
        scenario = row.get("scenario")
        if scenario is None:
            raise ValueError("historical origin validation lacks scenario bytes")
        historical_origins[family].add(_origin_signature(scenario, family))
        historical_origins[family].add(_origin_signature(scenario, family, mirror=True))

    fresh: dict[str, set[tuple[int, ...]]] = {family: set() for family in FAMILIES}
    direct_history_matches = 0
    reflected_history_matches = 0
    within_roster_twins = 0
    for row in cases:
        family = row["family"]
        scenario = row["scenario_object"]
        direct = _origin_signature(scenario, family)
        mirror = _origin_signature(scenario, family, mirror=True)
        if direct in historical_origins[family]:
            direct_history_matches += 1
        if mirror in historical_origins[family]:
            reflected_history_matches += 1
        if direct in fresh[family] or mirror in fresh[family]:
            raise ValueError(f"fresh origins repeat or reflect one another: {row['id']}")
        fresh[family].add(direct)
        if direct in historical_origins[family] or mirror in historical_origins[family]:
            raise ValueError(f"new origin repeats or reflects a historical {family} origin: {row['id']}")
    if direct_history_matches or reflected_history_matches or within_roster_twins:
        raise ValueError("fresh origin exact/reflection uniqueness check failed")
    return {
        "historical_direct_or_reflected_origin_count_by_family": {
            family: len(values) for family, values in historical_origins.items()
        },
        "fresh_origin_count_by_family": {family: len(values) for family, values in fresh.items()},
        "direct_historical_matches": direct_history_matches,
        "reflected_historical_matches": reflected_history_matches,
        "fresh_direct_or_reflected_twins": within_roster_twins,
    }


def _prepare(evidence: Path) -> dict[str, Any]:
    repo_root, course_root = _evidence_layout(evidence)
    inventory = _inventory(repo_root, course_root)
    cases, coverage = _build_cases(inventory)
    uniqueness = _validate_origin_uniqueness(cases, inventory["rows"])
    if len(cases) != 80:
        raise ValueError(f"expected 80 fresh parents, got {len(cases)}")
    per_family_shift = Counter((row["family"], row["shift"]) for row in cases)
    if set(per_family_shift.values()) != {CASES_PER_FAMILY_SHIFT} or len(per_family_shift) != 10:
        raise ValueError("fresh roster does not contain eight parents per family and shift")

    template = inventory["template"]
    source_code = Path(__file__).resolve(strict=True)
    mixed_source = Path(mixed.__file__).resolve(strict=True)
    manifest_cases = []
    files: dict[str, bytes] = {}
    for row in cases:
        relative = str(row["scenario"])
        raw = json_bytes(row["scenario_object"])
        if sha256_bytes(raw) != row["sha256"]:
            raise ValueError(f"scenario hash construction mismatch: {row['id']}")
        files[relative] = raw
        manifest_cases.append(
            {
                "id": row["id"],
                "parent_id": row["parent_id"],
                "family": row["family"],
                "shift": row["shift"],
                "scenario": relative,
                "sha256": row["sha256"],
                "origin": row["origin"],
            }
        )

    manifest = {
        "schema": SCHEMA,
        "generator": {
            "path": GENERATOR_RELATIVE,
            "sha256": sha256_bytes(source_code.read_bytes()),
        },
        "source_generator": {
            "path": mixed.GENERATOR_RELATIVE,
            "sha256": sha256_bytes(mixed_source.read_bytes()),
            "schema": mixed.SCHEMA,
            "sampler": mixed.SAMPLER,
        },
        "seed": SEED,
        "physics_hz": PHYSICS_HZ,
        "controller_hz": CONTROLLER_HZ,
        "design": {
            "fresh_independent_parents": len(cases),
            "families": list(FAMILIES),
            "cases_per_family_shift": CASES_PER_FAMILY_SHIFT,
            "shifts": list(SHIFTS),
            "shifted_target_displacement_ratio_to_historical_max": [1.05, 1.15],
            "pad_target_displacement_metric": "signed target pad center minus source pad center",
            "airborne_target_displacement_metric": "target pad center minus initial horizontal position",
            "other_feature_sampling": "independent deterministic draws within inventoried per-family min/max",
            "direction_sampling": "four negative and four positive target displacements per family and shift; airborne horizontal velocity signs balanced likewise",
            "origin_twin_rule": "exact 1 mm / 1 microradian target-relative origin and its horizontal reflection are excluded against history and this roster",
            "outcome_blind": True,
            "create_only": True,
        },
        "template": {
            "id": template["id"],
            "path": template["path"],
            "sha256": template["sha256"],
            "base_input_sha256": template["base_input_sha256"],
        },
        "historical_inventory": {
            "evidence_root": str(repo_root),
            "source_references": inventory["source_references"],
            "unique_scenario_count": inventory["unique_scenario_count"],
            "deduplicated_reference_count": inventory["deduplicated_reference_count"],
            "family_counts": inventory["family_counts"],
            "sources": inventory["sources"],
            "families": inventory["families"],
        },
        "origin_uniqueness": uniqueness,
        "exposed_coverage": coverage,
        "cases": manifest_cases,
    }
    return {"manifest": manifest, "scenario_files": files, "inventory": inventory, "cases": cases}


def _verify_written(output: Path, prepared: Mapping[str, Any]) -> dict[str, Any]:
    manifest_path = output / "manifest.json"
    raw_manifest, manifest = read_json(manifest_path)
    if manifest.get("schema") != SCHEMA or len(manifest.get("cases", [])) != 80:
        raise ValueError("written manifest failed schema/count readback")
    seen_hashes: set[str] = set()
    for row in manifest["cases"]:
        scenario_path = _safe_join(output, row.get("scenario"), "generated scenario path")
        raw, scenario = read_json(scenario_path)
        digest = sha256_bytes(raw)
        if digest != row.get("sha256") or scenario.get("id") != row.get("id"):
            raise ValueError(f"written scenario does not match manifest: {row.get('id')}")
        if digest in seen_hashes:
            raise ValueError(f"generated scenario bytes repeat: {row['id']}")
        seen_hashes.add(digest)
        if scenario.get("sim", {}).get("physics_hz") != PHYSICS_HZ:
            raise ValueError(f"written scenario cadence changed: {row['id']}")
    if manifest != prepared["manifest"]:
        raise ValueError("written manifest differs from the prepared inventory")
    return {
        "manifest_sha256": sha256_bytes(raw_manifest),
        "scenario_count": len(seen_hashes),
        "case_counts": {
            f"{family}/{shift}": sum(
                1 for row in manifest["cases"] if row["family"] == family and row["shift"] == shift
            )
            for family in FAMILIES
            for shift in SHIFTS
        },
    }


def generate(evidence: Path, output: Path) -> dict[str, Any]:
    prepared = _prepare(evidence)
    output = output.expanduser().absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"create-only output path already exists: {output}")
    output.mkdir(parents=True, exist_ok=False)
    (output / "scenarios").mkdir()
    for relative, data in sorted(prepared["scenario_files"].items()):
        write_new(output / relative, data)
    write_new(output / "manifest.json", json_bytes(prepared["manifest"]))
    readback = _verify_written(output, prepared)
    return {
        "output": str(output),
        "manifest": str(output / "manifest.json"),
        "manifest_sha256": readback["manifest_sha256"],
        "scenario_count": readback["scenario_count"],
        "case_counts": readback["case_counts"],
        "historical_unique_scenarios": prepared["manifest"]["historical_inventory"]["unique_scenario_count"],
        "historical_source_references": prepared["manifest"]["historical_inventory"]["source_references"],
        "historical_max_abs_target_displacement_m": {
            family: prepared["manifest"]["historical_inventory"]["families"][family]["historical_max_abs_target_displacement_m"]
            for family in FAMILIES
        },
        "shifted_target_displacement_m": {
            family: prepared["manifest"]["exposed_coverage"][family]["nominal_and_shifted"]["shifted"]["absolute_displacement_range_m"]
            for family in FAMILIES
        },
        "origin_uniqueness": prepared["manifest"]["origin_uniqueness"],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True, help="repository root containing outputs/course-planner")
    parser.add_argument("--output", type=Path, required=True, help="new create-only roster directory")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = generate(args.evidence, args.output)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"live handoff roster: error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
