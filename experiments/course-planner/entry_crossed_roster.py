"""Create and seal the outcome-blind crossed Lunar Lander entry roster.

Sixteen independently generated backgrounds each receive a matched 2x2
distance-by-motion crossing. This script reads scenario inventories and
generates cases only; it does not run the game or inspect flight outcomes.
All output files are create-only.
"""

from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys
from typing import Any, Iterable, Mapping

import live_handoff_roster as roster
import mixed_motion_draws as mixed


SCHEMA = "entry-crossed-roster-v1"
OUTPUT_RELATIVE = Path("outputs/course-planner/entry-crossed.pNGtOqcV/roster")
PREVIOUS_ENTRY_ROOT = Path("outputs/course-planner/entry-approach.N9LGeBfK/roster")
PREVIOUS_ENTRY_GENERATOR = Path("outputs/course-planner/entry-approach.N9LGeBfK/generate_roster.py")
FAMILIES = ("apex", "descending")
HALVES = ("A", "B")
SIDES = ("east", "west")
SPEED_BANDS = ("low", "high")
DISTANCES = ("near", "far")
MOTIONS = ("toward", "away")
DISTANCE_SUPPORT_MM = {
    "apex": {"near": (110_000, 125_000), "far": (145_000, 158_000)},
    "descending": {"near": (15_000, 30_000), "far": (50_000, 65_000)},
}
SPEED_SUPPORT_MMPS = {"low": (4_000, 6_000), "high": (8_000, 10_000)}
BACKGROUND_SEEDS = tuple(range(20261205, 20261221))
PHYSICS_HZ = 120
CONTROLLER_HZ = 60
TARGET_PAD_ID = "pad_main"
SOURCE_PAD_ID = "pad_source"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n").encode()


def read_json(path: Path) -> tuple[bytes, dict[str, Any]]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular non-symlink JSON file: {path}")
    raw = path.read_bytes()
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return raw, value


def write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def safe_join(root: Path, relative: object, label: str) -> Path:
    rel = Path(str(relative))
    if rel.is_absolute() or not rel.parts or ".." in rel.parts:
        raise ValueError(f"{label} must be a safe relative path: {relative!r}")
    path = root / rel
    if path.is_symlink():
        raise ValueError(f"{label} must not be a symlink: {path}")
    resolved = path.resolve(strict=True)
    resolved.relative_to(root.resolve(strict=True))
    return resolved


def load_previous_generator(evidence: Path):
    path = evidence / PREVIOUS_ENTRY_GENERATOR
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"retained entry-approach generator is missing or unsafe: {path}")
    spec = importlib.util.spec_from_file_location("retained_entry_approach_generator", path)
    if spec is None or spec.loader is None:
        raise ValueError("cannot load the retained entry-approach generator")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module, path


def load_previous_rosters(
    evidence: Path,
    current_roster: Any,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], dict[str, Any]]:
    prior_generator, prior_generator_path = load_previous_generator(evidence)
    prior_generator_hash = sha256_bytes(prior_generator_path.read_bytes())

    live_80, live_80_source = prior_generator.load_old_80(evidence, current_roster)
    centering_24, centering_24_source = prior_generator.load_old_24(evidence, current_roster)

    prior_root = evidence / PREVIOUS_ENTRY_ROOT
    seal_path = prior_root / "input-seal.json"
    seal_raw, seal = read_json(seal_path)
    if seal.get("schema") != "entry-approach-input-seal-v1" or seal.get("case_count") != 84:
        raise ValueError("previous entry-approach input seal has an unexpected schema or count")
    manifest_ref = seal.get("manifest", {})
    manifest_path = safe_join(prior_root, manifest_ref.get("path"), "previous entry-approach manifest")
    manifest_raw, manifest = read_json(manifest_path)
    if sha256_bytes(manifest_raw) != manifest_ref.get("sha256"):
        raise ValueError("previous entry-approach manifest does not match its input seal")
    generator_ref = manifest.get("generator", {})
    if generator_ref.get("sha256") != prior_generator_hash:
        raise ValueError("previous entry-approach generator hash does not match its manifest")

    checked_receipts: dict[str, dict[str, str]] = {}
    for receipt_name in ("origin_exclusion_receipt", "readback"):
        receipt_ref = seal.get(receipt_name, {})
        receipt_path = safe_join(prior_root, receipt_ref.get("path"), f"previous {receipt_name}")
        receipt_raw, _receipt = read_json(receipt_path)
        if sha256_bytes(receipt_raw) != receipt_ref.get("sha256"):
            raise ValueError(f"previous entry-approach {receipt_name} hash mismatch")
        checked_receipts[receipt_name] = {
            "path": receipt_path.relative_to(evidence).as_posix(),
            "sha256": sha256_bytes(receipt_raw),
        }

    manifest_rows = manifest.get("cases")
    seal_rows = seal.get("case_hashes")
    if not isinstance(manifest_rows, list) or len(manifest_rows) != 84:
        raise ValueError("previous entry-approach manifest must contain 84 cases")
    if not isinstance(seal_rows, list) or len(seal_rows) != 84:
        raise ValueError("previous entry-approach seal must hash 84 cases")
    manifest_by_id = {str(row.get("id")): row for row in manifest_rows}
    if len(manifest_by_id) != 84:
        raise ValueError("previous entry-approach manifest has duplicate case IDs")
    for seal_row in seal_rows:
        row = manifest_by_id.get(str(seal_row.get("id")))
        if row is None:
            raise ValueError("previous entry-approach seal references an unknown case")
        for key in ("id", "scenario", "sha256"):
            if row.get(key) != seal_row.get(key):
                raise ValueError(f"previous entry-approach seal / manifest mismatch for {key}")

    entry_84 = prior_generator._load_case_rows(
        rows=manifest_rows,
        scenarios_root=manifest_path.parent,
        roster=current_roster,
        source_name="previous-entry-approach-84",
    )
    counts = Counter((case["family"], case["shift"]) for case in entry_84)
    expected = {
        (family, shift): count
        for family in ("apex", "descending")
        for shift, count in (("nominal", 18), ("shifted", 18))
    }
    expected.update({(family, shift): 6 for family in ("contact",) for shift in ("nominal", "shifted")})
    if counts != expected:
        raise ValueError(f"previous entry-approach family/shift counts differ: {counts}")

    for label, cases in (("live-handoff-80", live_80), ("settled-centering-24", centering_24)):
        if not cases:
            raise ValueError(f"previous {label} roster is empty")
    sources = {
        "previous_live_handoff_80": live_80,
        "previous_settled_centering_24": centering_24,
        "previous_entry_approach_84": entry_84,
    }
    provenance = {
        "generator": {
            "path": prior_generator_path.relative_to(evidence).as_posix(),
            "sha256": prior_generator_hash,
        },
        "live_handoff_80": live_80_source,
        "settled_centering_24": centering_24_source,
        "entry_approach_84": {
            "input_seal": seal_path.relative_to(evidence).as_posix(),
            "input_seal_sha256": sha256_bytes(seal_raw),
            "manifest": manifest_path.relative_to(evidence).as_posix(),
            "manifest_sha256": sha256_bytes(manifest_raw),
            "case_count": len(entry_84),
            "family_shift_counts": {
                f"{family}/{shift}": counts[(family, shift)]
                for family, shift in sorted(counts)
            },
            "origin_exclusion_receipt_sha256": seal["origin_exclusion_receipt"]["sha256"],
            "readback_sha256": seal["readback"]["sha256"],
            "origin_exclusion_receipt": checked_receipts["origin_exclusion_receipt"],
            "readback": checked_receipts["readback"],
        },
    }
    source_input_hashes = [
        {
            "path": provenance["generator"]["path"],
            "sha256": provenance["generator"]["sha256"],
        },
        {
            "path": provenance["entry_approach_84"]["input_seal"],
            "sha256": provenance["entry_approach_84"]["input_seal_sha256"],
        },
        {
            "path": provenance["entry_approach_84"]["manifest"],
            "sha256": provenance["entry_approach_84"]["manifest_sha256"],
        },
        {
            "path": live_80_source["input_seal"],
            "sha256": live_80_source["input_seal_sha256"],
        },
        {
            "path": live_80_source["manifest"],
            "sha256": live_80_source["manifest_sha256"],
        },
        {
            "path": centering_24_source["manifest"],
            "sha256": centering_24_source["manifest_sha256"],
        },
        {
            **provenance["entry_approach_84"]["origin_exclusion_receipt"],
        },
        {
            **provenance["entry_approach_84"]["readback"],
        },
    ]
    return sources, source_input_hashes, provenance


def _block_source_shift(half: str, side: str, band: str) -> str:
    # Each family and half has two nominal and two shifted generator parents;
    # the assignment is orthogonal to the crossed distance and motion factors.
    nominal_cells = {("east", "low"), ("west", "high")}
    nominal = (side, band) in nominal_cells
    if half == "B":
        nominal = not nominal
    return "nominal" if nominal else "shifted"


def _block_specs() -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for index, (family, half, side, band) in enumerate(
        (family, half, side, band)
        for family in FAMILIES
        for half in HALVES
        for side in SIDES
        for band in SPEED_BANDS
    ):
        block = f"entry-crossed-{family}-{half}-{side}-{band}"
        specs.append(
            {
                "family": family,
                "half": half,
                "side": side,
                "speed_band": band,
                "block": block,
                "seed": BACKGROUND_SEEDS[index],
                "generator_shift": _block_source_shift(half, side, band),
            }
        )
    return specs


def _source_candidates(prepared: Mapping[str, Any], seed: int, roster_module: Any) -> list[dict[str, Any]]:
    if seed == roster_module.SEED:
        return list(prepared["cases"])
    inventory = prepared["inventory"]
    original_seed = roster_module.SEED
    try:
        roster_module.SEED = seed
        candidates, _coverage = roster_module._build_cases(inventory)
        roster_module._validate_origin_uniqueness(candidates, inventory["rows"])
        return candidates
    finally:
        roster_module.SEED = original_seed


def _normalize_matched_scenario(scenario: Mapping[str, Any]) -> dict[str, Any]:
    normalized = deepcopy(dict(scenario))
    normalized.pop("id", None)
    normalized.pop("name", None)
    state = normalized["initial_state"]
    state["position_m"].pop("x", None)
    state["velocity_mps"].pop("x", None)
    return normalized


def _origin_hash(signature: Iterable[int]) -> str:
    return sha256_bytes(json_bytes(list(signature)))


def _origin_comparison(
    selected: list[Mapping[str, Any]],
    source_rows: list[Mapping[str, Any]],
) -> dict[str, int]:
    direct = {tuple(row["signature"]) for row in source_rows}
    reflected = {tuple(row["mirror"]) for row in source_rows}
    direct_against_direct = sum(tuple(row["signature"]) in direct for row in selected)
    direct_against_reflected = sum(tuple(row["signature"]) in reflected for row in selected)
    reflected_against_direct = sum(tuple(row["mirror"]) in direct for row in selected)
    reflected_against_reflected = sum(tuple(row["mirror"]) in reflected for row in selected)
    return {
        "source_case_count": len(source_rows),
        "direct_against_source_direct": direct_against_direct,
        "direct_against_source_reflected": direct_against_reflected,
        "reflected_against_source_direct": reflected_against_direct,
        "reflected_against_source_reflected": reflected_against_reflected,
        "either_match_cases": sum(
            tuple(row["signature"]) in direct
            or tuple(row["signature"]) in reflected
            or tuple(row["mirror"]) in direct
            or tuple(row["mirror"]) in reflected
            for row in selected
        ),
    }


def _historical_origin_rows(inventory: Mapping[str, Any], roster_module: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in inventory["rows"]:
        scenario = row["scenario"]
        family = str(row["family"])
        rows.append(
            {
                "cohort": row["cohort"],
                "id": row["id"],
                "family": family,
                "path": row["path"],
                "sha256": row["sha256"],
                "signature": roster_module._origin_signature(scenario, family),
                "mirror": roster_module._origin_signature(scenario, family, mirror=True),
            }
        )
    return rows


def _flat_world_and_kinematics(
    scenario: Mapping[str, Any],
    family: str,
    origin: Mapping[str, float],
    historical: Mapping[str, Any],
) -> None:
    roster._validate_historical_scenario(scenario, family, "crossed entry case")
    metadata = scenario.get("metadata", {})
    if metadata.get("base_scenario_id") != mixed.BASE_SCENARIO_ID:
        raise ValueError(f"scenario {scenario.get('id')} does not use the supported base game scenario")
    world = scenario.get("world", {})
    terrain = world.get("terrain", {})
    points = terrain.get("points_m", [])
    if terrain.get("kind") != "heightfield" or not points:
        raise ValueError(f"scenario {scenario.get('id')} does not use the supported flat heightfield")
    if any(not math.isclose(float(point["y"]), 0.0, abs_tol=1e-9) for point in points):
        raise ValueError(f"scenario {scenario.get('id')} has non-flat terrain")
    pads = {str(pad.get("id")): pad for pad in world.get("landing_pads", [])}
    if set(pads) != {SOURCE_PAD_ID, TARGET_PAD_ID}:
        raise ValueError(f"scenario {scenario.get('id')} does not preserve the two explicit pads")
    if any(not math.isclose(float(pad["surface_y_m"]), 0.0, abs_tol=1e-9) for pad in pads.values()):
        raise ValueError(f"scenario {scenario.get('id')} has an unsupported pad surface")
    initial = scenario.get("initial_state", {})
    position = initial.get("position_m", {})
    velocity = initial.get("velocity_mps", {})
    if not (min(float(point["x"]) for point in points) <= float(position["x"]) <= max(float(point["x"]) for point in points)):
        raise ValueError(f"scenario {scenario.get('id')} starts outside its flat supported world")
    if "transfer_route" in scenario.get("mission", {}):
        raise ValueError(f"scenario {scenario.get('id')} unexpectedly contains a transfer route")

    feature_ranges = historical["families"][family]["feature_ranges"]
    checked_features = {
        "clearance_m": origin["clearance_m"],
        "vy_mps": origin["vy_mps"],
        "attitude_rad": origin["attitude_rad"],
        "angular_rate_radps": origin["angular_rate_radps"],
        "cargo_kg": origin["cargo_kg"],
        "fuel_kg": origin["fuel_kg"],
        "pad_separation_m": origin["pad_separation_m"],
        "target_pad_center_x_m": origin["target_pad_center_x_m"],
    }
    for feature, value in checked_features.items():
        bounds = feature_ranges[feature]
        if not float(bounds["min"]) - 1e-9 <= float(value) <= float(bounds["max"]) + 1e-9:
            raise ValueError(f"scenario {scenario.get('id')} has unsupported nuisance {feature}={value}")
    touchdown_offset = float(scenario["vehicle"]["geometry"]["touchdown_base_offset_m"])
    if not math.isclose(float(position["y"]) - touchdown_offset, float(origin["clearance_m"]), abs_tol=1e-9):
        raise ValueError(f"scenario {scenario.get('id')} changed its authored vertical position")
    if not math.isfinite(float(velocity["x"])) or not math.isfinite(float(velocity["y"])):
        raise ValueError(f"scenario {scenario.get('id')} has non-finite velocity")
    vx_range = feature_ranges["vx_mps"]
    if not float(vx_range["min"]) - 1e-9 <= float(velocity["x"]) <= float(vx_range["max"]) + 1e-9:
        raise ValueError(f"scenario {scenario.get('id')} has unsupported horizontal velocity")
    signed_ranges = historical["families"][family]["signed_target_displacement_ranges_m"]
    direction = "positive" if origin["target_delta_x_m"] > 0 else "negative"
    displacement_range = signed_ranges[direction]
    if not float(displacement_range["min"]) - 1e-9 <= float(origin["target_delta_x_m"]) <= float(displacement_range["max"]) + 1e-9:
        raise ValueError(f"scenario {scenario.get('id')} has unsupported signed target displacement")


def _prepare(evidence: Path) -> dict[str, Any]:
    evidence = evidence.resolve(strict=True)
    initial_seed = BACKGROUND_SEEDS[0]
    prior_sources, prior_hashes, prior_provenance = load_previous_rosters(evidence, roster)

    original_seed = roster.SEED
    try:
        roster.SEED = initial_seed
        prepared = roster._prepare(evidence)
        inventory = prepared["inventory"]
        candidates_by_seed: dict[int, list[dict[str, Any]]] = {initial_seed: list(prepared["cases"])}
        for seed in BACKGROUND_SEEDS[1:]:
            candidates_by_seed[seed] = _source_candidates(prepared, seed, roster)
    finally:
        roster.SEED = original_seed

    inventory_rows = inventory["rows"]
    historical_rows = _historical_origin_rows(inventory, roster)
    all_origin_sources = {
        "historical_inventory": historical_rows,
        **prior_sources,
    }
    spec_rows = _block_specs()
    backgrounds: list[dict[str, Any]] = []
    cases: list[dict[str, Any]] = []
    scenario_files: dict[str, bytes] = {}

    for spec in spec_rows:
        family = spec["family"]
        seed = int(spec["seed"])
        block = spec["block"]
        candidates = [
            candidate
            for candidate in candidates_by_seed[seed]
            if candidate["family"] == family and candidate["shift"] == spec["generator_shift"]
        ]
        if len(candidates) != roster.CASES_PER_FAMILY_SHIFT:
            raise ValueError(f"source generator returned an unexpected candidate count for {block}")
        candidate_index = mixed._randbelow(seed, f"entry-crossed/{block}/candidate-index", len(candidates))
        candidate = candidates[candidate_index]
        base_scenario = deepcopy(candidate["scenario_object"])
        base_scenario["metadata"].update(
            {
                "scenario_generation": SCHEMA,
                "entry_crossed_roster_schema": SCHEMA,
                "entry_crossed_background_id": block,
                "entry_crossed_generation_seed": str(seed),
                "entry_crossed_source_candidate_id": candidate["id"],
                "entry_crossed_generator_shift": spec["generator_shift"],
                "origin_group": block,
                "origin_split": spec["half"],
            }
        )
        base_scenario["tags"] = sorted(set(base_scenario.get("tags", [])) | {"entry_crossed"})
        target = next(
            pad for pad in base_scenario["world"]["landing_pads"] if pad.get("id") == TARGET_PAD_ID
        )
        target_x_mm = int(round(float(target["center_x_m"]) * 1_000))
        near_low, near_high = DISTANCE_SUPPORT_MM[family]["near"]
        far_low, far_high = DISTANCE_SUPPORT_MM[family]["far"]
        near_mm = mixed._uniform_int(seed, f"entry-crossed/{block}/distance/near", near_low, near_high)
        far_mm = mixed._uniform_int(seed, f"entry-crossed/{block}/distance/far", far_low, far_high)
        speed_low, speed_high = SPEED_SUPPORT_MMPS[spec["speed_band"]]
        speed_mmps = mixed._uniform_int(seed, f"entry-crossed/{block}/speed", speed_low, speed_high)
        east = spec["side"] == "east"
        target_sign = 1 if east else -1

        source_bytes = json_bytes(candidate["scenario_object"])
        base_norm_sha = sha256_bytes(json_bytes(_normalize_matched_scenario(base_scenario)))
        nuisance_origin = roster._scenario_origin(base_scenario, family)
        block_cases: list[dict[str, Any]] = []
        for distance_name, distance_mm in (("near", near_mm), ("far", far_mm)):
            for motion in MOTIONS:
                target_delta_mm = target_sign * distance_mm
                velocity_sign = target_sign if motion == "toward" else -target_sign
                case_id = f"entry-crossed-{family}-{spec['half']}-{spec['side']}-{spec['speed_band']}-{distance_name}-{motion}"
                scenario = deepcopy(base_scenario)
                scenario["id"] = case_id
                scenario["name"] = f"Crossed entry {family} {spec['half']} {spec['side']} {spec['speed_band']} {distance_name} {motion}"
                scenario["initial_state"]["position_m"]["x"] = round((target_x_mm - target_delta_mm) / 1_000, 3)
                scenario["initial_state"]["velocity_mps"]["x"] = round(velocity_sign * speed_mmps / 1_000, 3)
                origin = roster._scenario_origin(scenario, family)
                _flat_world_and_kinematics(scenario, family, origin, prepared["manifest"]["historical_inventory"])
                if int(round(origin["target_delta_x_m"] * 1_000)) != target_delta_mm:
                    raise ValueError(f"target-side or distance sign mismatch for {case_id}")
                if int(round(abs(origin["vx_mps"]) * 1_000)) != speed_mmps:
                    raise ValueError(f"horizontal speed mismatch for {case_id}")
                if (origin["vx_mps"] * origin["target_delta_x_m"] > 0) != (motion == "toward"):
                    raise ValueError(f"toward/away direction mismatch for {case_id}")

                normalized = _normalize_matched_scenario(scenario)
                normalized_hash = sha256_bytes(json_bytes(normalized))
                if normalized_hash != base_norm_sha:
                    raise ValueError(f"matched case changed a field beyond ID/name/x/vx for {case_id}")
                raw = json_bytes(scenario)
                digest = sha256_bytes(raw)
                relative = f"scenarios/{case_id}.json"
                signature = roster._origin_signature(scenario, family)
                mirror = roster._origin_signature(scenario, family, mirror=True)
                row = {
                    "id": case_id,
                    "family": family,
                    "block": block,
                    "half": spec["half"],
                    "distance": distance_name,
                    "motion": motion,
                    "side": spec["side"],
                    "speed_band": spec["speed_band"],
                    "scenario": relative,
                    "sha256": digest,
                    "generation_seed": seed,
                    "generator_shift": spec["generator_shift"],
                    "source_candidate_id": candidate["id"],
                    "source_candidate_sha256": candidate["sha256"],
                    "origin": origin,
                    "origin_signature_mm_urad": list(signature),
                    "origin_signature_sha256": _origin_hash(signature),
                    "reflected_origin_signature_mm_urad": list(mirror),
                    "reflected_origin_signature_sha256": _origin_hash(mirror),
                    "distance_m": distance_mm / 1_000,
                    "speed_abs_mps": speed_mmps / 1_000,
                    "matched_background_sha256": base_norm_sha,
                }
                cases.append(row)
                block_cases.append({"row": row, "scenario": scenario, "signature": signature, "mirror": mirror})
                scenario_files[relative] = raw

        if len(block_cases) != 4:
            raise ValueError(f"block {block} does not contain four crossed cases")
        backgrounds.append(
            {
                "block": block,
                "family": family,
                "half": spec["half"],
                "side": spec["side"],
                "speed_band": spec["speed_band"],
                "generation_seed": seed,
                "generator_shift": spec["generator_shift"],
                "candidate_index": candidate_index,
                "source_candidate_id": candidate["id"],
                "source_candidate_sha256": candidate["sha256"],
                "source_candidate_scenario_sha256": sha256_bytes(source_bytes),
                "matched_background_sha256": base_norm_sha,
                "near_distance_m": near_mm / 1_000,
                "far_distance_m": far_mm / 1_000,
                "speed_abs_mps": speed_mmps / 1_000,
                "nuisance": {
                    "clearance_m": nuisance_origin["clearance_m"],
                    "vy_mps": nuisance_origin["vy_mps"],
                    "attitude_rad": nuisance_origin["attitude_rad"],
                    "angular_rate_radps": nuisance_origin["angular_rate_radps"],
                    "cargo_kg": nuisance_origin["cargo_kg"],
                    "fuel_kg": nuisance_origin["fuel_kg"],
                    "pad_separation_m": nuisance_origin["pad_separation_m"],
                    "target_pad_center_x_m": nuisance_origin["target_pad_center_x_m"],
                },
            }
        )

    if len(cases) != 64 or len(backgrounds) != 16:
        raise ValueError("crossed roster must contain sixteen backgrounds and sixty-four cases")

    selected_origins = [
        {"id": case["id"], "signature": tuple(case["origin_signature_mm_urad"]),
         "mirror": tuple(case["reflected_origin_signature_mm_urad"])}
        for case in cases
    ]
    selected_twins: set[tuple[int, ...]] = set()
    for row in selected_origins:
        signature = row["signature"]
        mirror = row["mirror"]
        if signature in selected_twins or mirror in selected_twins:
            raise ValueError(f"selected crossed roster contains a direct/reflected twin: {row['id']}")
        selected_twins.update((signature, mirror))
    exclusions = {
        name: _origin_comparison(selected_origins, source_rows)
        for name, source_rows in all_origin_sources.items()
    }
    for name, result in exclusions.items():
        if result["either_match_cases"]:
            raise ValueError(f"crossed origins overlap {name}: {result['either_match_cases']} cases")

    historical_manifest = prepared["manifest"]["historical_inventory"]
    inventory_hash_rows = [
        {
            "cohort": row["cohort"],
            "family": row["family"],
            "id": row["id"],
            "path": row["path"],
            "sha256": row["sha256"],
        }
        for row in inventory_rows
    ]
    source_dir = Path(roster.__file__).resolve(strict=True).parent
    generator_path = Path(__file__).resolve(strict=True)
    generator_hash = sha256_bytes(generator_path.read_bytes())
    live_generator_path = Path(roster.__file__).resolve(strict=True)
    draws_path = Path(mixed.__file__).resolve(strict=True)
    manifest = {
        "schema": SCHEMA,
        "generator": {
            "path": generator_path.relative_to(source_dir.parent.parent).as_posix(),
            "sha256": generator_hash,
        },
        "source_generators": [
            {
                "path": live_generator_path.relative_to(source_dir.parent.parent).as_posix(),
                "sha256": sha256_bytes(live_generator_path.read_bytes()),
                "schema": roster.SCHEMA,
                "seed_sampler": mixed.SAMPLER,
            },
            {
                "path": draws_path.relative_to(source_dir.parent.parent).as_posix(),
                "sha256": sha256_bytes(draws_path.read_bytes()),
                "schema": mixed.SCHEMA,
                "seed_sampler": mixed.SAMPLER,
            },
        ],
        "declared_seeds": list(BACKGROUND_SEEDS),
        "physics_hz": PHYSICS_HZ,
        "controller_hz": CONTROLLER_HZ,
        "design": {
            "outcome_blind": True,
            "create_only": True,
            "scenario_count": 64,
            "background_count": 16,
            "families": list(FAMILIES),
            "halves": list(HALVES),
            "distance_factor": {
                "near": {family: [bound / 1_000 for bound in DISTANCE_SUPPORT_MM[family]["near"]] for family in FAMILIES},
                "far": {family: [bound / 1_000 for bound in DISTANCE_SUPPORT_MM[family]["far"]] for family in FAMILIES},
            },
            "motion_factor": ["toward", "away"],
            "target_side_factor": {"east": "positive signed target_dx_m", "west": "negative signed target_dx_m"},
            "speed_band_factor": {band: [value / 1_000 for value in bounds] for band, bounds in SPEED_SUPPORT_MMPS.items()},
            "crossing": "within each independently generated background, cross the same near and far distance draws with the same absolute speed and both toward/away signs",
            "nuisance_control": "one independently seeded live_handoff_roster background per block; hold every other scenario field fixed within its four-case block",
            "generator_shift_balance": "two nominal and two shifted source parents per half and family",
            "normalization_check": "all four scenarios match after removing only id, name, initial_state.position_m.x, and initial_state.velocity_mps.x",
            "attitude": "preserved exactly from the outcome-blind live_handoff_roster source scenario",
            "origin_twin_rule": "selected origins and horizontal reflections are unique against one another and all named source corpora using the registered 1 mm / 1 microradian signature",
        },
        "historical_inventory": {
            "evidence_root": str(evidence),
            "source_references": historical_manifest["source_references"],
            "unique_scenario_count": historical_manifest["unique_scenario_count"],
            "deduplicated_reference_count": historical_manifest["deduplicated_reference_count"],
            "family_counts": historical_manifest["family_counts"],
            "sources": historical_manifest["sources"],
            "families": historical_manifest["families"],
            "scenario_input_hashes": inventory_hash_rows,
            "scenario_input_hashes_sha256": sha256_bytes(json_bytes(inventory_hash_rows)),
        },
        "previous_origin_sources": prior_provenance,
        "input_hashes": [
            {
                "path": live_generator_path.relative_to(source_dir.parent.parent).as_posix(),
                "sha256": sha256_bytes(live_generator_path.read_bytes()),
            },
            {
                "path": draws_path.relative_to(source_dir.parent.parent).as_posix(),
                "sha256": sha256_bytes(draws_path.read_bytes()),
            },
            *prior_hashes,
            *[
                {"path": source["manifest"], "sha256": source["manifest_sha256"]}
                for source in historical_manifest["sources"]
                if source.get("manifest") and source.get("manifest_sha256")
            ],
        ],
        "origin_exclusion": {
            "path": "origin-exclusion.json",
            "sha256": "pending",
        },
        "backgrounds": backgrounds,
        "coverage": {
            "family_half_side_speed_counts": {
                f"{family}/{half}/{side}/{band}": sum(
                    1 for background in backgrounds
                    if (background["family"], background["half"], background["side"], background["speed_band"])
                    == (family, half, side, band)
                )
                for family in FAMILIES for half in HALVES for side in SIDES for band in SPEED_BANDS
            },
            "generator_shift_counts_by_family_half": {
                f"{family}/{half}": {
                    shift: sum(
                        1 for background in backgrounds
                        if background["family"] == family
                        and background["half"] == half
                        and background["generator_shift"] == shift
                    )
                    for shift in ("nominal", "shifted")
                }
                for family in FAMILIES for half in HALVES
            },
            "cases_per_background": 4,
            "distance_motion_cells_per_background": 4,
        },
        "origin_exclusions": exclusions,
        "cases": cases,
    }
    receipt = {
        "schema": "entry-crossed-origin-exclusion-v1",
        "method": {
            "signature": "target-relative displacement, clearance, horizontal/vertical velocity, pad separation, cargo, and fuel quantized to 1 mm / 1 g; attitude and angular rate quantized to 1 microradian",
            "reflection": "negate target-relative horizontal displacement, vx, attitude, angular rate, and signed pad separation; preserve all other origin values",
            "comparison": "compare each selected case and its horizontal reflection against historical inventory, previous 80 live-handoff, previous 24 settled-centering, and previous 84 entry-approach starts",
        },
        "sources": {
            name: {
                "case_count": len(rows),
                "origin_comparison": exclusions[name],
            }
            for name, rows in all_origin_sources.items()
        },
        "selected_count": len(cases),
        "selected_direct_or_reflected_twins": 0,
        "selected_cases": [
            {
                "id": case["id"],
                "family": case["family"],
                "block": case["block"],
                "origin_signature_mm_urad": case["origin_signature_mm_urad"],
                "reflected_origin_signature_mm_urad": case["reflected_origin_signature_mm_urad"],
            }
            for case in cases
        ],
    }
    receipt_bytes = json_bytes(receipt)
    manifest["origin_exclusion"]["sha256"] = sha256_bytes(receipt_bytes)
    manifest_bytes = json_bytes(manifest)
    return {
        "manifest": manifest,
        "manifest_bytes": manifest_bytes,
        "receipt": receipt,
        "receipt_bytes": receipt_bytes,
        "scenario_files": scenario_files,
        "case_rows": cases,
        "generator_sha256": generator_hash,
    }


def _verify_written(output: Path, prepared: Mapping[str, Any]) -> dict[str, Any]:
    manifest_raw, manifest = read_json(output / "manifest.json")
    receipt_raw, receipt = read_json(output / "origin-exclusion.json")
    if manifest != prepared["manifest"] or receipt != prepared["receipt"]:
        raise ValueError("written manifest or exclusion receipt differs from the prepared roster")
    if sha256_bytes(receipt_raw) != manifest["origin_exclusion"]["sha256"]:
        raise ValueError("written origin exclusion receipt hash mismatch")
    if manifest.get("schema") != SCHEMA or manifest.get("physics_hz") != PHYSICS_HZ or manifest.get("controller_hz") != CONTROLLER_HZ:
        raise ValueError("written manifest schema or cadence contract changed")
    rows = manifest.get("cases")
    if not isinstance(rows, list) or len(rows) != 64:
        raise ValueError("written manifest does not contain 64 cases")
    read_origins: list[dict[str, Any]] = []
    checked = 0
    for row in rows:
        required = {"id", "family", "block", "half", "distance", "motion", "side", "speed_band", "scenario", "sha256"}
        if required - set(row):
            raise ValueError(f"required manifest case fields missing for {row.get('id')}")
        if row["family"] not in FAMILIES or row["half"] not in HALVES or row["distance"] not in DISTANCES or row["motion"] not in MOTIONS or row["side"] not in SIDES or row["speed_band"] not in SPEED_BANDS:
            raise ValueError(f"invalid case axis value for {row['id']}")
        path = safe_join(output, row["scenario"], "written scenario")
        raw, scenario = read_json(path)
        if sha256_bytes(raw) != row["sha256"] or scenario.get("id") != row["id"]:
            raise ValueError(f"written scenario hash or ID mismatch: {row['id']}")
        family = row["family"]
        origin = roster._scenario_origin(scenario, family)
        if origin != row["origin"]:
            raise ValueError(f"written origin summary mismatch: {row['id']}")
        signature = roster._origin_signature(scenario, family)
        mirror = roster._origin_signature(scenario, family, mirror=True)
        if list(signature) != row["origin_signature_mm_urad"] or list(mirror) != row["reflected_origin_signature_mm_urad"]:
            raise ValueError(f"written origin signature mismatch: {row['id']}")
        if _origin_hash(signature) != row["origin_signature_sha256"] or _origin_hash(mirror) != row["reflected_origin_signature_sha256"]:
            raise ValueError(f"written origin signature hash mismatch: {row['id']}")
        _flat_world_and_kinematics(scenario, family, origin, manifest["historical_inventory"])
        read_origins.append({"id": row["id"], "signature": signature, "mirror": mirror})
        checked += 1

    coverage = Counter(
        (background["family"], background["half"], background["side"], background["speed_band"])
        for background in manifest.get("backgrounds", [])
    )
    expected_backgrounds = {
        (family, half, side, band): 1
        for family in FAMILIES for half in HALVES for side in SIDES for band in SPEED_BANDS
    }
    if coverage != expected_backgrounds:
        raise ValueError("written roster background coverage is not the registered 2x2 block design")
    blocks: dict[str, list[dict[str, Any]]] = {}
    scenarios_by_block: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        blocks.setdefault(row["block"], []).append(row)
        _, scenario = read_json(safe_join(output, row["scenario"], "written scenario"))
        scenarios_by_block.setdefault(row["block"], []).append(scenario)
    if len(blocks) != 16 or any(len(block_rows) != 4 for block_rows in blocks.values()):
        raise ValueError("written roster does not have sixteen complete four-case blocks")
    for block, block_rows in blocks.items():
        cells = {(row["distance"], row["motion"]) for row in block_rows}
        if cells != {(distance, motion) for distance in DISTANCES for motion in MOTIONS}:
            raise ValueError(f"written block {block} lacks a distance-by-motion cell")
        normalized = {
            json_bytes(_normalize_matched_scenario(scenario))
            for scenario in scenarios_by_block[block]
        }
        if len(normalized) != 1:
            raise ValueError(f"written block {block} changed fields beyond ID/name/x/vx")
        if len({row["speed_abs_mps"] for row in block_rows}) != 1:
            raise ValueError(f"written block {block} does not hold absolute speed fixed")
        for row in block_rows:
            expected_sign = 1 if row["side"] == "east" else -1
            if row["origin"]["target_delta_x_m"] * expected_sign <= 0:
                raise ValueError(f"written block {block} has a target-side sign error")
            if (row["origin"]["vx_mps"] * row["origin"]["target_delta_x_m"] > 0) != (row["motion"] == "toward"):
                raise ValueError(f"written block {block} has a motion sign error")
            support = DISTANCE_SUPPORT_MM[row["family"]][row["distance"]]
            distance_mm = int(round(abs(row["origin"]["target_delta_x_m"]) * 1_000))
            if not support[0] <= distance_mm <= support[1]:
                raise ValueError(f"written block {block} has an out-of-support distance")
    if checked != 64:
        raise ValueError(f"readback verified {checked}, expected 64 cases")
    if sha256_bytes(manifest_raw) != sha256_bytes(prepared["manifest_bytes"]):
        raise ValueError("written manifest bytes differ from the prepared manifest")
    return {
        "schema": "entry-crossed-readback-v1",
        "status": "verified",
        "case_count": checked,
        "background_count": len(blocks),
        "manifest_sha256": sha256_bytes(manifest_raw),
        "origin_exclusion_sha256": sha256_bytes(receipt_raw),
        "case_hashes": [{"id": row["id"], "scenario": row["scenario"], "sha256": row["sha256"]} for row in rows],
        "family_counts": dict(sorted(Counter(row["family"] for row in rows).items())),
        "block_counts": dict(sorted(Counter(row["block"] for row in rows).items())),
        "matched_scenario_normalizations": "all 16 blocks verified after removing only id, name, initial_state.position_m.x, and initial_state.velocity_mps.x",
        "crossed_cells": 4,
        "all_direct_and_reflected_origin_twins": 0,
    }


def generate(evidence: Path, output: Path, *, dry_run: bool = False) -> dict[str, Any]:
    evidence = evidence.resolve(strict=True)
    output = output.expanduser().absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"create-only output path already exists: {output}")
    prepared = _prepare(evidence)
    summary = {
        "schema": SCHEMA,
        "output": str(output),
        "case_count": len(prepared["case_rows"]),
        "background_count": len(prepared["manifest"]["backgrounds"]),
        "declared_seeds": list(BACKGROUND_SEEDS),
        "historical_unique_scenarios": prepared["manifest"]["historical_inventory"]["unique_scenario_count"],
        "origin_exclusions": prepared["manifest"]["origin_exclusions"],
        "dry_run": dry_run,
    }
    if dry_run:
        return summary

    output.mkdir(parents=True, exist_ok=False)
    (output / "scenarios").mkdir()
    for relative, data in sorted(prepared["scenario_files"].items()):
        write_new(output / relative, data)
    write_new(output / "origin-exclusion.json", prepared["receipt_bytes"])
    write_new(output / "manifest.json", prepared["manifest_bytes"])
    readback = _verify_written(output, prepared)
    readback_bytes = json_bytes(readback)
    write_new(output / "readback.json", readback_bytes)
    manifest_raw, _manifest = read_json(output / "manifest.json")
    receipt_raw, _receipt = read_json(output / "origin-exclusion.json")
    seal = {
        "schema": "entry-crossed-input-seal-v1",
        "manifest": {"path": "manifest.json", "sha256": sha256_bytes(manifest_raw)},
        "origin_exclusion": {"path": "origin-exclusion.json", "sha256": sha256_bytes(receipt_raw)},
        "readback": {"path": "readback.json", "sha256": sha256_bytes(readback_bytes)},
        "case_count": len(prepared["case_rows"]),
        "case_hashes": [
            {"id": row["id"], "scenario": row["scenario"], "sha256": row["sha256"]}
            for row in prepared["case_rows"]
        ],
    }
    write_new(output / "input-seal.json", json_bytes(seal))
    seal_raw, seal_read = read_json(output / "input-seal.json")
    if seal_read != seal or sha256_bytes(readback_bytes) != seal["readback"]["sha256"]:
        raise ValueError("input seal readback mismatch")
    summary.update(
        {
            "manifest_sha256": sha256_bytes(manifest_raw),
            "input_seal_sha256": sha256_bytes(seal_raw),
            "readback": readback,
            "dry_run": False,
        }
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--evidence",
        type=Path,
        default=Path("/home/bryan/code/powered-descent-lab"),
    )
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--dry-run", action="store_true", help="prepare and audit without writing files")
    args = parser.parse_args(argv)
    evidence = args.evidence
    output = args.output if args.output is not None else evidence / OUTPUT_RELATIVE
    try:
        print(json.dumps(generate(evidence, output, dry_run=args.dry_run), indent=2, sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"entry crossed roster: error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
