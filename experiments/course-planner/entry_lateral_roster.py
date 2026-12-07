"""Create and seal an outcome-blind matched Lunar Lander entry roster.

The roster crosses apex starts over near/far distance and toward/away motion,
and descending starts over near/far distance while moving toward the target.
It generates scenario inputs only; it does not run the game or read outcomes.
All output files are create-only, and the input seal follows disk readback.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Iterable, Mapping

import entry_away_roster as away
import entry_crossed_roster as crossed
import live_handoff_roster as roster
import mixed_motion_draws as mixed


SCHEMA = "entry-lateral-roster-v1"
GENERATOR_RELATIVE = "experiments/course-planner/entry_lateral_roster.py"
OUTPUT_RELATIVE = Path("outputs/course-planner/entry-lateral.9V4KO1JL/roster")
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
BACKGROUND_SEEDS = tuple(range(20261237, 20261253))
PHYSICS_HZ = 120
CONTROLLER_HZ = 60
TARGET_PAD_ID = "pad_main"
CASE_FIELDS = {
    "id", "family", "block", "half", "distance", "motion", "side",
    "speed_band", "scenario", "sha256",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n").encode()


def _block_specs() -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for index, (family, half, side, band) in enumerate(
        (family, half, side, band)
        for family in FAMILIES
        for half in HALVES
        for side in SIDES
        for band in SPEED_BANDS
    ):
        block = f"entry-lateral-{family}-{half}-{side}-{band}"
        specs.append({
            "block": block,
            "family": family,
            "half": half,
            "side": side,
            "speed_band": band,
            "seed": BACKGROUND_SEEDS[index],
            "generator_shift": crossed._block_source_shift(half, side, band),
        })
    if len(specs) != len(BACKGROUND_SEEDS):
        raise ValueError("predeclared background seed count differs from the design")
    return specs


def _source_candidates(
    inventory: Mapping[str, Any], family: str, seed: int
) -> list[dict[str, Any]]:
    """Build one family only; avoid live_handoff_roster._build_cases()."""
    original_seed = roster.SEED
    try:
        roster.SEED = seed
        historical = inventory["families"][family]
        template = inventory["template"]["scenario"]
        base_sha256 = inventory["template"]["base_input_sha256"]
        candidates: list[dict[str, Any]] = []
        for shift in ("nominal", "shifted"):
            target_signs = mixed._balanced_signs(
                seed, f"{family}/{shift}/target-directions", roster.CASES_PER_FAMILY_SHIFT
            )
            vx_signs = mixed._balanced_signs(
                seed, f"{family}/{shift}/vx-directions", roster.CASES_PER_FAMILY_SHIFT
            )
            for index, (target_sign, vx_sign) in enumerate(
                zip(target_signs, vx_signs, strict=True)
            ):
                candidate = roster._make_case(
                    template=template,
                    base_sha256=base_sha256,
                    family=family,
                    shift=shift,
                    index=index,
                    family_rows=inventory["rows"],
                    historical_max_m=float(
                        historical["historical_max_abs_target_displacement_m"]
                    ),
                    target_sign=target_sign,
                    vx_sign=vx_sign,
                )
                candidate["sha256"] = sha256_bytes(
                    json_bytes(candidate["scenario_object"])
                )
                candidate["generation_seed"] = seed
                candidate["index"] = index
                candidates.append(candidate)
        expected = 2 * roster.CASES_PER_FAMILY_SHIFT
        if len(candidates) != expected:
            raise ValueError(
                f"{family}-only source sampler returned {len(candidates)} candidates, expected {expected}"
            )
        return candidates
    finally:
        roster.SEED = original_seed


def _origin_rows(cases: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for row in cases:
        case_row = row.get("row", row)
        selected.append({
            "id": str(case_row["id"]),
            "signature": tuple(row["signature"]),
            "mirror": tuple(row["mirror"]),
        })
    return selected


def _origin_comparisons(
    cases: Iterable[Mapping[str, Any]],
    source_rows: Mapping[str, list[dict[str, Any]]],
) -> dict[str, dict[str, int]]:
    selected = _origin_rows(cases)
    return {
        name: crossed._origin_comparison(selected, rows)
        for name, rows in source_rows.items()
    }


def _has_fresh_origin_twin(
    cases: Iterable[Mapping[str, Any]], already_seen: set[tuple[int, ...]]
) -> bool:
    seen = set(already_seen)
    for row in cases:
        signature = tuple(row["signature"])
        mirror = tuple(row["mirror"])
        if signature == mirror or signature in seen or mirror in seen:
            return True
        seen.update((signature, mirror))
    return False


def _make_background(
    spec: Mapping[str, Any],
    candidate: Mapping[str, Any],
    historical_inventory: Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    family = str(spec["family"])
    seed = int(spec["seed"])
    block = str(spec["block"])
    source_scenario = deepcopy(candidate["scenario_object"])
    source_scenario_sha256 = sha256_bytes(json_bytes(source_scenario))
    scenario_base = deepcopy(source_scenario)
    scenario_base["metadata"].update({
        "scenario_generation": SCHEMA,
        "entry_lateral_roster_schema": SCHEMA,
        "entry_lateral_background_id": block,
        "entry_lateral_generation_seed": str(seed),
        "entry_lateral_source_candidate_id": str(candidate["id"]),
        "entry_lateral_generator_shift": str(spec["generator_shift"]),
        "origin_group": block,
        "origin_split": str(spec["half"]),
    })
    scenario_base["tags"] = sorted(
        set(scenario_base.get("tags", [])) | {"entry_lateral"}
    )

    target = next(
        pad for pad in scenario_base["world"]["landing_pads"]
        if pad.get("id") == TARGET_PAD_ID
    )
    target_x_mm = int(round(float(target["center_x_m"]) * 1_000))
    distance_mm = {
        name: mixed._uniform_int(
            seed,
            f"entry-lateral/{block}/distance/{name}",
            *DISTANCE_SUPPORT_MM[family][name],
        )
        for name in DISTANCES
    }
    speed_low, speed_high = SPEED_SUPPORT_MMPS[str(spec["speed_band"])]
    speed_mmps = mixed._uniform_int(
        seed, f"entry-lateral/{block}/speed", speed_low, speed_high
    )
    target_sign = 1 if spec["side"] == "east" else -1
    motions = MOTIONS if family == "apex" else ("toward",)
    cases: list[dict[str, Any]] = []

    for distance in DISTANCES:
        target_delta_mm = target_sign * distance_mm[distance]
        for motion in motions:
            velocity_sign = target_sign if motion == "toward" else -target_sign
            case_id = (
                f"entry-lateral-{family}-{spec['half']}-{spec['side']}-"
                f"{spec['speed_band']}-{distance}-{motion}"
            )
            scenario = deepcopy(scenario_base)
            scenario["id"] = case_id
            scenario["name"] = (
                f"Lateral entry {family} {spec['half']} {spec['side']} "
                f"{spec['speed_band']} {distance} {motion}"
            )
            scenario["initial_state"]["position_m"]["x"] = round(
                (target_x_mm - target_delta_mm) / 1_000, 3
            )
            scenario["initial_state"]["velocity_mps"]["x"] = round(
                velocity_sign * speed_mmps / 1_000, 3
            )

            origin = roster._scenario_origin(scenario, family)
            roster._validate_historical_scenario(scenario, family, "lateral entry case")
            crossed._flat_world_and_kinematics(
                scenario, family, origin, historical_inventory
            )
            if int(round(origin["target_delta_x_m"] * 1_000)) != target_delta_mm:
                raise ValueError(f"target-side or distance sign mismatch for {case_id}")
            if int(round(abs(origin["vx_mps"]) * 1_000)) != speed_mmps:
                raise ValueError(f"absolute speed mismatch for {case_id}")
            if (origin["vx_mps"] * origin["target_delta_x_m"] > 0) != (motion == "toward"):
                raise ValueError(f"motion sign mismatch for {case_id}")

            relative = f"scenarios/{case_id}.json"
            raw = json_bytes(scenario)
            signature = roster._origin_signature(scenario, family)
            mirror = roster._origin_signature(scenario, family, mirror=True)
            row = {
                "id": case_id,
                "family": family,
                "block": block,
                "half": str(spec["half"]),
                "distance": distance,
                "motion": motion,
                "side": str(spec["side"]),
                "speed_band": str(spec["speed_band"]),
                "scenario": relative,
                "sha256": sha256_bytes(raw),
            }
            cases.append({
                "row": row,
                "scenario": scenario,
                "origin": origin,
                "signature": signature,
                "mirror": mirror,
            })

    if len(cases) != (4 if family == "apex" else 2):
        raise ValueError(f"background {block} has the wrong number of generated cases")
    matched_hashes = {
        sha256_bytes(json_bytes(crossed._normalize_matched_scenario(item["scenario"])))
        for item in cases
    }
    physical_hashes = {
        sha256_bytes(json_bytes(away._normalize_physical_scenario(item["scenario"])))
        for item in cases
    }
    if len(matched_hashes) != 1 or len(physical_hashes) != 1:
        raise ValueError(f"background {block} does not preserve one common physical state")
    source_origin = roster._scenario_origin(source_scenario, family)
    background = {
        "block": block,
        "family": family,
        "half": str(spec["half"]),
        "side": str(spec["side"]),
        "speed_band": str(spec["speed_band"]),
        "generation_seed": seed,
        "generator_shift": str(spec["generator_shift"]),
        "source_candidate_id": str(candidate["id"]),
        "source_candidate_sha256": str(candidate["sha256"]),
        "source_candidate_scenario_sha256": source_scenario_sha256,
        "candidate_index": int(candidate["index"]),
        "near_distance_m": distance_mm["near"] / 1_000,
        "far_distance_m": distance_mm["far"] / 1_000,
        "speed_abs_mps": speed_mmps / 1_000,
        "authored_attitude_rad": float(source_scenario["initial_state"]["attitude_rad"]),
        "matched_background_sha256": next(iter(matched_hashes)),
        "physical_background_sha256": next(iter(physical_hashes)),
        "nuisance": {
            "clearance_m": source_origin["clearance_m"],
            "vy_mps": source_origin["vy_mps"],
            "attitude_rad": source_origin["attitude_rad"],
            "angular_rate_radps": source_origin["angular_rate_radps"],
            "cargo_kg": source_origin["cargo_kg"],
            "fuel_kg": source_origin["fuel_kg"],
            "pad_separation_m": source_origin["pad_separation_m"],
            "target_pad_center_x_m": source_origin["target_pad_center_x_m"],
        },
    }
    return background, cases


def _validate_case_payloads(
    manifest: Mapping[str, Any],
    scenario_objects: Mapping[str, Mapping[str, Any]],
    *,
    historical_inventory: Mapping[str, Any],
    source_origin_rows: Mapping[str, list[dict[str, Any]]],
    source_physical_hashes: Mapping[str, set[str]],
) -> dict[str, Any]:
    rows = manifest.get("cases")
    backgrounds = manifest.get("backgrounds")
    if not isinstance(rows, list) or len(rows) != 48:
        raise ValueError("lateral roster must contain exactly 48 case rows")
    if not isinstance(backgrounds, list) or len(backgrounds) != 16:
        raise ValueError("lateral roster must contain exactly 16 backgrounds")
    if any(set(row) != CASE_FIELDS for row in rows):
        raise ValueError("lateral manifest case rows do not match the required 10-field schema")
    if manifest.get("declared_seeds") != list(BACKGROUND_SEEDS):
        raise ValueError("lateral manifest does not contain the predeclared seed list")
    background_seeds = [row.get("generation_seed") for row in backgrounds]
    if len(set(background_seeds)) != 16 or set(background_seeds) != set(BACKGROUND_SEEDS):
        raise ValueError("lateral backgrounds do not use the sixteen unique predeclared seeds")

    cases_by_id = {str(row["id"]): row for row in rows}
    if len(cases_by_id) != 48:
        raise ValueError("lateral manifest contains duplicate case IDs")
    backgrounds_by_block = {str(row["block"]): row for row in backgrounds}
    if len(backgrounds_by_block) != 16:
        raise ValueError("lateral manifest contains duplicate background blocks")

    case_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    normalized_by_block: dict[str, set[str]] = defaultdict(set)
    physical_by_block: dict[str, set[str]] = defaultdict(set)
    selected_origins: list[dict[str, Any]] = []
    seen_origin_signatures: set[tuple[int, ...]] = set()
    seen_paths: set[str] = set()

    for row in rows:
        case_id = str(row["id"])
        block = str(row["block"])
        family = str(row["family"])
        if family not in FAMILIES or row["motion"] not in MOTIONS:
            raise ValueError(f"case {case_id} has an unsupported family or motion")
        if row["half"] not in HALVES or row["distance"] not in DISTANCES or row["side"] not in SIDES or row["speed_band"] not in SPEED_BANDS:
            raise ValueError(f"case {case_id} has an invalid factor value")
        if block not in backgrounds_by_block:
            raise ValueError(f"case {case_id} references an unknown background")
        relative = str(row["scenario"])
        if relative in seen_paths:
            raise ValueError(f"case {case_id} repeats a scenario path")
        seen_paths.add(relative)
        scenario = scenario_objects.get(relative)
        if scenario is None or scenario.get("id") != case_id:
            raise ValueError(f"scenario payload is missing or has an unexpected ID: {case_id}")
        raw = json_bytes(scenario)
        if sha256_bytes(raw) != row["sha256"]:
            raise ValueError(f"scenario bytes do not match the manifest hash: {case_id}")

        origin = roster._validate_historical_scenario(scenario, family, "lateral case")
        crossed._flat_world_and_kinematics(
            scenario, family, origin, historical_inventory
        )
        target = next(
            pad for pad in scenario["world"]["landing_pads"]
            if pad.get("id") == TARGET_PAD_ID
        )
        delta_x = float(target["center_x_m"]) - float(
            scenario["initial_state"]["position_m"]["x"]
        )
        vx = float(scenario["initial_state"]["velocity_mps"]["x"])
        if (row["side"] == "east" and delta_x <= 0) or (row["side"] == "west" and delta_x >= 0):
            raise ValueError(f"case {case_id} violates its east/west target side")
        distance_low, distance_high = DISTANCE_SUPPORT_MM[family][row["distance"]]
        distance_mm = int(round(abs(delta_x) * 1_000))
        if not distance_low <= distance_mm <= distance_high:
            raise ValueError(f"case {case_id} is outside its declared distance band")
        speed_low, speed_high = SPEED_SUPPORT_MMPS[row["speed_band"]]
        speed_mmps = int(round(abs(vx) * 1_000))
        if not speed_low <= speed_mmps <= speed_high:
            raise ValueError(f"case {case_id} is outside its absolute-speed band")
        expected_motion = "toward" if delta_x * vx > 0 else "away"
        if row["motion"] != expected_motion:
            raise ValueError(f"case {case_id} has a motion label/sign mismatch")
        if family == "descending" and row["motion"] != "toward":
            raise ValueError(f"descending case {case_id} is not moving toward the target")
        if scenario.get("sim", {}).get("physics_hz") != PHYSICS_HZ or scenario.get("sim", {}).get("controller_hz") != CONTROLLER_HZ:
            raise ValueError(f"case {case_id} cadence differs from 120/60 Hz")

        signature = roster._origin_signature(scenario, family)
        mirror = roster._origin_signature(scenario, family, mirror=True)
        if signature == mirror or signature in seen_origin_signatures or mirror in seen_origin_signatures:
            raise ValueError(f"lateral roster contains a direct/reflected origin twin: {case_id}")
        seen_origin_signatures.update((signature, mirror))
        selected_origins.append({
            "id": case_id,
            "family": family,
            "block": block,
            "signature": signature,
            "mirror": mirror,
            "origin_signature_mm_urad": list(signature),
            "reflected_origin_signature_mm_urad": list(mirror),
        })

        background = backgrounds_by_block[block]
        for factor in ("family", "half", "side", "speed_band"):
            if row[factor] != background.get(factor):
                raise ValueError(f"case {case_id} disagrees with background {block} on {factor}")
        case_groups[block].append(row)
        normalized_by_block[block].add(
            sha256_bytes(json_bytes(crossed._normalize_matched_scenario(scenario)))
        )
        physical_by_block[block].add(
            sha256_bytes(json_bytes(away._normalize_physical_scenario(scenario)))
        )

    if set(case_groups) != set(backgrounds_by_block):
        raise ValueError("one or more declared backgrounds have no cases")

    expected_cells = {
        ("near", "toward"), ("far", "toward"),
    }
    expected_apex_cells = expected_cells | {("near", "away"), ("far", "away")}
    block_counts: dict[str, int] = {}
    for block, block_rows in case_groups.items():
        background = backgrounds_by_block[block]
        family = str(background["family"])
        cells = {(str(row["distance"]), str(row["motion"])) for row in block_rows}
        expected = expected_apex_cells if family == "apex" else expected_cells
        if len(block_rows) != (4 if family == "apex" else 2) or cells != expected:
            raise ValueError(f"background {block} lacks its registered distance/motion cells")
        if len(normalized_by_block[block]) != 1:
            raise ValueError(f"background {block} changes fields beyond ID/name/x/vx")
        physical_hashes = physical_by_block[block]
        if len(physical_hashes) != 1:
            raise ValueError(f"background {block} has more than one physical normalization")
        physical_hash = next(iter(physical_hashes))
        if physical_hash != background.get("physical_background_sha256"):
            raise ValueError(f"background {block} physical normalization hash mismatch")
        if len(normalized_by_block[block]) != 1 or next(iter(normalized_by_block[block])) != background.get("matched_background_sha256"):
            raise ValueError(f"background {block} matched normalization hash mismatch")

        scenarios = [scenario_objects[row["scenario"]] for row in block_rows]
        velocities = [float(item["initial_state"]["velocity_mps"]["x"]) for item in scenarios]
        speeds = {round(abs(value), 3) for value in velocities}
        if speeds != {float(background["speed_abs_mps"])}:
            raise ValueError(f"background {block} does not hold absolute speed fixed")
        if family == "descending" and len(set(velocities)) != 1:
            raise ValueError(f"descending background {block} does not hold signed vx fixed")
        if family == "apex":
            target_sign = 1 if background["side"] == "east" else -1
            for row, velocity in zip(block_rows, velocities, strict=True):
                expected_sign = target_sign if row["motion"] == "toward" else -target_sign
                if (1 if velocity > 0 else -1) != expected_sign:
                    raise ValueError(f"apex background {block} has a crossed velocity sign mismatch")
        if float(scenarios[0]["initial_state"]["attitude_rad"]) != float(background["authored_attitude_rad"]):
            raise ValueError(f"background {block} changed its authored attitude")

    physical_backgrounds = [
        str(background["physical_background_sha256"]) for background in backgrounds
    ]
    if len(set(physical_backgrounds)) != 16:
        raise ValueError("physical matched normalizations are not unique across backgrounds")
    old_normalization_exclusions = {
        name: {
            "source_case_count": len(source_origin_rows[name]),
            "source_unique_physical_normalization_count": len(source_hashes),
            "matching_new_backgrounds": len(set(physical_backgrounds) & set(source_hashes)),
        }
        for name, source_hashes in source_physical_hashes.items()
    }
    if any(row["matching_new_backgrounds"] for row in old_normalization_exclusions.values()):
        raise ValueError("new physical background normalization overlaps a prior source")

    origin_exclusions = _origin_comparisons(selected_origins, source_origin_rows)
    for name, report in origin_exclusions.items():
        if report["either_match_cases"] != 0:
            raise ValueError(f"new origin signatures overlap {name}")

    background_coverage = Counter(
        (
            str(row["family"]), str(row["half"]),
            str(row["side"]), str(row["speed_band"]),
        )
        for row in backgrounds
    )
    expected_coverage = {
        (family, half, side, band): 1
        for family in FAMILIES
        for half in HALVES
        for side in SIDES
        for band in SPEED_BANDS
    }
    if background_coverage != expected_coverage:
        raise ValueError("backgrounds do not cover each family/half/side/speed cell exactly once")

    seed_by_block = {str(row["block"]): int(row["generation_seed"]) for row in backgrounds}
    shift_by_block = {str(row["block"]): str(row["generator_shift"]) for row in backgrounds}
    for spec in _block_specs():
        block = str(spec["block"])
        if seed_by_block.get(block) != int(spec["seed"]) or shift_by_block.get(block) != spec["generator_shift"]:
            raise ValueError(f"background {block} differs from its predeclared seed/shift")

    family_counts = dict(sorted(Counter(str(row["family"]) for row in rows).items()))
    if family_counts != {"apex": 32, "descending": 16}:
        raise ValueError(f"lateral roster family case counts differ: {family_counts}")
    return {
        "selected_origins": selected_origins,
        "origin_exclusions": origin_exclusions,
        "old_normalization_exclusions": old_normalization_exclusions,
        "block_counts": {block: len(members) for block, members in sorted(case_groups.items())},
        "background_coverage": {
            f"{family}/{half}/{side}/{band}": background_coverage[(family, half, side, band)]
            for family in FAMILIES for half in HALVES for side in SIDES for band in SPEED_BANDS
        },
    }


def _load_previous_away(
    evidence: Path,
    inventory: Mapping[str, Any],
    source_origin_rows: dict[str, list[dict[str, Any]]],
    source_scenarios: dict[str, list[dict[str, Any]]],
    source_physical_hashes: dict[str, set[str]],
    prior_hashes: list[dict[str, str]],
    prior_provenance: dict[str, Any],
) -> None:
    """Validate and add the retained 32-case descending-away source."""
    root = evidence / away.OUTPUT_RELATIVE
    seal_path = root / "input-seal.json"
    seal_raw, seal = away.read_json(seal_path)
    if seal.get("schema") != "entry-away-input-seal-v1" or seal.get("case_count") != 32:
        raise ValueError("retained descending-away input seal has an unexpected schema/count")

    refs: dict[str, tuple[Path, bytes, dict[str, Any]]] = {}
    for name, expected_path in (
        ("manifest", "manifest.json"),
        ("origin_exclusion", "origin-exclusion.json"),
        ("readback", "readback.json"),
    ):
        ref = seal.get(name, {})
        path = away.safe_join(root, ref.get("path"), f"retained away {name}")
        if path.name != expected_path:
            raise ValueError(f"retained away seal references an unexpected {name} path")
        raw, value = away.read_json(path)
        if sha256_bytes(raw) != ref.get("sha256"):
            raise ValueError(f"retained away seal {name} hash mismatch")
        refs[name] = (path, raw, value)

    manifest_path, manifest_raw, manifest = refs["manifest"]
    receipt_path, receipt_raw, receipt = refs["origin_exclusion"]
    readback_path, readback_raw, readback = refs["readback"]
    if manifest.get("schema") != away.SCHEMA:
        raise ValueError("retained descending-away manifest has an unexpected schema")
    if manifest.get("generator", {}).get("path") != away.GENERATOR_RELATIVE:
        raise ValueError("retained descending-away manifest points at an unexpected generator")
    away_generator_path = Path(away.__file__).resolve(strict=True)
    away_generator_hash = sha256_bytes(away_generator_path.read_bytes())
    if manifest.get("generator", {}).get("sha256") != away_generator_hash:
        raise ValueError("retained descending-away generator hash differs from current source")
    manifest_receipt = manifest.get("origin_exclusion", {})
    if manifest_receipt.get("path") != "origin-exclusion.json" or manifest_receipt.get("sha256") != sha256_bytes(receipt_raw):
        raise ValueError("retained descending-away manifest origin receipt reference/hash mismatch")
    if readback.get("schema") != "entry-away-readback-v1" or readback.get("status") != "verified":
        raise ValueError("retained descending-away readback is not verified")
    if readback.get("case_count") != 32 or readback.get("background_count") != 16:
        raise ValueError("retained descending-away readback has unexpected case/background counts")
    if readback.get("all_direct_and_reflected_origin_twins") != 0:
        raise ValueError("retained descending-away readback reports origin twins")
    if readback.get("manifest_sha256") != sha256_bytes(manifest_raw):
        raise ValueError("retained descending-away readback manifest hash mismatch")
    if readback.get("origin_exclusion_sha256") != sha256_bytes(receipt_raw):
        raise ValueError("retained descending-away readback exclusion hash mismatch")
    if receipt.get("schema") != "entry-away-origin-exclusion-v1" or receipt.get("selected_count") != 32:
        raise ValueError("retained descending-away origin receipt has an unexpected schema/count")
    if receipt.get("selected_direct_or_reflected_twins") != 0:
        raise ValueError("retained descending-away origin receipt reports twins")

    rows = manifest.get("cases")
    seal_rows = seal.get("case_hashes")
    readback_rows = readback.get("case_hashes")
    if not isinstance(rows, list) or len(rows) != 32:
        raise ValueError("retained descending-away manifest must contain 32 cases")
    if not isinstance(seal_rows, list) or len(seal_rows) != 32 or readback_rows != seal_rows:
        raise ValueError("retained descending-away seal/readback case hashes differ")
    row_by_id = {str(row.get("id")): row for row in rows}
    if len(row_by_id) != 32:
        raise ValueError("retained descending-away manifest contains duplicate IDs")

    scenario_objects: dict[str, dict[str, Any]] = {}
    scenario_source_rows: list[dict[str, Any]] = []
    for hash_row in seal_rows:
        row = row_by_id.get(str(hash_row.get("id")))
        if row is None or set(row) != away.CASE_FIELDS:
            raise ValueError("retained descending-away case schema or ID is invalid")
        for key in ("id", "scenario", "sha256"):
            if row.get(key) != hash_row.get(key):
                raise ValueError(f"retained descending-away seal/manifest mismatch for {key}")
        scenario_path = away.safe_join(root, row.get("scenario"), "retained away scenario")
        raw, scenario = away.read_json(scenario_path)
        if sha256_bytes(raw) != row.get("sha256") or scenario.get("id") != row.get("id"):
            raise ValueError(f"retained descending-away scenario hash/ID mismatch: {row.get('id')}")
        scenario_objects[str(row["scenario"])] = scenario
        scenario_source_rows.append({
            "id": str(row["id"]),
            "scenario": scenario,
            "sha256": str(row["sha256"]),
        })

    validation = away._validate_case_payloads(
        manifest,
        scenario_objects,
        historical_inventory=inventory,
        source_origin_rows=source_origin_rows,
        source_physical_hashes=source_physical_hashes,
    )
    if validation["origin_exclusions"] != manifest.get("origin_exclusions"):
        raise ValueError("retained descending-away origin exclusions fail fresh readback")
    if readback.get("origin_exclusions") != validation["origin_exclusions"]:
        raise ValueError("retained descending-away readback origin exclusions differ")
    if validation["old_normalization_exclusions"] != manifest.get("matched_normalization_exclusions"):
        raise ValueError("retained descending-away background exclusions fail fresh readback")
    expected_selected = [
        {
            "id": row["id"],
            "family": row_by_id[row["id"]]["family"],
            "block": row_by_id[row["id"]]["block"],
            "origin_signature_mm_urad": list(row["signature"]),
            "reflected_origin_signature_mm_urad": list(row["mirror"]),
        }
        for row in validation["selected_origins"]
    ]
    if receipt.get("selected_cases") != expected_selected:
        raise ValueError("retained descending-away receipt signatures differ from scenario readback")
    for name, report in validation["origin_exclusions"].items():
        source = receipt.get("sources", {}).get(name, {})
        if source.get("case_count") != len(source_origin_rows[name]):
            raise ValueError(f"retained descending-away receipt source count mismatch: {name}")
        if source.get("origin_comparison") != report:
            raise ValueError(f"retained descending-away receipt origin comparison mismatch: {name}")
        physical = validation["old_normalization_exclusions"][name]
        if source.get("physical_matched_normalization_count") != physical["source_unique_physical_normalization_count"] or source.get("matching_new_backgrounds") != 0:
            raise ValueError(f"retained descending-away receipt normalization mismatch: {name}")

    source_name = "previous_entry_away_32"
    source_origin_rows[source_name] = [
        {
            "id": row["id"],
            "signature": tuple(row["signature"]),
            "mirror": tuple(row["mirror"]),
        }
        for row in validation["selected_origins"]
    ]
    source_scenarios[source_name] = scenario_source_rows
    source_physical_hashes[source_name] = away._old_physical_hashes(
        {source_name: scenario_source_rows}
    )[source_name]

    added_hashes = [
        {"path": seal_path.relative_to(evidence).as_posix(), "sha256": sha256_bytes(seal_raw)},
        {"path": manifest_path.relative_to(evidence).as_posix(), "sha256": sha256_bytes(manifest_raw)},
        {"path": receipt_path.relative_to(evidence).as_posix(), "sha256": sha256_bytes(receipt_raw)},
        {"path": readback_path.relative_to(evidence).as_posix(), "sha256": sha256_bytes(readback_raw)},
        *[
            {"path": (root / row["scenario"]).relative_to(evidence).as_posix(), "sha256": row["sha256"]}
            for row in rows
        ],
    ]
    prior_hashes.extend(added_hashes)
    prior_provenance["entry_away_32"] = {
        "input_seal": seal_path.relative_to(evidence).as_posix(),
        "input_seal_sha256": sha256_bytes(seal_raw),
        "manifest": manifest_path.relative_to(evidence).as_posix(),
        "manifest_sha256": sha256_bytes(manifest_raw),
        "origin_exclusion": receipt_path.relative_to(evidence).as_posix(),
        "origin_exclusion_sha256": sha256_bytes(receipt_raw),
        "readback": readback_path.relative_to(evidence).as_posix(),
        "readback_sha256": sha256_bytes(readback_raw),
        "case_count": len(rows),
        "family_counts": readback.get("family_counts"),
        "origin_exclusions": validation["origin_exclusions"],
        "matched_normalization_exclusions": validation["old_normalization_exclusions"],
    }


def _prepare(evidence: Path) -> dict[str, Any]:
    evidence = evidence.resolve(strict=True)
    repo_root, course_root = roster._evidence_layout(evidence)
    # Inventory is read-only. Do not call roster._prepare(), which builds every
    # family and can fail on an unrelated contact-family seed.
    inventory = roster._inventory(repo_root, course_root)
    source_origin_rows, prior_scenarios, prior_hashes, prior_provenance = away._load_old_sources(
        repo_root, inventory
    )
    source_physical_hashes = away._old_physical_hashes(prior_scenarios)
    _load_previous_away(
        repo_root,
        inventory,
        source_origin_rows,
        prior_scenarios,
        source_physical_hashes,
        prior_hashes,
        prior_provenance,
    )
    old_physical_hashes = set().union(*source_physical_hashes.values())
    historical_inventory = inventory

    backgrounds: list[dict[str, Any]] = []
    case_rows: list[dict[str, Any]] = []
    scenario_files: dict[str, bytes] = {}
    scenario_objects: dict[str, dict[str, Any]] = {}
    candidate_exclusions: list[dict[str, Any]] = []
    used_physical_hashes: set[str] = set()
    used_origins: set[tuple[int, ...]] = set()

    for spec in _block_specs():
        family = str(spec["family"])
        seed = int(spec["seed"])
        candidates = _source_candidates(inventory, family, seed)
        matching = [
            row for row in candidates
            if row["family"] == family and row["shift"] == spec["generator_shift"]
        ]
        if len(matching) != roster.CASES_PER_FAMILY_SHIFT:
            raise ValueError(f"source generator returned an unexpected candidate count for {spec['block']}")
        start = mixed._randbelow(
            seed, f"entry-lateral/{spec['block']}/candidate-index", len(matching)
        )
        chosen: tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]] | None = None
        for offset in range(len(matching)):
            candidate_index = (start + offset) % len(matching)
            candidate = matching[candidate_index]
            physical_hash = sha256_bytes(
                json_bytes(away._normalize_physical_scenario(candidate["scenario_object"]))
            )
            reasons: list[str] = []
            old_background_matches = sorted(
                name for name, hashes in source_physical_hashes.items()
                if physical_hash in hashes
            )
            if old_background_matches:
                reasons.extend(f"matched_background_overlap:{name}" for name in old_background_matches)
            if physical_hash in used_physical_hashes:
                reasons.append("matched_background_overlap:new_lateral_roster")

            background, candidate_cases = _make_background(
                spec, candidate, historical_inventory
            )
            source_origin_matches = _origin_comparisons(candidate_cases, source_origin_rows)
            origin_overlap_sources = sorted(
                name for name, report in source_origin_matches.items()
                if report["either_match_cases"]
            )
            if origin_overlap_sources:
                reasons.extend(f"direct_or_reflected_origin_overlap:{name}" for name in origin_overlap_sources)
            if _has_fresh_origin_twin(candidate_cases, used_origins):
                reasons.append("direct_or_reflected_origin_overlap:new_lateral_roster")

            if reasons:
                candidate_exclusions.append({
                    "block": str(spec["block"]),
                    "generation_seed": seed,
                    "candidate_index": candidate_index,
                    "candidate_id": str(candidate["id"]),
                    "physical_background_sha256": physical_hash,
                    "reasons": reasons,
                    "origin_overlap_source_cases": {
                        name: source_origin_matches[name]["either_match_cases"]
                        for name in origin_overlap_sources
                    },
                })
                continue

            chosen = (background, candidate_cases, candidate)
            break

        if chosen is None:
            raise ValueError(f"no admissible outcome-blind background candidate for {spec['block']}")
        background, candidate_cases, candidate = chosen
        backgrounds.append(background)
        used_physical_hashes.add(str(background["physical_background_sha256"]))
        for item in candidate_cases:
            used_origins.update((tuple(item["signature"]), tuple(item["mirror"])))
            row = item["row"]
            case_rows.append(row)
            scenario_files[str(row["scenario"])] = json_bytes(item["scenario"])
            scenario_objects[str(row["scenario"])] = item["scenario"]

    background_counts = Counter(str(row["family"]) for row in backgrounds)
    if background_counts != Counter({"apex": 8, "descending": 8}):
        raise ValueError(f"lateral roster background family counts differ: {background_counts}")

    generator_path = Path(__file__).resolve(strict=True)
    live_path = Path(roster.__file__).resolve(strict=True)
    mixed_path = Path(mixed.__file__).resolve(strict=True)
    crossed_path = Path(crossed.__file__).resolve(strict=True)
    away_path = Path(away.__file__).resolve(strict=True)
    root = generator_path.parents[2]
    source_generators = [
        {"path": live_path.relative_to(root).as_posix(), "sha256": sha256_bytes(live_path.read_bytes()), "schema": roster.SCHEMA, "seed_sampler": mixed.SAMPLER},
        {"path": mixed_path.relative_to(root).as_posix(), "sha256": sha256_bytes(mixed_path.read_bytes()), "schema": mixed.SCHEMA, "seed_sampler": mixed.SAMPLER},
        {"path": crossed_path.relative_to(root).as_posix(), "sha256": sha256_bytes(crossed_path.read_bytes()), "schema": crossed.SCHEMA},
        {"path": away_path.relative_to(root).as_posix(), "sha256": sha256_bytes(away_path.read_bytes()), "schema": away.SCHEMA},
    ]
    input_hashes = [
        {"path": GENERATOR_RELATIVE, "sha256": sha256_bytes(generator_path.read_bytes())},
        *[{"path": item["path"], "sha256": item["sha256"]} for item in source_generators],
        *prior_hashes,
        *[
            {"path": source["manifest"], "sha256": source["manifest_sha256"]}
            for source in historical_inventory["sources"]
            if source.get("manifest") and source.get("manifest_sha256")
        ],
    ]
    unique_input_hashes: list[dict[str, str]] = []
    seen_hashes: set[tuple[str, str]] = set()
    for item in input_hashes:
        key = (str(item["path"]), str(item["sha256"]))
        if key not in seen_hashes:
            seen_hashes.add(key)
            unique_input_hashes.append({"path": key[0], "sha256": key[1]})

    historical_manifest = inventory
    source_counts = {name: len(items) for name, items in source_origin_rows.items()}
    expected_source_counts = {
        "historical_inventory": 500,
        "previous_live_handoff_80": 80,
        "previous_settled_centering_24": 24,
        "previous_entry_approach_84": 84,
        "previous_entry_crossed_64": 64,
        "previous_entry_away_32": 32,
    }
    if source_counts != expected_source_counts:
        raise ValueError(f"prior origin source counts differ from the registered set: {source_counts}")

    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "generator": {
            "path": GENERATOR_RELATIVE,
            "sha256": sha256_bytes(generator_path.read_bytes()),
        },
        "source_generators": source_generators,
        "declared_seeds": list(BACKGROUND_SEEDS),
        "physics_hz": PHYSICS_HZ,
        "controller_hz": CONTROLLER_HZ,
        "design": {
            "outcome_blind": True,
            "create_only": True,
            "game_or_simulator_runs": False,
            "case_count": 48,
            "background_count": 16,
            "family_background_counts": {"apex": 8, "descending": 8},
            "family_case_counts": {"apex": 32, "descending": 16},
            "background_factors": "one background for each family x half A/B x world target side east/west x absolute vx band low/high",
            "apex_cells": "near/far x toward/away; near 110-125 m, far 145-158 m; one absolute vx is held fixed across all four siblings",
            "descending_cells": "near/far x toward; near 15-30 m, far 50-65 m; the same signed vx is held fixed across both siblings",
            "distance_support_m": {
                family: {name: [value / 1_000 for value in limits] for name, limits in bands.items()}
                for family, bands in DISTANCE_SUPPORT_MM.items()
            },
            "speed_band_support_mps": {
                name: [value / 1_000 for value in limits]
                for name, limits in SPEED_SUPPORT_MMPS.items()
            },
            "target_side_factor": {
                "east": "target center minus initial x is positive",
                "west": "target center minus initial x is negative",
            },
            "matched_siblings": "same scenario except ID, name, initial_state.position_m.x, and initial_state.velocity_mps.x; apex holds absolute vx fixed and descending holds signed vx fixed",
            "normalization": "entry_crossed matched normalization removes only ID, name, initial_state.position_m.x, and initial_state.velocity_mps.x; entry_away physical normalization removes ID, name, description, tags, metadata, and initial x/vx",
            "background_parents": "fresh live_handoff_roster._make_case scenarios sampled for only the target family and deterministic predeclared seeds; no all-family source build",
            "origin_twin_rule": "selected direct and reflected 1 mm / 1 microradian signatures are excluded against the historical inventory and prior live-handoff, settled-centering, entry-approach, and crossed starts",
        },
        "historical_inventory": {
            "evidence_root": str(repo_root),
            "source_references": historical_manifest["source_references"],
            "unique_scenario_count": historical_manifest["unique_scenario_count"],
            "deduplicated_reference_count": historical_manifest["deduplicated_reference_count"],
            "family_counts": historical_manifest["family_counts"],
            "sources": historical_manifest["sources"],
            "families": historical_manifest["families"],
            "scenario_input_hashes": [
                {
                    "cohort": row["cohort"], "family": row["family"], "id": row["id"],
                    "path": row["path"], "sha256": row["sha256"],
                }
                for row in inventory["rows"]
            ],
            "scenario_input_hashes_sha256": sha256_bytes(json_bytes([
                {
                    "cohort": row["cohort"], "family": row["family"], "id": row["id"],
                    "path": row["path"], "sha256": row["sha256"],
                }
                for row in inventory["rows"]
            ])),
        },
        "previous_origin_sources": prior_provenance,
        "input_hashes": unique_input_hashes,
        "origin_exclusion": {"path": "origin-exclusion.json", "sha256": "pending"},
        "backgrounds": backgrounds,
        "coverage": {
            "backgrounds_per_family_half_side_speed_cell": {
                f"{family}/{half}/{side}/{band}": 1
                for family in FAMILIES
                for half in HALVES
                for side in SIDES
                for band in SPEED_BANDS
            },
            "cases_per_background": {"apex": 4, "descending": 2},
            "backgrounds_per_family": dict(sorted(background_counts.items())),
        },
        "candidate_exclusions": candidate_exclusions,
        "cases": case_rows,
    }

    validation = _validate_case_payloads(
        manifest,
        scenario_objects,
        historical_inventory=historical_inventory,
        source_origin_rows=source_origin_rows,
        source_physical_hashes=source_physical_hashes,
    )
    manifest["origin_exclusions"] = validation["origin_exclusions"]
    manifest["matched_normalization_exclusions"] = validation["old_normalization_exclusions"]
    manifest["validation"] = {
        "block_counts": validation["block_counts"],
        "background_coverage": validation["background_coverage"],
    }

    receipt = {
        "schema": "entry-lateral-origin-exclusion-v1",
        "method": {
            "signature": "target-relative displacement, clearance, horizontal/vertical velocity, pad separation, cargo, and fuel quantized to 1 mm / 1 g; attitude and angular rate quantized to 1 microradian",
            "reflection": "negate target-relative horizontal displacement, vx, attitude, angular rate, and signed pad separation; preserve all other origin values",
            "comparison": "compare each selected case and its horizontal reflection against the historical inventory and prior live-handoff, settled-centering, entry-approach, and crossed starts",
            "matched_normalization": "within-background matched normalization removes only id, name, initial x, and initial vx; cross-background physical normalization also removes description, tags, and metadata",
        },
        "sources": {
            name: {
                "case_count": len(source_origin_rows[name]),
                "origin_comparison": validation["origin_exclusions"][name],
                "physical_matched_normalization_count": len(source_physical_hashes[name]),
                "matching_new_backgrounds": validation["old_normalization_exclusions"][name]["matching_new_backgrounds"],
            }
            for name in source_origin_rows
        },
        "candidate_exclusions": candidate_exclusions,
        "selected_count": len(case_rows),
        "selected_direct_or_reflected_twins": 0,
        "selected_cases": [
            {
                "id": item["id"],
                "family": item["family"],
                "block": item["block"],
                "origin_signature_mm_urad": list(item["signature"]),
                "reflected_origin_signature_mm_urad": list(item["mirror"]),
            }
            for item in validation["selected_origins"]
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
        "scenario_objects": scenario_objects,
        "source_origin_rows": source_origin_rows,
        "source_physical_hashes": source_physical_hashes,
        "historical_inventory": historical_inventory,
        "validation": validation,
        "generator_sha256": sha256_bytes(generator_path.read_bytes()),
    }


def _verify_material(
    output: Path, prepared: Mapping[str, Any]
) -> tuple[dict[str, Any], bytes, dict[str, Any]]:
    manifest_raw, manifest = away.read_json(output / "manifest.json")
    receipt_raw, receipt = away.read_json(output / "origin-exclusion.json")
    if manifest != prepared["manifest"] or receipt != prepared["receipt"]:
        raise ValueError("written lateral manifest or origin receipt differs from preflight")
    if manifest.get("schema") != SCHEMA or manifest.get("physics_hz") != PHYSICS_HZ or manifest.get("controller_hz") != CONTROLLER_HZ:
        raise ValueError("written lateral manifest schema or cadence contract changed")
    if manifest.get("generator", {}).get("sha256") != prepared["generator_sha256"]:
        raise ValueError("manifest.generator.sha256 does not match the generator source")
    if sha256_bytes(receipt_raw) != manifest["origin_exclusion"].get("sha256"):
        raise ValueError("written lateral origin exclusion hash mismatch")
    if receipt.get("selected_direct_or_reflected_twins") != 0:
        raise ValueError("written lateral origin receipt reports direct/reflected twins")

    scenario_objects: dict[str, dict[str, Any]] = {}
    for row in manifest.get("cases", []):
        path = away.safe_join(output, row.get("scenario"), "written lateral scenario")
        raw, scenario = away.read_json(path)
        if sha256_bytes(raw) != row.get("sha256") or scenario.get("id") != row.get("id"):
            raise ValueError(f"written lateral scenario hash or ID mismatch: {row.get('id')}")
        scenario_objects[str(row["scenario"])] = scenario

    validation = _validate_case_payloads(
        manifest,
        scenario_objects,
        historical_inventory=prepared["historical_inventory"],
        source_origin_rows=prepared["source_origin_rows"],
        source_physical_hashes=prepared["source_physical_hashes"],
    )
    if validation["origin_exclusions"] != manifest.get("origin_exclusions"):
        raise ValueError("written lateral origin exclusions differ from readback")
    if validation["old_normalization_exclusions"] != manifest.get("matched_normalization_exclusions"):
        raise ValueError("written lateral matched-normalization exclusions differ from readback")
    expected_block_counts = {
        str(row["block"]): (4 if row["family"] == "apex" else 2)
        for row in manifest["backgrounds"]
    }
    if validation["block_counts"] != expected_block_counts:
        raise ValueError("written lateral backgrounds do not have the registered case counts")

    case_hashes = [
        {"id": row["id"], "scenario": row["scenario"], "sha256": row["sha256"]}
        for row in manifest["cases"]
    ]
    readback = {
        "schema": "entry-lateral-readback-v1",
        "status": "verified",
        "manifest_sha256": sha256_bytes(manifest_raw),
        "origin_exclusion_sha256": sha256_bytes(receipt_raw),
        "case_count": 48,
        "background_count": 16,
        "family_counts": {"apex": 32, "descending": 16},
        "background_family_counts": {"apex": 8, "descending": 8},
        "block_counts": validation["block_counts"],
        "family_half_side_speed_background_counts": validation["background_coverage"],
        "all_direct_and_reflected_origin_twins": 0,
        "matched_scenario_normalizations": {
            "within_background_siblings_verified": 16,
            "distinct_physical_backgrounds": 16,
            "old_source_disjointness": validation["old_normalization_exclusions"],
            "normalization_rule": manifest["design"]["normalization"],
        },
        "origin_exclusions": validation["origin_exclusions"],
        "case_hashes": case_hashes,
    }
    return readback, json_bytes(readback), validation


def _verify_seal(output: Path, readback_raw: bytes) -> dict[str, Any]:
    seal_raw, seal = away.read_json(output / "input-seal.json")
    expected_hashes = json.loads(readback_raw)["case_hashes"]
    if seal.get("schema") != "entry-lateral-input-seal-v1" or seal.get("case_count") != 48:
        raise ValueError("written lateral input seal has an unexpected schema or count")
    if seal.get("case_hashes") != expected_hashes:
        raise ValueError("written lateral seal case hashes differ from verified readback")
    for name, filename in (
        ("manifest", "manifest.json"),
        ("origin_exclusion", "origin-exclusion.json"),
        ("readback", "readback.json"),
    ):
        raw = (output / filename).read_bytes()
        ref = seal.get(name, {})
        if ref.get("path") != filename or ref.get("sha256") != sha256_bytes(raw):
            raise ValueError(f"written lateral seal {name} reference/hash mismatch")
    if sha256_bytes((output / "readback.json").read_bytes()) != sha256_bytes(readback_raw):
        raise ValueError("written lateral readback changed after sealing")
    return {"input_seal_sha256": sha256_bytes(seal_raw), "case_count": 48}


def _summary(output: Path, prepared: Mapping[str, Any], *, dry_run: bool) -> dict[str, Any]:
    validation = prepared["validation"]
    return {
        "schema": SCHEMA,
        "output": str(output),
        "case_count": 48,
        "background_count": 16,
        "family_case_counts": {"apex": 32, "descending": 16},
        "family_background_counts": {"apex": 8, "descending": 8},
        "declared_seeds": list(BACKGROUND_SEEDS),
        "prior_origin_source_counts": {
            name: len(rows) for name, rows in prepared["source_origin_rows"].items()
        },
        "candidate_exclusions": len(prepared["manifest"]["candidate_exclusions"]),
        "all_direct_and_reflected_origin_twins": 0,
        "matched_normalization_exclusions": validation["old_normalization_exclusions"],
        "dry_run": dry_run,
    }


def generate(evidence: Path, output: Path, *, dry_run: bool = False) -> dict[str, Any]:
    output = output.expanduser().absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"create-only output path already exists: {output}")
    prepared = _prepare(evidence)
    summary = _summary(output, prepared, dry_run=dry_run)
    if dry_run:
        return summary

    output.mkdir(parents=True, exist_ok=False)
    (output / "scenarios").mkdir()
    for relative, data in sorted(prepared["scenario_files"].items()):
        away.write_new(output / relative, data)
    away.write_new(output / "origin-exclusion.json", prepared["receipt_bytes"])
    away.write_new(output / "manifest.json", prepared["manifest_bytes"])

    # The complete on-disk case, background, provenance, and origin readback
    # precedes creation of both the readback record and final input seal.
    readback, readback_raw, validation = _verify_material(output, prepared)
    away.write_new(output / "readback.json", readback_raw)
    case_hashes = readback["case_hashes"]
    seal = {
        "schema": "entry-lateral-input-seal-v1",
        "case_count": len(case_hashes),
        "case_hashes": case_hashes,
        "manifest": {
            "path": "manifest.json",
            "sha256": sha256_bytes((output / "manifest.json").read_bytes()),
        },
        "origin_exclusion": {
            "path": "origin-exclusion.json",
            "sha256": sha256_bytes((output / "origin-exclusion.json").read_bytes()),
        },
        "readback": {"path": "readback.json", "sha256": sha256_bytes(readback_raw)},
    }
    away.write_new(output / "input-seal.json", json_bytes(seal))
    seal_summary = _verify_seal(output, readback_raw)
    summary.update({
        "manifest_sha256": sha256_bytes((output / "manifest.json").read_bytes()),
        "input_seal_sha256": seal_summary["input_seal_sha256"],
        "all_direct_and_reflected_origin_twins": readback["all_direct_and_reflected_origin_twins"],
        "origin_exclusions": validation["origin_exclusions"],
        "dry_run": False,
    })
    return summary


def verify(evidence: Path, output: Path) -> dict[str, Any]:
    output = output.expanduser().absolute()
    if output.is_symlink() or not output.is_dir():
        raise ValueError(f"expected a regular roster directory: {output}")
    output = output.resolve(strict=True)
    prepared = _prepare(evidence)
    readback, readback_raw, validation = _verify_material(output, prepared)
    stored_raw, stored = away.read_json(output / "readback.json")
    if stored != readback or stored_raw != readback_raw:
        raise ValueError("stored lateral readback differs from fresh on-disk verification")
    seal_summary = _verify_seal(output, readback_raw)
    return {
        "schema": SCHEMA,
        "status": "verified",
        "output": str(output),
        "case_count": 48,
        "background_count": 16,
        "input_seal_sha256": seal_summary["input_seal_sha256"],
        "all_direct_and_reflected_origin_twins": readback["all_direct_and_reflected_origin_twins"],
        "origin_exclusions": validation["origin_exclusions"],
        "matched_normalization_exclusions": validation["old_normalization_exclusions"],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("generate", "verify"):
        child = subparsers.add_parser(command)
        child.add_argument(
            "--evidence", type=Path, required=True,
            help="powered-descent-lab repository root containing retained evidence",
        )
        child.add_argument(
            "--output", type=Path, required=True,
            help="new output path for generate; sealed roster path for verify",
        )
        if command == "generate":
            child.add_argument(
                "--dry-run", action="store_true",
                help="prepare and audit the roster without writing files",
            )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "generate":
            result = generate(args.evidence, args.output, dry_run=args.dry_run)
        else:
            result = verify(args.evidence, args.output)
        print(json.dumps(result, indent=2, sort_keys=True))
    except (FileExistsError, OSError, ValueError, KeyError, TypeError, AssertionError) as error:
        print(f"entry lateral roster: error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
