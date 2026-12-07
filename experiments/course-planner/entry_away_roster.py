"""Create and seal an outcome-blind descending-away Lunar Lander roster.

Sixteen independent backgrounds each receive matched near/far starts that are
both moving away from the target pad. This script generates inputs only; it
does not run the game or inspect flight outcomes. All output files are
create-only, and the input seal is written after complete readback validation.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any, Iterable, Mapping

import entry_crossed_roster as crossed
import live_handoff_roster as roster
import mixed_motion_draws as mixed


SCHEMA = "entry-away-roster-v1"
GENERATOR_RELATIVE = "experiments/course-planner/entry_away_roster.py"
OUTPUT_RELATIVE = Path("outputs/course-planner/entry-away-confirm.NYl1OqBn/roster")
CROSSED_EVIDENCE = Path("outputs/course-planner/entry-crossed.pNGtOqcV/roster-retry")
CROSSED_GENERATOR_RELATIVE = "experiments/course-planner/entry_crossed_roster.py"
FAMILY = "descending"
HALVES = ("A", "B")
SIDES = ("east", "west")
SPEED_BANDS = ("low", "high")
DISTANCES = ("near", "far")
DISTANCE_SUPPORT_MM = {"near": (15_000, 30_000), "far": (50_000, 65_000)}
SPEED_SUPPORT_MMPS = {"low": (4_000, 6_000), "high": (8_000, 10_000)}
BACKGROUND_SEEDS = tuple(range(20261221, 20261237))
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


def _block_specs() -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    seed_index = 0
    for half in HALVES:
        for side in SIDES:
            for band in SPEED_BANDS:
                first_shift = crossed._block_source_shift(half, side, band)
                for replicate in (1, 2):
                    shift = first_shift if replicate == 1 else ("shifted" if first_shift == "nominal" else "nominal")
                    block = f"entry-away-descending-{half}-{side}-{band}-{replicate:02d}"
                    specs.append({
                        "block": block,
                        "family": FAMILY,
                        "half": half,
                        "side": side,
                        "speed_band": band,
                        "replicate": replicate,
                        "seed": BACKGROUND_SEEDS[seed_index],
                        "generator_shift": shift,
                    })
                    seed_index += 1
    if seed_index != len(BACKGROUND_SEEDS):
        raise ValueError("predeclared background seed count does not match the design")
    return specs


def _normalize_physical_scenario(scenario: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize physical inputs, omitting labels and the crossed x/vx factors."""
    normalized = deepcopy(dict(scenario))
    for key in ("id", "name", "description", "tags", "metadata"):
        normalized.pop(key, None)
    state = normalized["initial_state"]
    state["position_m"].pop("x", None)
    state["velocity_mps"].pop("x", None)
    return normalized


def _old_physical_hashes(sources: Mapping[str, list[dict[str, Any]]]) -> dict[str, set[str]]:
    return {
        name: {
            sha256_bytes(json_bytes(_normalize_physical_scenario(row["scenario"])))
            for row in rows
        }
        for name, rows in sources.items()
    }


def _load_crossed_evidence(evidence: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], list[dict[str, str]]]:
    root = evidence / CROSSED_EVIDENCE
    seal_path = root / "input-seal.json"
    seal_raw, seal = read_json(seal_path)
    if seal.get("schema") != "entry-crossed-input-seal-v1" or seal.get("case_count") != 64:
        raise ValueError("retained crossed roster has an unexpected input seal")

    refs: dict[str, tuple[Path, bytes, dict[str, Any]]] = {}
    for name in ("manifest", "origin_exclusion", "readback"):
        ref = seal.get(name, {})
        path = safe_join(root, ref.get("path"), f"crossed {name}")
        raw, value = read_json(path)
        if sha256_bytes(raw) != ref.get("sha256"):
            raise ValueError(f"retained crossed {name} hash mismatch")
        refs[name] = (path, raw, value)

    manifest_path, manifest_raw, manifest = refs["manifest"]
    receipt_path, receipt_raw, receipt = refs["origin_exclusion"]
    readback_path, readback_raw, readback = refs["readback"]
    if manifest.get("schema") != "entry-crossed-roster-v1":
        raise ValueError("retained crossed manifest has an unexpected schema")
    if manifest.get("generator", {}).get("path") != CROSSED_GENERATOR_RELATIVE:
        raise ValueError("retained crossed manifest points at an unexpected generator")
    generator_path = Path(crossed.__file__).resolve(strict=True)
    generator_hash = sha256_bytes(generator_path.read_bytes())
    if manifest["generator"].get("sha256") != generator_hash:
        raise ValueError("retained crossed roster does not match the maintained crossed generator")
    if readback.get("schema") != "entry-crossed-readback-v1" or readback.get("status") != "verified":
        raise ValueError("retained crossed readback is not verified")
    if readback.get("all_direct_and_reflected_origin_twins") != 0:
        raise ValueError("retained crossed readback reports origin twins")
    if readback.get("manifest_sha256") != sha256_bytes(manifest_raw):
        raise ValueError("retained crossed readback manifest hash mismatch")
    if readback.get("origin_exclusion_sha256") != sha256_bytes(receipt_raw):
        raise ValueError("retained crossed readback exclusion hash mismatch")
    if receipt.get("schema") != "entry-crossed-origin-exclusion-v1" or receipt.get("selected_count") != 64:
        raise ValueError("retained crossed origin exclusion receipt has an unexpected schema or count")
    if receipt.get("selected_direct_or_reflected_twins") != 0:
        raise ValueError("retained crossed origin exclusion receipt reports twins")

    rows = manifest.get("cases")
    sealed_rows = seal.get("case_hashes")
    readback_rows = readback.get("case_hashes")
    if not isinstance(rows, list) or len(rows) != 64:
        raise ValueError("retained crossed manifest must contain 64 cases")
    if not isinstance(sealed_rows, list) or len(sealed_rows) != 64 or not isinstance(readback_rows, list) or len(readback_rows) != 64:
        raise ValueError("retained crossed seal or readback does not hash 64 cases")
    row_by_id = {str(row.get("id")): row for row in rows}
    if len(row_by_id) != 64:
        raise ValueError("retained crossed manifest contains duplicate IDs")
    if sealed_rows != readback_rows:
        raise ValueError("retained crossed seal and readback case hashes differ")

    origin_rows: list[dict[str, Any]] = []
    source_rows: list[dict[str, Any]] = []
    for hash_row in sealed_rows:
        row = row_by_id.get(str(hash_row.get("id")))
        if row is None:
            raise ValueError("retained crossed seal references an unknown case")
        for key in ("id", "scenario", "sha256"):
            if row.get(key) != hash_row.get(key):
                raise ValueError(f"retained crossed seal/manifest mismatch for {key}")
        scenario_path = safe_join(root, row.get("scenario"), "crossed scenario")
        raw, scenario = read_json(scenario_path)
        if sha256_bytes(raw) != row.get("sha256") or scenario.get("id") != row.get("id"):
            raise ValueError(f"retained crossed scenario hash or ID mismatch: {row.get('id')}")
        family = str(row.get("family"))
        origin = roster._validate_historical_scenario(scenario, family, "retained crossed")
        signature = roster._origin_signature(scenario, family)
        mirror = roster._origin_signature(scenario, family, mirror=True)
        origin_rows.append({
            "cohort": "previous_entry_crossed_64",
            "family": family,
            "id": str(row["id"]),
            "path": (CROSSED_EVIDENCE / str(row["scenario"])).as_posix(),
            "sha256": sha256_bytes(raw),
            "origin": origin,
            "signature": signature,
            "mirror": mirror,
            "scenario": scenario,
        })
        source_rows.append({
            "id": str(row["id"]),
            "scenario": scenario,
            "sha256": sha256_bytes(json_bytes(_normalize_physical_scenario(scenario))),
        })

    hashes = [
        {"path": path.relative_to(evidence).as_posix(), "sha256": digest}
        for path, digest in (
            (seal_path, sha256_bytes(seal_raw)),
            (manifest_path, sha256_bytes(manifest_raw)),
            (receipt_path, sha256_bytes(receipt_raw)),
            (readback_path, sha256_bytes(readback_raw)),
        )
    ]
    hashes.append({"path": CROSSED_GENERATOR_RELATIVE, "sha256": generator_hash})
    provenance = {
        "input_seal": seal_path.relative_to(evidence).as_posix(),
        "input_seal_sha256": sha256_bytes(seal_raw),
        "manifest": manifest_path.relative_to(evidence).as_posix(),
        "manifest_sha256": sha256_bytes(manifest_raw),
        "origin_exclusion": receipt_path.relative_to(evidence).as_posix(),
        "origin_exclusion_sha256": sha256_bytes(receipt_raw),
        "readback": readback_path.relative_to(evidence).as_posix(),
        "readback_sha256": sha256_bytes(readback_raw),
        "generator": {"path": CROSSED_GENERATOR_RELATIVE, "sha256": generator_hash},
        "case_count": 64,
    }
    return origin_rows, source_rows, provenance, hashes


def _load_old_sources(
    evidence: Path, inventory: Mapping[str, Any]
) -> tuple[
    dict[str, list[dict[str, Any]]],
    dict[str, list[dict[str, Any]]],
    list[dict[str, str]],
    dict[str, Any],
]:
    old_sources, old_hashes, old_provenance = crossed.load_previous_rosters(evidence, roster)
    historical = crossed._historical_origin_rows(inventory, roster)
    sources: dict[str, list[dict[str, Any]]] = {"historical_inventory": historical, **old_sources}
    crossed_origins, crossed_scenarios, crossed_provenance, crossed_hashes = _load_crossed_evidence(evidence)
    sources["previous_entry_crossed_64"] = crossed_origins

    if len(historical) != 500:
        raise ValueError(f"expected 500 historical origin rows, got {len(historical)}")
    expected_counts = {
        "historical_inventory": 500,
        "previous_live_handoff_80": 80,
        "previous_settled_centering_24": 24,
        "previous_entry_approach_84": 84,
        "previous_entry_crossed_64": 64,
    }
    for name, count in expected_counts.items():
        if len(sources.get(name, [])) != count:
            raise ValueError(f"origin source {name} contains {len(sources.get(name, []))}, expected {count}")

    source_scenarios: dict[str, list[dict[str, Any]]] = {
        "historical_inventory": [
            {"id": row["id"], "scenario": row["scenario"], "sha256": row["sha256"]}
            for row in inventory["rows"]
        ],
        "previous_live_handoff_80": old_sources["previous_live_handoff_80"],
        "previous_settled_centering_24": old_sources["previous_settled_centering_24"],
        "previous_entry_approach_84": old_sources["previous_entry_approach_84"],
        "previous_entry_crossed_64": crossed_scenarios,
    }
    hashes = [
        *old_hashes,
        *crossed_hashes,
        *[
            {"path": row["path"], "sha256": row["sha256"]}
            for row in inventory["rows"]
            if row.get("path") and row.get("sha256")
        ],
    ]
    provenance = {
        **old_provenance,
        "entry_crossed_64": crossed_provenance,
    }
    # Keep only unique path/hash references while preserving their stable order.
    unique_hashes: list[dict[str, str]] = []
    seen_hashes: set[tuple[str, str]] = set()
    for row in hashes:
        item = (str(row["path"]), str(row["sha256"]))
        if item not in seen_hashes:
            seen_hashes.add(item)
            unique_hashes.append({"path": item[0], "sha256": item[1]})
    return sources, source_scenarios, unique_hashes, provenance


def _source_candidates(inventory: Mapping[str, Any], seed: int) -> list[dict[str, Any]]:
    original_seed = roster.SEED
    try:
        roster.SEED = seed
        historical = inventory["families"][FAMILY]
        candidates: list[dict[str, Any]] = []
        template = inventory["template"]["scenario"]
        base_sha256 = inventory["template"]["base_input_sha256"]
        for shift in ("nominal", "shifted"):
            target_signs = mixed._balanced_signs(seed, f"{FAMILY}/{shift}/target-directions", roster.CASES_PER_FAMILY_SHIFT)
            vx_signs = mixed._balanced_signs(seed, f"{FAMILY}/{shift}/vx-directions", roster.CASES_PER_FAMILY_SHIFT)
            for index, (target_sign, vx_sign) in enumerate(zip(target_signs, vx_signs, strict=True)):
                candidate = roster._make_case(
                    template=template,
                    base_sha256=base_sha256,
                    family=FAMILY,
                    shift=shift,
                    index=index,
                    family_rows=inventory["rows"],
                    historical_max_m=float(historical["historical_max_abs_target_displacement_m"]),
                    target_sign=target_sign,
                    vx_sign=vx_sign,
                )
                candidate["sha256"] = sha256_bytes(roster.json_bytes(candidate["scenario_object"]))
                candidate["generation_seed"] = seed
                candidates.append(candidate)
        if len(candidates) != 2 * roster.CASES_PER_FAMILY_SHIFT:
            raise ValueError(f"descending-only source generator returned {len(candidates)} candidates")
        return candidates
    finally:
        roster.SEED = original_seed


def _candidate_for_background(
    candidates: list[dict[str, Any]],
    *,
    spec: Mapping[str, Any],
    old_physical_hashes: Mapping[str, set[str]],
    used_physical_hashes: set[str],
) -> tuple[dict[str, Any], int, str]:
    matching = [
        row for row in candidates
        if row["family"] == FAMILY and row["shift"] == spec["generator_shift"]
    ]
    if len(matching) != roster.CASES_PER_FAMILY_SHIFT:
        raise ValueError(f"source generator returned an unexpected candidate count for {spec['block']}")
    seed = int(spec["seed"])
    start = mixed._randbelow(seed, f"entry-away/{spec['block']}/candidate-index", len(matching))
    all_old = set().union(*old_physical_hashes.values())
    for offset in range(len(matching)):
        index = (start + offset) % len(matching)
        candidate = matching[index]
        normalized = _normalize_physical_scenario(candidate["scenario_object"])
        digest = sha256_bytes(json_bytes(normalized))
        if digest not in all_old and digest not in used_physical_hashes:
            return candidate, index, digest
    raise ValueError(f"no new physically distinct background candidate is available for {spec['block']}")


def _origin_comparison_rows(
    cases: list[Mapping[str, Any]],
    sources: Mapping[str, list[dict[str, Any]]],
) -> dict[str, dict[str, int]]:
    selected = [
        {
            "id": row["id"],
            "signature": tuple(row["origin_signature_mm_urad"]),
            "mirror": tuple(row["reflected_origin_signature_mm_urad"]),
        }
        for row in cases
    ]
    return {
        name: crossed._origin_comparison(selected, rows)
        for name, rows in sources.items()
    }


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
    if not isinstance(rows, list) or len(rows) != 32:
        raise ValueError("away roster must contain exactly 32 case rows")
    if not isinstance(backgrounds, list) or len(backgrounds) != 16:
        raise ValueError("away roster must contain exactly 16 backgrounds")
    if any(set(row) != CASE_FIELDS for row in rows):
        raise ValueError("away manifest case rows do not match the declared 10-field schema")
    if manifest.get("declared_seeds") != list(BACKGROUND_SEEDS):
        raise ValueError("away manifest does not contain the exact predeclared seed list")
    background_seeds = [row.get("generation_seed") for row in backgrounds]
    if len(set(background_seeds)) != 16 or set(background_seeds) != set(BACKGROUND_SEEDS):
        raise ValueError("away backgrounds do not use the sixteen unique predeclared seeds")

    by_id = {str(row["id"]): row for row in rows}
    if len(by_id) != 32:
        raise ValueError("away manifest contains duplicate case IDs")
    background_by_block = {str(row["block"]): row for row in backgrounds}
    if len(background_by_block) != 16:
        raise ValueError("away manifest contains duplicate background blocks")

    block_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    selected: list[dict[str, Any]] = []
    normalized_by_block: dict[str, set[str]] = defaultdict(set)
    physical_by_block: dict[str, set[str]] = defaultdict(set)
    cross_background_physical: dict[str, str] = {}
    all_case_paths: set[str] = set()

    for row in rows:
        case_id = str(row["id"])
        block = str(row["block"])
        if row["family"] != FAMILY or row["motion"] != "away":
            raise ValueError(f"case {case_id} is not a descending-away input")
        if row["half"] not in HALVES or row["distance"] not in DISTANCES or row["side"] not in SIDES or row["speed_band"] not in SPEED_BANDS:
            raise ValueError(f"case {case_id} has an invalid factor value")
        if block not in background_by_block:
            raise ValueError(f"case {case_id} references an unknown background")
        relative = str(row["scenario"])
        if relative in all_case_paths:
            raise ValueError(f"case {case_id} repeats a scenario path")
        all_case_paths.add(relative)
        scenario = scenario_objects.get(relative)
        if scenario is None or scenario.get("id") != case_id:
            raise ValueError(f"scenario payload is missing or has an unexpected ID: {case_id}")
        raw = json_bytes(scenario)
        if sha256_bytes(raw) != row["sha256"]:
            raise ValueError(f"scenario bytes do not match the manifest hash: {case_id}")

        origin = roster._validate_historical_scenario(scenario, FAMILY, "away case")
        crossed._flat_world_and_kinematics(
            scenario, FAMILY, origin, historical_inventory
        )
        target = next(p for p in scenario["world"]["landing_pads"] if p.get("id") == TARGET_PAD_ID)
        dx = float(target["center_x_m"]) - float(scenario["initial_state"]["position_m"]["x"])
        vx = float(scenario["initial_state"]["velocity_mps"]["x"])
        if row["side"] == "east" and dx <= 0 or row["side"] == "west" and dx >= 0:
            raise ValueError(f"case {case_id} violates positive-east/negative-west target displacement")
        if dx * vx >= 0:
            raise ValueError(f"case {case_id} is not moving away from the target")
        distance_low, distance_high = DISTANCE_SUPPORT_MM[row["distance"]]
        distance_mm = int(round(abs(dx) * 1_000))
        if not distance_low <= distance_mm <= distance_high:
            raise ValueError(f"case {case_id} is outside its declared distance band")
        speed_low, speed_high = SPEED_SUPPORT_MMPS[row["speed_band"]]
        speed_mmps = int(round(abs(vx) * 1_000))
        if not speed_low <= speed_mmps <= speed_high:
            raise ValueError(f"case {case_id} is outside its declared absolute-speed band")
        if scenario.get("sim", {}).get("physics_hz") != PHYSICS_HZ or scenario.get("sim", {}).get("controller_hz") != CONTROLLER_HZ:
            raise ValueError(f"case {case_id} cadence differs from 120/60 Hz")

        signature = roster._origin_signature(scenario, FAMILY)
        mirror = roster._origin_signature(scenario, FAMILY, mirror=True)
        selected.append({
            "id": case_id,
            "signature": signature,
            "mirror": mirror,
            "origin_signature_mm_urad": list(signature),
            "reflected_origin_signature_mm_urad": list(mirror),
        })
        normalized_hash = sha256_bytes(json_bytes(crossed._normalize_matched_scenario(scenario)))
        physical_hash = sha256_bytes(json_bytes(_normalize_physical_scenario(scenario)))
        normalized_by_block[block].add(normalized_hash)
        physical_by_block[block].add(physical_hash)
        if row["distance"] == "near":
            cross_background_physical[block] = physical_hash
        block_rows[block].append(row)

    if set(block_rows) != set(background_by_block):
        raise ValueError("one or more declared backgrounds have no cases")
    twin_signatures: set[tuple[int, ...]] = set()
    for row in selected:
        signature, mirror = row["signature"], row["mirror"]
        if signature == mirror or signature in twin_signatures or mirror in twin_signatures:
            raise ValueError(f"away roster contains a direct/reflected origin twin: {row['id']}")
        twin_signatures.update((signature, mirror))

    for block, cases in block_rows.items():
        if len(cases) != 2 or {row["distance"] for row in cases} != set(DISTANCES):
            raise ValueError(f"background {block} must contain one near and one far case")
        near = next(row for row in cases if row["distance"] == "near")
        far = next(row for row in cases if row["distance"] == "far")
        for factor in ("family", "block", "half", "motion", "side", "speed_band"):
            if near[factor] != far[factor]:
                raise ValueError(f"matched siblings in {block} disagree on {factor}")
        near_scenario = scenario_objects[near["scenario"]]
        far_scenario = scenario_objects[far["scenario"]]
        if crossed._normalize_matched_scenario(near_scenario) != crossed._normalize_matched_scenario(far_scenario):
            raise ValueError(f"matched siblings in {block} differ beyond ID/name/x/vx")
        if float(near_scenario["initial_state"]["velocity_mps"]["x"]) != float(far_scenario["initial_state"]["velocity_mps"]["x"]):
            raise ValueError(f"matched siblings in {block} do not share signed horizontal velocity")
        background = background_by_block[block]
        physical_hashes = physical_by_block[block]
        if len(physical_hashes) != 1:
            raise ValueError(f"matched siblings in {block} have different physical normalization")
        physical_hash = next(iter(physical_hashes))
        if physical_hash != background.get("physical_background_sha256"):
            raise ValueError(f"background {block} physical normalization hash mismatch")
        if background.get("matched_background_sha256") != sha256_bytes(json_bytes(crossed._normalize_matched_scenario(near_scenario))):
            raise ValueError(f"background {block} matched normalization hash mismatch")
        if float(near_scenario["initial_state"]["attitude_rad"]) != float(background["authored_attitude_rad"]):
            raise ValueError(f"background {block} changed its authored attitude")
        if background.get("family") != FAMILY or background.get("half") != near["half"] or background.get("side") != near["side"] or background.get("speed_band") != near["speed_band"]:
            raise ValueError(f"background {block} factor labels do not match its cases")

    physical_hashes = [str(background["physical_background_sha256"]) for background in backgrounds]
    if len(set(physical_hashes)) != 16:
        raise ValueError("physical matched normalizations are not unique across backgrounds")
    if set(physical_hashes) & set().union(*source_physical_hashes.values()):
        raise ValueError("a new physical matched normalization overlaps a prior source")

    coverage: Counter[tuple[str, str, str]] = Counter(
        (str(row["half"]), str(row["side"]), str(row["speed_band"])) for row in backgrounds
    )
    if len(coverage) != 8 or set(coverage.values()) != {2}:
        raise ValueError(f"background coverage is not exactly two per half/side/speed cell: {coverage}")
    shifts_by_cell: dict[tuple[str, str, str], Counter[str]] = defaultdict(Counter)
    for background in backgrounds:
        cell = (str(background["half"]), str(background["side"]), str(background["speed_band"]))
        shifts_by_cell[cell][str(background.get("generator_shift"))] += 1
    if any(counts != Counter({"nominal": 1, "shifted": 1}) for counts in shifts_by_cell.values()):
        raise ValueError("each half/side/speed cell must contain one nominal and one shifted source")
    block_counts = {block: len(cases) for block, cases in sorted(block_rows.items())}
    if set(block_counts.values()) != {2}:
        raise ValueError("background case counts differ from two")

    origin_exclusions = _origin_comparison_rows(selected, source_origin_rows)
    for name, report in origin_exclusions.items():
        if report["either_match_cases"] != 0:
            raise ValueError(f"new origin signatures overlap {name}")

    old_normalization_exclusions = {
        name: {
            "source_case_count": len(source_origin_rows[name]),
            "source_unique_physical_normalization_count": len(source_physical_hashes[name]),
            "matching_new_backgrounds": 0,
        }
        for name in source_physical_hashes
    }
    return {
        "selected_origins": selected,
        "origin_exclusions": origin_exclusions,
        "block_counts": block_counts,
        "coverage": {
            f"{half}/{side}/{band}": coverage[(half, side, band)]
            for half in HALVES for side in SIDES for band in SPEED_BANDS
        },
        "old_normalization_exclusions": old_normalization_exclusions,
    }


def _prepare(evidence: Path) -> dict[str, Any]:
    evidence = evidence.resolve(strict=True)
    live = roster._prepare(evidence)
    inventory = live["inventory"]
    prior_origin_sources, prior_scenarios, prior_hashes, prior_provenance = _load_old_sources(evidence, inventory)
    old_physical_hashes = _old_physical_hashes(prior_scenarios)

    candidates_by_seed: dict[int, list[dict[str, Any]]] = {}
    for seed in BACKGROUND_SEEDS:
        candidates_by_seed[seed] = _source_candidates(inventory, seed)

    historical_manifest = live["manifest"]["historical_inventory"]
    backgrounds: list[dict[str, Any]] = []
    cases: list[dict[str, Any]] = []
    scenario_files: dict[str, bytes] = {}
    scenario_objects: dict[str, dict[str, Any]] = {}
    used_physical_hashes: set[str] = set()

    for spec in _block_specs():
        seed = int(spec["seed"])
        candidate, candidate_index, physical_sha = _candidate_for_background(
            candidates_by_seed[seed],
            spec=spec,
            old_physical_hashes=old_physical_hashes,
            used_physical_hashes=used_physical_hashes,
        )
        used_physical_hashes.add(physical_sha)
        source_scenario = deepcopy(candidate["scenario_object"])
        source_sha = sha256_bytes(json_bytes(source_scenario))
        scenario = deepcopy(source_scenario)
        scenario["metadata"].update({
            "scenario_generation": SCHEMA,
            "entry_away_roster_schema": SCHEMA,
            "entry_away_background_id": spec["block"],
            "entry_away_generation_seed": str(seed),
            "entry_away_source_candidate_id": candidate["id"],
            "entry_away_generator_shift": spec["generator_shift"],
            "origin_group": spec["block"],
            "origin_split": spec["half"],
        })
        scenario["tags"] = sorted(set(scenario.get("tags", [])) | {"entry_away"})

        target = next(pad for pad in scenario["world"]["landing_pads"] if pad.get("id") == TARGET_PAD_ID)
        target_x_mm = int(round(float(target["center_x_m"]) * 1_000))
        near_mm = mixed._uniform_int(seed, f"entry-away/{spec['block']}/distance/near", *DISTANCE_SUPPORT_MM["near"])
        far_mm = mixed._uniform_int(seed, f"entry-away/{spec['block']}/distance/far", *DISTANCE_SUPPORT_MM["far"])
        speed_mmps = mixed._uniform_int(seed, f"entry-away/{spec['block']}/speed", *SPEED_SUPPORT_MMPS[spec["speed_band"]])
        target_sign = 1 if spec["side"] == "east" else -1
        source_origin = roster._scenario_origin(source_scenario, FAMILY)
        block_cases: list[dict[str, Any]] = []

        for distance, distance_mm in (("near", near_mm), ("far", far_mm)):
            case_id = f"{spec['block']}-{distance}"
            case_scenario = deepcopy(scenario)
            case_scenario["id"] = case_id
            case_scenario["name"] = f"Descending away {spec['half']} {spec['side']} {spec['speed_band']} {distance} {spec['replicate']}"
            target_delta_mm = target_sign * distance_mm
            case_scenario["initial_state"]["position_m"]["x"] = round((target_x_mm - target_delta_mm) / 1_000, 3)
            vx_sign = -target_sign
            case_scenario["initial_state"]["velocity_mps"]["x"] = round(vx_sign * speed_mmps / 1_000, 3)
            raw = json_bytes(case_scenario)
            origin = roster._scenario_origin(case_scenario, FAMILY)
            if int(round(origin["target_delta_x_m"] * 1_000)) != target_delta_mm:
                raise ValueError(f"target side/distance sign mismatch for {case_id}")
            if int(round(abs(origin["vx_mps"]) * 1_000)) != speed_mmps:
                raise ValueError(f"absolute speed mismatch for {case_id}")
            if origin["target_delta_x_m"] * origin["vx_mps"] >= 0:
                raise ValueError(f"generated scenario is not moving away: {case_id}")

            relative = f"scenarios/{case_id}.json"
            digest = sha256_bytes(raw)
            row = {
                "id": case_id,
                "family": FAMILY,
                "block": str(spec["block"]),
                "half": str(spec["half"]),
                "distance": distance,
                "motion": "away",
                "side": str(spec["side"]),
                "speed_band": str(spec["speed_band"]),
                "scenario": relative,
                "sha256": digest,
            }
            cases.append(row)
            block_cases.append({"row": row, "scenario": case_scenario, "origin": origin})
            scenario_files[relative] = raw
            scenario_objects[relative] = case_scenario

        if len(block_cases) != 2:
            raise ValueError(f"background {spec['block']} did not produce exactly two siblings")
        matched_sha = sha256_bytes(json_bytes(crossed._normalize_matched_scenario(scenario)))
        physical_sha = sha256_bytes(json_bytes(_normalize_physical_scenario(scenario)))
        backgrounds.append({
            "block": spec["block"],
            "family": FAMILY,
            "half": spec["half"],
            "side": spec["side"],
            "speed_band": spec["speed_band"],
            "replicate": spec["replicate"],
            "generation_seed": seed,
            "generator_shift": spec["generator_shift"],
            "candidate_index": candidate_index,
            "source_candidate_id": candidate["id"],
            "source_candidate_sha256": candidate["sha256"],
            "source_candidate_scenario_sha256": source_sha,
            "near_distance_m": near_mm / 1_000,
            "far_distance_m": far_mm / 1_000,
            "speed_abs_mps": speed_mmps / 1_000,
            "authored_attitude_rad": float(source_scenario["initial_state"]["attitude_rad"]),
            "matched_background_sha256": matched_sha,
            "physical_background_sha256": physical_sha,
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
        })

    source_origin_rows: dict[str, list[dict[str, Any]]] = {}
    for name, rows in prior_origin_sources.items():
        source_origin_rows[name] = rows
    source_physical_hashes = _old_physical_hashes(prior_scenarios)

    root = Path(__file__).resolve(strict=True).parents[2]
    generator_path = Path(__file__).resolve(strict=True)
    generator_hash = sha256_bytes(generator_path.read_bytes())
    live_generator_path = Path(roster.__file__).resolve(strict=True)
    draws_path = Path(mixed.__file__).resolve(strict=True)
    crossed_generator_path = Path(crossed.__file__).resolve(strict=True)
    validation = _validate_case_payloads(
        {"cases": cases, "backgrounds": backgrounds, "declared_seeds": list(BACKGROUND_SEEDS)},
        scenario_objects,
        historical_inventory=historical_manifest,
        source_origin_rows=source_origin_rows,
        source_physical_hashes=source_physical_hashes,
    )
    input_hashes = [
        {"path": live_generator_path.relative_to(root).as_posix(), "sha256": sha256_bytes(live_generator_path.read_bytes())},
        {"path": draws_path.relative_to(root).as_posix(), "sha256": sha256_bytes(draws_path.read_bytes())},
        {"path": crossed_generator_path.relative_to(root).as_posix(), "sha256": sha256_bytes(crossed_generator_path.read_bytes())},
        *prior_hashes,
        *[
            {"path": source["manifest"], "sha256": source["manifest_sha256"]}
            for source in historical_manifest["sources"]
            if source.get("manifest") and source.get("manifest_sha256")
        ],
    ]
    manifest = {
        "schema": SCHEMA,
        "generator": {"path": GENERATOR_RELATIVE, "sha256": generator_hash},
        "source_generators": [
            {"path": live_generator_path.relative_to(root).as_posix(), "sha256": sha256_bytes(live_generator_path.read_bytes()), "schema": roster.SCHEMA, "seed_sampler": mixed.SAMPLER},
            {"path": draws_path.relative_to(root).as_posix(), "sha256": sha256_bytes(draws_path.read_bytes()), "schema": mixed.SCHEMA, "seed_sampler": mixed.SAMPLER},
            {"path": crossed_generator_path.relative_to(root).as_posix(), "sha256": sha256_bytes(crossed_generator_path.read_bytes()), "schema": crossed.SCHEMA},
        ],
        "declared_seeds": list(BACKGROUND_SEEDS),
        "physics_hz": PHYSICS_HZ,
        "controller_hz": CONTROLLER_HZ,
        "design": {
            "outcome_blind": True,
            "create_only": True,
            "case_count": 32,
            "background_count": 16,
            "family": FAMILY,
            "halves": list(HALVES),
            "backgrounds_per_half_side_speed_cell": 2,
            "distance_factor_m": {name: [value / 1_000 for value in limits] for name, limits in DISTANCE_SUPPORT_MM.items()},
            "motion_factor": "away for both near and far siblings",
            "target_side_factor": {"east": "positive target center minus initial x", "west": "negative target center minus initial x"},
            "speed_band_factor_mps": {name: [value / 1_000 for value in limits] for name, limits in SPEED_SUPPORT_MMPS.items()},
            "matched_siblings": "same scenario except ID, name, initial_state.position_m.x; share the same away velocity; authored attitude and every other input are preserved",
            "backgrounds": "fresh deterministic live_handoff_roster descending parents, with one nominal and one shifted source per half/side/speed cell",
            "normalization": "physical background normalization removes id, name, description, tags, metadata, initial_state.position_m.x, and initial_state.velocity_mps.x; matched normalization follows entry_crossed_roster._normalize_matched_scenario",
            "authored_attitude": "preserved exactly from each selected descending source scenario",
            "origin_twin_rule": "selected direct and reflected 1 mm / 1 microradian signatures are unique against the historical 500, prior 80+24+84, and prior crossed 64",
        },
        "historical_inventory": {
            "evidence_root": str(evidence),
            "source_references": historical_manifest["source_references"],
            "unique_scenario_count": historical_manifest["unique_scenario_count"],
            "deduplicated_reference_count": historical_manifest["deduplicated_reference_count"],
            "family_counts": historical_manifest["family_counts"],
            "sources": historical_manifest["sources"],
            "families": historical_manifest["families"],
            "scenario_input_hashes": [
                {"cohort": row["cohort"], "family": row["family"], "id": row["id"], "path": row["path"], "sha256": row["sha256"]}
                for row in inventory["rows"]
            ],
            "scenario_input_hashes_sha256": sha256_bytes(json_bytes([
                {"cohort": row["cohort"], "family": row["family"], "id": row["id"], "path": row["path"], "sha256": row["sha256"]}
                for row in inventory["rows"]
            ])),
        },
        "previous_origin_sources": prior_provenance,
        "input_hashes": input_hashes,
        "origin_exclusion": {"path": "origin-exclusion.json", "sha256": "pending"},
        "backgrounds": backgrounds,
        "coverage": {
            "backgrounds_per_half_side_speed_cell": validation["coverage"],
            "generator_shift_counts_by_half": {
                half: {
                    shift: sum(1 for row in backgrounds if row["half"] == half and row["generator_shift"] == shift)
                    for shift in ("nominal", "shifted")
                }
                for half in HALVES
            },
            "cases_per_background": 2,
        },
        "origin_exclusions": validation["origin_exclusions"],
        "matched_normalization_exclusions": validation["old_normalization_exclusions"],
        "cases": cases,
    }
    receipt = {
        "schema": "entry-away-origin-exclusion-v1",
        "method": {
            "signature": "target-relative displacement, clearance, horizontal/vertical velocity, pad separation, cargo, and fuel quantized to 1 mm / 1 g; attitude and angular rate quantized to 1 microradian",
            "reflection": "negate target-relative horizontal displacement, vx, attitude, angular rate, and signed pad separation; preserve all other origin values",
            "comparison": "compare each selected case and its horizontal reflection against the historical inventory and prior live-handoff, settled-centering, entry-approach, and crossed starts",
            "matched_normalization": "remove id, name, initial_state.position_m.x, and initial_state.velocity_mps.x per the maintained crossed roster helper; also compare a physical-only normalization with labels and metadata removed",
        },
        "sources": {
            name: {
                "case_count": len(rows),
                "origin_comparison": validation["origin_exclusions"][name],
                "physical_matched_normalization_count": len(source_physical_hashes[name]),
                "matching_new_backgrounds": 0,
            }
            for name, rows in prior_origin_sources.items()
        },
        "selected_count": len(cases),
        "selected_direct_or_reflected_twins": 0,
        "selected_cases": [
            {
                "id": row["id"],
                "family": row["family"],
                "block": row["block"],
                "origin_signature_mm_urad": item["origin_signature_mm_urad"],
                "reflected_origin_signature_mm_urad": item["reflected_origin_signature_mm_urad"],
            }
            for row, item in zip(cases, validation["selected_origins"], strict=True)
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
        "historical_inventory": historical_manifest,
        "validation": validation,
        "generator_sha256": generator_hash,
    }


def _read_scenarios(output: Path, manifest: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    scenarios: dict[str, dict[str, Any]] = {}
    for row in manifest.get("cases", []):
        path = safe_join(output, row.get("scenario"), "written away scenario")
        raw, scenario = read_json(path)
        if sha256_bytes(raw) != row.get("sha256") or scenario.get("id") != row.get("id"):
            raise ValueError(f"written away scenario hash or ID mismatch: {row.get('id')}")
        scenarios[str(row["scenario"])] = scenario
    return scenarios


def _verify_material(output: Path, prepared: Mapping[str, Any]) -> tuple[dict[str, Any], bytes, dict[str, Any]]:
    manifest_raw, manifest = read_json(output / "manifest.json")
    receipt_raw, receipt = read_json(output / "origin-exclusion.json")
    if manifest != prepared["manifest"] or receipt != prepared["receipt"]:
        raise ValueError("written away manifest or origin receipt differs from the prepared roster")
    if manifest.get("schema") != SCHEMA or manifest.get("physics_hz") != PHYSICS_HZ or manifest.get("controller_hz") != CONTROLLER_HZ:
        raise ValueError("written away manifest schema or cadence contract changed")
    if manifest.get("generator", {}).get("sha256") != prepared["generator_sha256"]:
        raise ValueError("manifest.generator.sha256 does not match the generator source")
    if sha256_bytes(receipt_raw) != manifest["origin_exclusion"].get("sha256"):
        raise ValueError("written away origin exclusion hash mismatch")
    if receipt.get("selected_direct_or_reflected_twins") != 0:
        raise ValueError("written away origin receipt reports direct/reflected twins")

    scenario_objects = _read_scenarios(output, manifest)
    validation = _validate_case_payloads(
        manifest,
        scenario_objects,
        historical_inventory=prepared["historical_inventory"],
        source_origin_rows=prepared["source_origin_rows"],
        source_physical_hashes=prepared["source_physical_hashes"],
    )
    if validation["origin_exclusions"] != manifest["origin_exclusions"]:
        raise ValueError("written away origin exclusions differ from recomputed readback")
    if validation["block_counts"] != {key: 2 for key in sorted(row["block"] for row in manifest["backgrounds"])}:
        raise ValueError("written away backgrounds do not each contain exactly two cases")

    case_hashes = [
        {"id": row["id"], "scenario": row["scenario"], "sha256": row["sha256"]}
        for row in manifest["cases"]
    ]
    readback = {
        "schema": "entry-away-readback-v1",
        "status": "verified",
        "manifest_sha256": sha256_bytes(manifest_raw),
        "origin_exclusion_sha256": sha256_bytes(receipt_raw),
        "case_count": 32,
        "background_count": 16,
        "block_counts": validation["block_counts"],
        "family_counts": {FAMILY: 32},
        "half_side_speed_background_counts": validation["coverage"],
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


def _verify_seal(output: Path, readback: Mapping[str, Any], readback_raw: bytes) -> dict[str, Any]:
    seal_raw, seal = read_json(output / "input-seal.json")
    if seal.get("schema") != "entry-away-input-seal-v1" or seal.get("case_count") != 32:
        raise ValueError("written away input seal has an unexpected schema or count")
    expected_rows = readback.get("case_hashes")
    if seal.get("case_hashes") != expected_rows:
        raise ValueError("written away seal case hashes differ from validated readback")
    for name, raw in (("manifest", (output / "manifest.json").read_bytes()),
                      ("origin_exclusion", (output / "origin-exclusion.json").read_bytes()),
                      ("readback", readback_raw)):
        ref = seal.get(name, {})
        if ref.get("path") != f"{name.replace('_', '-')}.json" or ref.get("sha256") != sha256_bytes(raw):
            raise ValueError(f"written away seal {name} reference/hash mismatch")
    if sha256_bytes((output / "readback.json").read_bytes()) != sha256_bytes(readback_raw):
        raise ValueError("written away readback changed after sealing")
    return {"input_seal_sha256": sha256_bytes(seal_raw), "case_count": seal["case_count"]}


def generate(evidence: Path, output: Path) -> dict[str, Any]:
    prepared = _prepare(evidence)
    output = output.expanduser().absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"create-only output path already exists: {output}")
    output.mkdir(parents=True, exist_ok=False)
    (output / "scenarios").mkdir()
    for relative, data in sorted(prepared["scenario_files"].items()):
        write_new(output / relative, data)
    write_new(output / "manifest.json", prepared["manifest_bytes"])
    write_new(output / "origin-exclusion.json", prepared["receipt_bytes"])

    # Full on-disk validation precedes readback and the final seal declaration.
    readback, readback_raw, validation = _verify_material(output, prepared)
    write_new(output / "readback.json", readback_raw)
    case_hashes = readback["case_hashes"]
    seal = {
        "schema": "entry-away-input-seal-v1",
        "case_count": len(case_hashes),
        "case_hashes": case_hashes,
        "manifest": {"path": "manifest.json", "sha256": sha256_bytes((output / "manifest.json").read_bytes())},
        "origin_exclusion": {"path": "origin-exclusion.json", "sha256": sha256_bytes((output / "origin-exclusion.json").read_bytes())},
        "readback": {"path": "readback.json", "sha256": sha256_bytes(readback_raw)},
    }
    write_new(output / "input-seal.json", json_bytes(seal))
    seal_summary = _verify_seal(output, readback, readback_raw)
    return {
        "output": str(output),
        "schema": SCHEMA,
        "case_count": 32,
        "background_count": 16,
        "manifest_sha256": sha256_bytes((output / "manifest.json").read_bytes()),
        "input_seal_sha256": seal_summary["input_seal_sha256"],
        "all_direct_and_reflected_origin_twins": readback["all_direct_and_reflected_origin_twins"],
        "backgrounds_per_half_side_speed_cell": readback["half_side_speed_background_counts"],
        "origin_exclusions": validation["origin_exclusions"],
        "matched_scenario_normalizations": readback["matched_scenario_normalizations"],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True, help="powered-descent-lab evidence repository root")
    parser.add_argument("--output", type=Path, required=True, help="new output directory; writes are create-only")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    print(json.dumps(generate(args.evidence, args.output), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (FileExistsError, OSError, ValueError, KeyError, TypeError, AssertionError) as exc:
        print(f"entry-away roster generation failed: {exc}", file=sys.stderr)
        raise SystemExit(2)
