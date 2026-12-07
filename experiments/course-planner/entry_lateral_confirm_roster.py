"""Create a sealed, outcome-blind held-out Lunar Lander lateral roster."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

import entry_away_roster as away
import entry_crossed_roster as crossed
import entry_lateral_roster as screen
import live_handoff_roster as roster
import mixed_motion_draws as mixed

SCHEMA = "entry-lateral-confirm-roster-v1"
GENERATOR_RELATIVE = "experiments/course-planner/entry_lateral_confirm_roster.py"
SCREEN_RELATIVE = Path("outputs/course-planner/entry-lateral.9V4KO1JL/roster")
FAMILIES = screen.FAMILIES
HALVES = screen.HALVES
SIDES = screen.SIDES
SPEED_BANDS = screen.SPEED_BANDS
DISTANCES = screen.DISTANCES
MOTIONS = screen.MOTIONS
DISTANCE_SUPPORT_MM = screen.DISTANCE_SUPPORT_MM
SPEED_SUPPORT_MMPS = screen.SPEED_SUPPORT_MMPS
BACKGROUND_SEEDS = tuple(range(20261253, 20261269))
PHYSICS_HZ = screen.PHYSICS_HZ
CONTROLLER_HZ = screen.CONTROLLER_HZ
CASE_FIELDS = screen.CASE_FIELDS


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


def _block_specs() -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for index, (family, half, side, band) in enumerate(
        (family, half, side, band)
        for family in FAMILIES
        for half in HALVES
        for side in SIDES
        for band in SPEED_BANDS
    ):
        specs.append(
            {
                "block": f"entry-lateral-confirm-{family}-{half}-{side}-{band}",
                "family": family,
                "half": half,
                "side": side,
                "speed_band": band,
                "seed": BACKGROUND_SEEDS[index],
                "generator_shift": crossed._block_source_shift(half, side, band),
            }
        )
    if len(specs) != len(BACKGROUND_SEEDS):
        raise ValueError(
            "predeclared held-out background seed count differs from the design"
        )
    return specs


def _hash_source_inputs(
    evidence: Path,
    screen_manifest: Mapping[str, Any],
    screen_root: Path,
) -> list[dict[str, str]]:
    """Rehash the screen's sealed source chain and retain each source root."""
    course_root = Path(screen.__file__).resolve(strict=True).parents[2]
    inputs: dict[tuple[str, str], str] = {}

    def add(
        root_name: str, root: Path, relative: object, expected: object, label: str
    ) -> None:
        path_text = str(relative)
        path = away.safe_join(root, path_text, label)
        actual = sha256_bytes(path.read_bytes())
        if actual != expected:
            raise ValueError(f"sealed predecessor input hash mismatch: {path_text}")
        inputs[(root_name, path_text)] = actual

    for item in screen_manifest.get("input_hashes", []):
        relative = str(item.get("path", ""))
        if relative.startswith("experiments/course-planner/"):
            add(
                "course_planner_repo",
                course_root,
                relative,
                item.get("sha256"),
                "screen source input",
            )
        else:
            add(
                "evidence_repo",
                evidence,
                relative,
                item.get("sha256"),
                "screen source input",
            )

    inventory_rows = screen_manifest.get("historical_inventory", {}).get(
        "scenario_input_hashes", []
    )
    if not isinstance(inventory_rows, list) or len(inventory_rows) != 500:
        raise ValueError(
            "screen historical inventory must seal exactly 500 source scenarios"
        )
    for item in inventory_rows:
        add(
            "evidence_repo",
            evidence,
            item.get("path"),
            item.get("sha256"),
            "historical source scenario",
        )

    artifact_rows = (
        (screen_root / "input-seal.json", "input-seal.json"),
        (screen_root / "manifest.json", "manifest.json"),
        (screen_root / "origin-exclusion.json", "origin-exclusion.json"),
        (screen_root / "readback.json", "readback.json"),
    )
    for path, relative in artifact_rows:
        inputs[
            (
                "evidence_repo",
                (
                    Path("outputs/course-planner/entry-lateral.9V4KO1JL/roster")
                    / relative
                ).as_posix(),
            )
        ] = sha256_bytes(path.read_bytes())
    for row in screen_manifest.get("cases", []):
        relative = (SCREEN_RELATIVE / str(row["scenario"])).as_posix()
        add(
            "evidence_repo",
            evidence,
            relative,
            row.get("sha256"),
            "screen case scenario",
        )

    return [
        {"root": root_name, "path": path, "sha256": digest}
        for (root_name, path), digest in sorted(inputs.items())
    ]


def _load_screen(evidence: Path) -> dict[str, Any]:
    """Read back the frozen screen roster through its own verifier."""
    evidence = evidence.resolve(strict=True)
    prepared = screen._prepare(evidence)
    root = evidence / SCREEN_RELATIVE
    readback, readback_raw, _validation = screen._verify_material(root, prepared)
    stored_raw, stored = _read_json(root / "readback.json")
    if stored != readback or stored_raw != readback_raw:
        raise ValueError(
            "development lateral readback differs from fresh disk verification"
        )
    screen_seal = screen._verify_seal(root, readback_raw)
    if screen_seal.get("case_count") != 48:
        raise ValueError("development lateral input seal has an unexpected case count")
    screen_manifest = prepared["manifest"]
    source_inputs = _hash_source_inputs(evidence, screen_manifest, root)

    source_origin_rows = {
        name: [dict(row) for row in rows]
        for name, rows in prepared["source_origin_rows"].items()
    }
    dev_origins = prepared["validation"]["selected_origins"]
    source_origin_rows["development_entry_lateral_48"] = [
        {
            "id": row["id"],
            "signature": tuple(row["signature"]),
            "mirror": tuple(row["mirror"]),
        }
        for row in dev_origins
    ]
    if len(source_origin_rows["development_entry_lateral_48"]) != 48:
        raise ValueError(
            "development lateral roster does not provide 48 sealed origins"
        )

    scenarios_by_name = prepared["scenario_objects"]
    dev_rows = screen_manifest["cases"]
    dev_scenarios = [scenarios_by_name[str(row["scenario"])] for row in dev_rows]
    dev_physical_hashes = {
        sha256_bytes(json_bytes(away._normalize_physical_scenario(scenario)))
        for scenario in dev_scenarios
    }
    dev_matched_hashes = {
        sha256_bytes(json_bytes(crossed._normalize_matched_scenario(scenario)))
        for scenario in dev_scenarios
    }
    if len(dev_physical_hashes) != 16 or len(dev_matched_hashes) != 16:
        raise ValueError(
            "development lateral cases do not encode exactly 16 matched backgrounds"
        )

    source_physical_hashes = {
        name: set(values) for name, values in prepared["source_physical_hashes"].items()
    }
    source_physical_hashes["development_entry_lateral_48"] = dev_physical_hashes
    return {
        "prepared": prepared,
        "root": root,
        "readback": readback,
        "readback_raw": readback_raw,
        "screen_seal_sha256": screen_seal["input_seal_sha256"],
        "screen_manifest_sha256": sha256_bytes((root / "manifest.json").read_bytes()),
        "screen_receipt_sha256": sha256_bytes(
            (root / "origin-exclusion.json").read_bytes()
        ),
        "screen_source_inputs": source_inputs,
        "screen_manifest": screen_manifest,
        "source_origin_rows": source_origin_rows,
        "source_physical_hashes": source_physical_hashes,
        "development_matched_hashes": dev_matched_hashes,
        "development_scenario_count": len(dev_scenarios),
    }


def _make_confirm_background(
    spec: Mapping[str, Any], candidate: Mapping[str, Any], inventory: Mapping[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    background, siblings = screen._make_background(spec, candidate, inventory)
    confirm_cases: list[dict[str, Any]] = []
    for item in siblings:
        row = dict(item["row"])
        scenario = deepcopy(item["scenario"])
        case_id = str(row["id"]).replace("entry-lateral-", "entry-lateral-confirm-", 1)
        scenario["id"] = case_id
        scenario["name"] = f"Held-out {scenario['name']}"
        metadata = scenario.setdefault("metadata", {})
        for key in tuple(metadata):
            if key.startswith("entry_lateral_"):
                metadata.pop(key)
        metadata.update(
            {
                "scenario_generation": SCHEMA,
                "entry_lateral_confirm_roster_schema": SCHEMA,
                "entry_lateral_confirm_background_id": str(spec["block"]),
                "entry_lateral_confirm_generation_seed": str(spec["seed"]),
                "entry_lateral_confirm_source_candidate_id": str(candidate["id"]),
                "entry_lateral_confirm_generator_shift": str(spec["generator_shift"]),
                "origin_group": str(spec["block"]),
                "origin_split": str(spec["half"]),
            }
        )
        scenario["tags"] = sorted(
            set(scenario.get("tags", [])) | {"entry_lateral_confirm"}
        )
        relative = f"scenarios/{case_id}.json"
        row.update(
            {
                "id": case_id,
                "scenario": relative,
                "sha256": sha256_bytes(json_bytes(scenario)),
            }
        )
        family = str(row["family"])
        confirm_cases.append(
            {
                "row": row,
                "scenario": scenario,
                "origin": roster._scenario_origin(scenario, family),
                "signature": roster._origin_signature(scenario, family),
                "mirror": roster._origin_signature(scenario, family, mirror=True),
            }
        )
    if len(confirm_cases) != (4 if spec["family"] == "apex" else 2):
        raise ValueError(
            f"held-out background {spec['block']} has the wrong sibling count"
        )
    background["matched_background_sha256"] = sha256_bytes(
        json_bytes(crossed._normalize_matched_scenario(confirm_cases[0]["scenario"]))
    )
    background["physical_background_sha256"] = sha256_bytes(
        json_bytes(away._normalize_physical_scenario(confirm_cases[0]["scenario"]))
    )
    return background, confirm_cases


def _validate(
    manifest: Mapping[str, Any],
    scenarios: Mapping[str, Mapping[str, Any]],
    *,
    historical_inventory: Mapping[str, Any],
    source_origin_rows: Mapping[str, list[dict[str, Any]]],
    source_physical_hashes: Mapping[str, set[str]],
) -> dict[str, Any]:
    """Run the sealed screen validator against the confirm seed schedule."""
    old_seeds = screen.BACKGROUND_SEEDS
    old_specs = screen._block_specs
    screen.BACKGROUND_SEEDS = BACKGROUND_SEEDS
    screen._block_specs = _block_specs
    try:
        return screen._validate_case_payloads(
            manifest,
            scenarios,
            historical_inventory=historical_inventory,
            source_origin_rows=source_origin_rows,
            source_physical_hashes=source_physical_hashes,
        )
    finally:
        screen.BACKGROUND_SEEDS = old_seeds
        screen._block_specs = old_specs


def _prepare(evidence: Path) -> dict[str, Any]:
    evidence = evidence.resolve(strict=True)
    screen_state = _load_screen(evidence)
    screen_prepared = screen_state["prepared"]
    inventory = screen_prepared["historical_inventory"]
    source_origin_rows = screen_state["source_origin_rows"]
    source_physical_hashes = screen_state["source_physical_hashes"]

    backgrounds: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    scenario_files: dict[str, bytes] = {}
    scenario_objects: dict[str, dict[str, Any]] = {}
    candidate_exclusions: list[dict[str, Any]] = []
    used_physical: set[str] = set()
    used_matched: set[str] = set()
    used_origins: set[tuple[int, ...]] = set()

    for spec in _block_specs():
        family = str(spec["family"])
        seed = int(spec["seed"])
        candidates = screen._source_candidates(inventory, family, seed)
        matching = [
            item
            for item in candidates
            if item["family"] == family and item["shift"] == spec["generator_shift"]
        ]
        if len(matching) != roster.CASES_PER_FAMILY_SHIFT:
            raise ValueError(
                f"screen candidate sampler returned an unexpected count for {spec['block']}"
            )
        start = mixed._randbelow(
            seed,
            f"entry-lateral-confirm/{spec['block']}/candidate-index",
            len(matching),
        )
        chosen: tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]] | None = (
            None
        )
        for offset in range(len(matching)):
            candidate_index = (start + offset) % len(matching)
            candidate = matching[candidate_index]
            background, candidate_cases = _make_confirm_background(
                spec, candidate, inventory
            )
            physical_hash = str(background["physical_background_sha256"])
            matched_hash = str(background["matched_background_sha256"])
            reasons: list[str] = []
            physical_overlaps = sorted(
                name
                for name, hashes in source_physical_hashes.items()
                if physical_hash in hashes
            )
            if physical_overlaps:
                reasons.extend(
                    f"physical_background_overlap:{name}" for name in physical_overlaps
                )
            if physical_hash in used_physical:
                reasons.append("physical_background_overlap:new_heldout_roster")
            if matched_hash in screen_state["development_matched_hashes"]:
                reasons.append(
                    "matched_background_overlap:development_entry_lateral_48"
                )
            if matched_hash in used_matched:
                reasons.append("matched_background_overlap:new_heldout_roster")

            origin_comparisons = screen._origin_comparisons(
                candidate_cases, source_origin_rows
            )
            origin_overlaps = sorted(
                name
                for name, report in origin_comparisons.items()
                if report["either_match_cases"]
            )
            if origin_overlaps:
                reasons.extend(
                    f"direct_or_reflected_origin_overlap:{name}"
                    for name in origin_overlaps
                )
            if screen._has_fresh_origin_twin(candidate_cases, used_origins):
                reasons.append("direct_or_reflected_origin_overlap:new_heldout_roster")

            if reasons:
                candidate_exclusions.append(
                    {
                        "block": str(spec["block"]),
                        "generation_seed": seed,
                        "candidate_index": candidate_index,
                        "candidate_id": str(candidate["id"]),
                        "physical_background_sha256": physical_hash,
                        "matched_background_sha256": matched_hash,
                        "reasons": reasons,
                        "origin_overlap_source_cases": {
                            name: origin_comparisons[name]["either_match_cases"]
                            for name in origin_overlaps
                        },
                    }
                )
                continue
            chosen = (background, candidate_cases, candidate)
            break

        if chosen is None:
            raise ValueError(
                f"no admissible outcome-blind background candidate for {spec['block']}"
            )
        background, selected_cases, _candidate = chosen
        backgrounds.append(background)
        used_physical.add(str(background["physical_background_sha256"]))
        used_matched.add(str(background["matched_background_sha256"]))
        for item in selected_cases:
            used_origins.update((tuple(item["signature"]), tuple(item["mirror"])))
            row = item["row"]
            rows.append(row)
            scenario_files[str(row["scenario"])] = json_bytes(item["scenario"])
            scenario_objects[str(row["scenario"])] = item["scenario"]

    if len({row["id"] for row in rows}) != 48:
        raise ValueError("held-out lateral roster has duplicate case IDs")
    background_counts = Counter(str(row["family"]) for row in backgrounds)
    if background_counts != Counter({"apex": 8, "descending": 8}):
        raise ValueError(
            f"held-out family background counts differ: {background_counts}"
        )

    validation_seed_view = {
        "cases": rows,
        "backgrounds": backgrounds,
        "declared_seeds": list(BACKGROUND_SEEDS),
    }
    validation = _validate(
        validation_seed_view,
        scenario_objects,
        historical_inventory=inventory,
        source_origin_rows=source_origin_rows,
        source_physical_hashes=source_physical_hashes,
    )
    if len(used_matched) != 16:
        raise ValueError(
            "held-out matched normalizations are not unique across backgrounds"
        )
    if used_matched & screen_state["development_matched_hashes"]:
        raise ValueError("held-out matched backgrounds overlap the development roster")

    input_hashes = screen_state["screen_source_inputs"]
    generator_path = Path(__file__).resolve(strict=True)
    screen_generator_path = Path(screen.__file__).resolve(strict=True)
    source_generators = [
        {
            "path": GENERATOR_RELATIVE,
            "sha256": sha256_bytes(generator_path.read_bytes()),
            "schema": SCHEMA,
        },
        {
            "path": screen.GENERATOR_RELATIVE,
            "sha256": sha256_bytes(screen_generator_path.read_bytes()),
            "schema": screen.SCHEMA,
        },
        *screen_state["screen_manifest"].get("source_generators", []),
    ]
    source_generators = [
        dict(item)
        for index, item in enumerate(source_generators)
        if (str(item["path"]), str(item["sha256"]))
        not in {
            (str(old["path"]), str(old["sha256"])) for old in source_generators[:index]
        }
    ]
    generator_hash = sha256_bytes(generator_path.read_bytes())
    prior_counts = {name: len(items) for name, items in source_origin_rows.items()}
    expected_counts = {
        "historical_inventory": 500,
        "previous_live_handoff_80": 80,
        "previous_settled_centering_24": 24,
        "previous_entry_approach_84": 84,
        "previous_entry_crossed_64": 64,
        "previous_entry_away_32": 32,
        "development_entry_lateral_48": 48,
    }
    if prior_counts != expected_counts:
        raise ValueError(f"sealed prior origin source counts differ: {prior_counts}")

    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "generator": {"path": GENERATOR_RELATIVE, "sha256": generator_hash},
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
            "background_factors": "one background for each family x half A/B x target side east/west x absolute vx band low/high",
            "apex_cells": "near/far x toward/away; near 110-125 m, far 145-158 m; absolute vx is fixed across four siblings",
            "descending_cells": "near/far x toward; near 15-30 m, far 50-65 m; signed vx is fixed across two siblings",
            "distance_support_m": {
                family: {
                    name: [value / 1_000 for value in limits]
                    for name, limits in bands.items()
                }
                for family, bands in DISTANCE_SUPPORT_MM.items()
            },
            "speed_band_support_mps": {
                name: [value / 1_000 for value in limits]
                for name, limits in SPEED_SUPPORT_MMPS.items()
            },
            "matched_siblings": "same scenario except ID, name, initial x and initial vx; preserves same-envelope screen factors",
            "background_parents": "fresh same-family candidates from the sealed screen source sampler under 16 disjoint predeclared seeds",
            "seed_independence": {
                "development": [20261237, 20261252],
                "held_out": [20261253, 20261268],
            },
            "origin_twin_rule": "exclude direct and reflected origins against all six sealed prior inventories and all 48 development cases",
            "normalization_rule": "exclude physical normalization overlap against all six prior inventories and the 48 development cases; also require unique matched normalizations across held-out backgrounds and exact disjointness from development matched backgrounds",
        },
        "historical_inventory": screen_state["screen_manifest"]["historical_inventory"],
        "previous_origin_sources": screen_state["screen_manifest"][
            "previous_origin_sources"
        ],
        "development_predecessor": {
            "roster": SCREEN_RELATIVE.as_posix(),
            "generator": screen_state["screen_manifest"]["generator"],
            "manifest_sha256": screen_state["screen_manifest_sha256"],
            "input_seal_sha256": screen_state["screen_seal_sha256"],
            "origin_exclusion_sha256": screen_state["screen_receipt_sha256"],
            "readback_sha256": sha256_bytes(screen_state["readback_raw"]),
            "case_count": 48,
            "background_count": 16,
            "case_hashes": screen_state["readback"]["case_hashes"],
        },
        "input_hashes": input_hashes,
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
        "prior_origin_source_counts": prior_counts,
        "candidate_exclusions": candidate_exclusions,
        "origin_exclusions": validation["origin_exclusions"],
        "matched_normalization_exclusions": validation["old_normalization_exclusions"],
        "cases": rows,
    }
    receipt = {
        "schema": "entry-lateral-confirm-origin-exclusion-v1",
        "method": {
            "signature": "same 1 mm / 1 microradian origin signature and horizontal reflection as the sealed lateral screen",
            "comparison": "selected cases and reflections are checked against the six prior inventories and all 48 development cases",
            "background_normalization": "physical background hashes remove labels, metadata, initial x and vx; matched hashes remove only ID/name and initial x/vx",
        },
        "sources": {
            name: {
                "case_count": len(source_origin_rows[name]),
                "origin_comparison": validation["origin_exclusions"][name],
                "physical_normalization_count": len(source_physical_hashes[name]),
                "matching_new_physical_backgrounds": validation[
                    "old_normalization_exclusions"
                ][name]["matching_new_backgrounds"],
                "matching_new_matched_backgrounds": 0,
                "matched_disjointness_basis": "matched equality implies equality after the broader physical normalization; physical overlap count is zero",
            }
            for name in source_origin_rows
        },
        "candidate_exclusions": candidate_exclusions,
        "selected_count": len(rows),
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
        "historical_inventory": inventory,
        "validation": validation,
        "generator_sha256": generator_hash,
        "screen_state": screen_state,
    }


def _verify_material(
    output: Path, prepared: Mapping[str, Any]
) -> tuple[dict[str, Any], bytes]:
    manifest_raw, manifest = _read_json(output / "manifest.json")
    receipt_raw, receipt = _read_json(output / "origin-exclusion.json")
    if manifest != prepared["manifest"] or receipt != prepared["receipt"]:
        raise ValueError(
            "held-out manifest or origin receipt differs from deterministic preflight"
        )
    if sha256_bytes(receipt_raw) != manifest.get("origin_exclusion", {}).get("sha256"):
        raise ValueError("held-out origin exclusion hash mismatch")
    if receipt.get("selected_direct_or_reflected_twins") != 0:
        raise ValueError(
            "held-out origin receipt reports direct/reflected origin twins"
        )

    scenario_objects: dict[str, dict[str, Any]] = {}
    for row in manifest.get("cases", []):
        path = away.safe_join(output, row.get("scenario"), "held-out scenario")
        raw, scenario = _read_json(path)
        if sha256_bytes(raw) != row.get("sha256") or scenario.get("id") != row.get(
            "id"
        ):
            raise ValueError(f"held-out scenario bytes or ID mismatch: {row.get('id')}")
        scenario_objects[str(row["scenario"])] = scenario

    validation = _validate(
        manifest,
        scenario_objects,
        historical_inventory=prepared["historical_inventory"],
        source_origin_rows=prepared["source_origin_rows"],
        source_physical_hashes=prepared["source_physical_hashes"],
    )
    if validation["origin_exclusions"] != manifest.get("origin_exclusions"):
        raise ValueError("held-out origin exclusions differ from disk readback")
    if validation["old_normalization_exclusions"] != manifest.get(
        "matched_normalization_exclusions"
    ):
        raise ValueError(
            "held-out physical normalization exclusions differ from readback"
        )
    matched_hashes = {
        sha256_bytes(json_bytes(crossed._normalize_matched_scenario(scenario)))
        for scenario in scenario_objects.values()
    }
    if len(matched_hashes) != 16:
        raise ValueError(
            "held-out sibling matched normalizations are not 16 distinct backgrounds"
        )
    if matched_hashes & prepared["screen_state"]["development_matched_hashes"]:
        raise ValueError(
            "held-out matched normalization overlaps the development roster"
        )

    case_hashes = [
        {"id": row["id"], "scenario": row["scenario"], "sha256": row["sha256"]}
        for row in manifest["cases"]
    ]
    readback = {
        "schema": "entry-lateral-confirm-readback-v1",
        "status": "verified",
        "manifest_sha256": sha256_bytes(manifest_raw),
        "origin_exclusion_sha256": sha256_bytes(receipt_raw),
        "case_count": 48,
        "background_count": 16,
        "family_counts": {"apex": 32, "descending": 16},
        "background_family_counts": {"apex": 8, "descending": 8},
        "all_direct_and_reflected_origin_twins": 0,
        "matched_scenario_normalizations": {
            "within_background_siblings_verified": 16,
            "distinct_physical_backgrounds": 16,
            "distinct_matched_backgrounds": 16,
            "old_source_disjointness": validation["old_normalization_exclusions"],
            "development_matched_background_overlaps": 0,
            "matched_disjointness_basis": "physical normalization removes every field retained by matched normalization except labels and metadata, so zero physical overlaps proves zero exact matched overlaps",
        },
        "origin_exclusions": validation["origin_exclusions"],
        "case_hashes": case_hashes,
    }
    return readback, json_bytes(readback)


def _verify_seal(output: Path, readback_raw: bytes) -> dict[str, Any]:
    seal_raw, seal = _read_json(output / "input-seal.json")
    readback = json.loads(readback_raw)
    if (
        seal.get("schema") != "entry-lateral-confirm-input-seal-v1"
        or seal.get("case_count") != 48
    ):
        raise ValueError("held-out input seal has an unexpected schema or case count")
    if seal.get("case_hashes") != readback.get("case_hashes"):
        raise ValueError("held-out input seal case hashes differ from readback")
    for name, filename in (
        ("manifest", "manifest.json"),
        ("origin_exclusion", "origin-exclusion.json"),
        ("readback", "readback.json"),
    ):
        raw = (output / filename).read_bytes()
        reference = seal.get(name, {})
        if reference.get("path") != filename or reference.get("sha256") != sha256_bytes(
            raw
        ):
            raise ValueError(f"held-out seal {name} reference/hash mismatch")
    _, manifest = _read_json(output / "manifest.json")
    if seal.get("source_input_hashes_sha256") != sha256_bytes(
        json_bytes(manifest.get("input_hashes"))
    ):
        raise ValueError(
            "held-out seal source input hash digest differs from its manifest"
        )
    if sha256_bytes((output / "readback.json").read_bytes()) != sha256_bytes(
        readback_raw
    ):
        raise ValueError("held-out readback changed after sealing")
    return {"input_seal_sha256": sha256_bytes(seal_raw), "case_count": 48}


def _summary(
    output: Path, prepared: Mapping[str, Any], *, dry_run: bool
) -> dict[str, Any]:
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
        _write_new(output / relative, data)
    _write_new(output / "origin-exclusion.json", prepared["receipt_bytes"])
    _write_new(output / "manifest.json", prepared["manifest_bytes"])
    readback, readback_raw = _verify_material(output, prepared)
    _write_new(output / "readback.json", readback_raw)
    seal = {
        "schema": "entry-lateral-confirm-input-seal-v1",
        "case_count": 48,
        "case_hashes": readback["case_hashes"],
        "manifest": {
            "path": "manifest.json",
            "sha256": sha256_bytes((output / "manifest.json").read_bytes()),
        },
        "origin_exclusion": {
            "path": "origin-exclusion.json",
            "sha256": sha256_bytes((output / "origin-exclusion.json").read_bytes()),
        },
        "readback": {"path": "readback.json", "sha256": sha256_bytes(readback_raw)},
        "source_input_hashes_sha256": sha256_bytes(
            json_bytes(prepared["manifest"]["input_hashes"])
        ),
    }
    _write_new(output / "input-seal.json", json_bytes(seal))
    seal_summary = _verify_seal(output, readback_raw)
    summary.update(
        {
            "manifest_sha256": sha256_bytes((output / "manifest.json").read_bytes()),
            "input_seal_sha256": seal_summary["input_seal_sha256"],
            "origin_exclusions": readback["origin_exclusions"],
            "dry_run": False,
        }
    )
    return summary


def verify(evidence: Path, output: Path) -> dict[str, Any]:
    output = output.expanduser().absolute()
    if output.is_symlink() or not output.is_dir():
        raise ValueError(f"expected a regular held-out roster directory: {output}")
    output = output.resolve(strict=True)
    prepared = _prepare(evidence)
    readback, readback_raw = _verify_material(output, prepared)
    stored_raw, stored = _read_json(output / "readback.json")
    if stored != readback or stored_raw != readback_raw:
        raise ValueError(
            "stored held-out readback differs from fresh on-disk verification"
        )
    seal_summary = _verify_seal(output, readback_raw)
    return {
        "schema": SCHEMA,
        "status": "verified",
        "output": str(output),
        "case_count": 48,
        "background_count": 16,
        "family_counts": readback["family_counts"],
        "background_family_counts": readback["background_family_counts"],
        "manifest_sha256": readback["manifest_sha256"],
        "development_input_seal_sha256": prepared["screen_state"]["screen_seal_sha256"],
        "input_seal_sha256": seal_summary["input_seal_sha256"],
        "all_direct_and_reflected_origin_twins": 0,
        "origin_exclusions": readback["origin_exclusions"],
        "matched_normalization_exclusions": readback["matched_scenario_normalizations"][
            "old_source_disjointness"
        ],
        "matched_scenario_normalizations": readback["matched_scenario_normalizations"],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("generate", "verify"):
        child = subparsers.add_parser(command)
        child.add_argument(
            "--evidence",
            type=Path,
            required=True,
            help="powered-descent-lab evidence repository root",
        )
        child.add_argument(
            "--output",
            type=Path,
            required=True,
            help="new roster path for generate; sealed roster for verify",
        )
        if command == "generate":
            child.add_argument(
                "--dry-run",
                action="store_true",
                help="prepare and audit without writing files",
            )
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
        print(f"entry lateral confirm roster: error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
