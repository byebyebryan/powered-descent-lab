"""Create and verify an outcome-blind paired Lunar Lander clearance roster."""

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

import entry_lateral_confirm_roster as confirm
import entry_lateral_student_roster as student

SCHEMA = "entry-lateral-clearance-roster-v1"
PLAN_SCHEMA = "entry-lateral-clearance-plan-v1"
GENERATOR_RELATIVE = "experiments/course-planner/entry_lateral_clearance_roster.py"
STUDENT_ROSTER_RELATIVE = Path(
    "outputs/course-planner/entry-lateral-student.6Xnhbzm2/launch-roster"
)
STUDENT_ROSTER_SEAL_SHA256 = "b2fa9e36ede98ead6cd931c967e1370e61b6ff7b25d3ca054bfab77c654e0c9a"
SEED_START = 20261348
CLEARANCE_BANDS_M = {"low": 94.0, "high": 140.0}
PLAN_FIELDS = {"schema", "background_count", "seed_start", "clearance_bands_m"}
CASE_FIELDS = confirm.CASE_FIELDS | {"clearance_band", "clearance_m", "replicate"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n").encode()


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


def _load_plan(path: Path) -> tuple[bytes, dict[str, Any]]:
    raw, plan = _read_json(path.expanduser().absolute())
    if set(plan) != PLAN_FIELDS or plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"plan must contain exactly {sorted(PLAN_FIELDS)} and schema {PLAN_SCHEMA}")
    count = plan["background_count"]
    if type(count) is not int or count not in (8, 16):
        raise ValueError("background_count must be 8 or 16")
    if type(plan["seed_start"]) is not int or plan["seed_start"] != SEED_START:
        raise ValueError(f"seed_start must equal the preregistered value {SEED_START}")
    if plan["clearance_bands_m"] != CLEARANCE_BANDS_M:
        raise ValueError(f"clearance_bands_m must equal {CLEARANCE_BANDS_M}")
    return raw, plan


def _clearance_free_signature(scenario: Mapping[str, Any], *, mirror: bool = False) -> tuple[int, ...]:
    signature = confirm.roster._origin_signature(scenario, "descending", mirror=mirror)
    if len(signature) != 9:
        raise ValueError("origin helper returned an unexpected signature width")
    return (*signature[:1], *signature[2:])


def _source_origins(
    evidence: Path,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any], dict[str, Any]]:
    """Verify and load each prior source, dropping only its height coordinate."""
    screen_state = confirm._load_screen(evidence)
    sources: dict[str, list[dict[str, Any]]] = {}
    for name, rows in screen_state["source_origin_rows"].items():
        sources[name] = [
            {
                "id": str(row["id"]),
                "signature": (*tuple(row["signature"][:1]), *tuple(row["signature"][2:])),
                "mirror": (*tuple(row["mirror"][:1]), *tuple(row["mirror"][2:])),
            }
            for row in rows
        ]

    prior_confirm = student._load_final_test(evidence)
    sources["final_independent_entry_lateral_48"] = [
        {
            "id": row["id"],
            "signature": (*tuple(row["signature"][:1]), *tuple(row["signature"][2:])),
            "mirror": (*tuple(row["mirror"][:1]), *tuple(row["mirror"][2:])),
        }
        for row in prior_confirm["origins"]
    ]

    student_root = evidence / STUDENT_ROSTER_RELATIVE
    seal_raw, _seal = _read_json(student_root / "input-seal.json")
    if sha256_bytes(seal_raw) != STUDENT_ROSTER_SEAL_SHA256:
        raise ValueError("pinned student fit/test roster input seal digest differs")
    plan_path = student_root / "plan.json"
    plan_raw, plan = student._load_plan(plan_path)
    prepared = student._prepare(evidence, plan_raw, plan)
    readback, readback_raw = student._verify_material(student_root, prepared)
    stored_readback_raw, stored_readback = _read_json(student_root / "readback.json")
    if stored_readback_raw != readback_raw or stored_readback != readback:
        raise ValueError("pinned student fit/test readback differs from fresh verification")
    if student._verify_seal(student_root, readback_raw, plan_raw) != STUDENT_ROSTER_SEAL_SHA256:
        raise ValueError("pinned student fit/test seal differs from fresh verification")
    rows = prepared["rows"]
    if len(rows) != 144 or readback.get("case_count") != 144:
        raise ValueError("pinned student roster must verify exactly 144 fit/test cases")
    student_origins: list[dict[str, Any]] = []
    for row in rows:
        scenario_path = confirm.away.safe_join(student_root, row["scenario"], "student prior scenario")
        raw, scenario = _read_json(scenario_path)
        if sha256_bytes(raw) != row["sha256"] or scenario.get("id") != row["id"]:
            raise ValueError(f"pinned student scenario hash/ID mismatch: {row['id']}")
        student_origins.append({
            "id": str(row["id"]),
            "signature": _clearance_free_signature(scenario),
            "mirror": _clearance_free_signature(scenario, mirror=True),
        })
    if not any(str(row.get("panel", "")).startswith("fit") for row in rows) or not any(
        row.get("panel") == "test" for row in rows
    ):
        raise ValueError("pinned student roster does not contain both fit and test cases")
    sources["student_fit_test_144"] = student_origins

    provenance = {
        "screen": {
            "input_seal_sha256": screen_state["screen_seal_sha256"],
            "manifest_sha256": screen_state["screen_manifest_sha256"],
            "origin_exclusion_sha256": screen_state["screen_receipt_sha256"],
            "case_count": screen_state["readback"]["case_count"],
            "input_hashes": screen_state["screen_source_inputs"],
        },
        "final_confirm": prior_confirm,
        "student_fit_test": {
            "path": STUDENT_ROSTER_RELATIVE.as_posix(),
            "input_seal_sha256": sha256_bytes(seal_raw),
            "manifest_sha256": sha256_bytes((student_root / "manifest.json").read_bytes()),
            "readback_sha256": sha256_bytes(stored_readback_raw),
            "case_count": len(rows),
            "case_hashes": [
                {"id": row["id"], "scenario": row["scenario"], "sha256": row["sha256"]}
                for row in rows
            ],
        },
    }
    return sources, provenance, screen_state


def _free_rows(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "row": item["row"],
            "signature": item["signature"],
            "mirror": item["mirror"],
        }
        for item in cases
    ]


def _block_specs(background_count: int) -> list[dict[str, Any]]:
    replicates = background_count // 8
    specs: list[dict[str, Any]] = []
    index = 0
    for half in confirm.HALVES:
        for side in confirm.SIDES:
            for speed_band in confirm.SPEED_BANDS:
                for replicate in range(1, replicates + 1):
                    block = f"entry-lateral-clearance-{half}-{side}-{speed_band}-r{replicate}"
                    specs.append({
                        "block": block,
                        "family": "descending",
                        "half": half,
                        "side": side,
                        "speed_band": speed_band,
                        "replicate": replicate,
                        "seed": SEED_START + index,
                        "generator_shift": confirm.crossed._block_source_shift(
                            half, side, speed_band
                        ),
                        "distance": "far",
                        "motion": "toward",
                    })
                    index += 1
    if len(specs) != background_count:
        raise ValueError("clearance background schedule differs from the plan")
    return specs


def _pair_scenario(
    base_scenario: Mapping[str, Any], spec: Mapping[str, Any], band: str, clearance_m: float
) -> tuple[dict[str, Any], dict[str, Any]]:
    scenario = deepcopy(base_scenario)
    case_id = f"{spec['block']}-{band}"
    scenario["id"] = case_id
    scenario["name"] = (
        f"Lateral clearance {spec['half']} {spec['side']} {spec['speed_band']} "
        f"replicate {spec['replicate']} {band}"
    )
    target = next(
        pad for pad in scenario["world"]["landing_pads"]
        if pad.get("id") == confirm.screen.TARGET_PAD_ID
    )
    geometry = scenario["vehicle"]["geometry"]
    attitude = float(scenario["initial_state"]["attitude_rad"])
    base_height = (
        float(target["surface_y_m"])
        + float(geometry["touchdown_base_offset_m"]) * math.cos(attitude)
        + float(geometry["touchdown_half_span_m"]) * abs(math.sin(attitude))
    )
    scenario["initial_state"]["position_m"]["y"] = base_height + clearance_m
    row = {
        "id": case_id,
        "family": "descending",
        "block": str(spec["block"]),
        "half": str(spec["half"]),
        "distance": "far",
        "motion": "toward",
        "side": str(spec["side"]),
        "speed_band": str(spec["speed_band"]),
        "scenario": f"scenarios/{case_id}.json",
        "sha256": sha256_bytes(json_bytes(scenario)),
        "clearance_band": band,
        "clearance_m": clearance_m,
        "replicate": int(spec["replicate"]),
    }
    return row, scenario


def _pair_normalized_bytes(scenario: Mapping[str, Any]) -> bytes:
    normalized = deepcopy(scenario)
    normalized.pop("id", None)
    normalized.pop("name", None)
    normalized["initial_state"]["position_m"].pop("y", None)
    return json_bytes(normalized)


def _actual_foot_clearance(scenario: Mapping[str, Any]) -> float:
    target = next(
        pad for pad in scenario["world"]["landing_pads"]
        if pad.get("id") == confirm.screen.TARGET_PAD_ID
    )
    geometry = scenario["vehicle"]["geometry"]
    state = scenario["initial_state"]
    attitude = float(state["attitude_rad"])
    return (
        float(state["position_m"]["y"])
        - float(target["surface_y_m"])
        - float(geometry["touchdown_base_offset_m"]) * math.cos(attitude)
        - float(geometry["touchdown_half_span_m"]) * abs(math.sin(attitude))
    )


def _prepare(evidence: Path, plan_raw: bytes, plan: Mapping[str, Any]) -> dict[str, Any]:
    evidence = evidence.expanduser().resolve(strict=True)
    sources, provenance, screen_state = _source_origins(evidence)
    inventory = screen_state["prepared"]["historical_inventory"]
    old_source_sets = {
        name: [dict(row) for row in rows]
        for name, rows in sources.items()
    }
    source_counts = {name: len(rows) for name, rows in old_source_sets.items()}

    rows: list[dict[str, Any]] = []
    backgrounds: list[dict[str, Any]] = []
    scenario_files: dict[str, bytes] = {}
    candidate_exclusions: list[dict[str, Any]] = []
    exclusion_by_source: Counter[str] = Counter()
    selected_origin_signatures: set[tuple[int, ...]] = set()
    selected_clearance_free_pairs: list[dict[str, Any]] = []

    for spec in _block_specs(int(plan["background_count"])):
        seed = int(spec["seed"])
        candidates = confirm.screen._source_candidates(inventory, "descending", seed)
        matching = [
            item for item in candidates
            if item["family"] == "descending" and item["shift"] == spec["generator_shift"]
        ]
        expected = confirm.roster.CASES_PER_FAMILY_SHIFT
        if len(matching) != expected:
            raise ValueError(f"source sampler returned an unexpected count for {spec['block']}")
        start = confirm.mixed._randbelow(
            seed, f"entry-lateral-clearance/{spec['block']}/candidate-index", len(matching)
        )
        chosen: tuple[
            dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, bytes]
        ] | None = None
        for offset in range(len(matching)):
            candidate_index = (start + offset) % len(matching)
            candidate = matching[candidate_index]
            background, source_cases = confirm.screen._make_background(spec, candidate, inventory)
            far_items = [
                item for item in source_cases
                if item["row"]["distance"] == "far" and item["row"]["motion"] == "toward"
            ]
            if len(far_items) != 1:
                raise ValueError(f"source background does not contain one far/toward case: {spec['block']}")
            base = deepcopy(far_items[0]["scenario"])
            pair_items: list[dict[str, Any]] = []
            pair_files: dict[str, bytes] = {}
            pair_rows: list[dict[str, Any]] = []
            for band, clearance in CLEARANCE_BANDS_M.items():
                row, scenario = _pair_scenario(base, spec, band, clearance)
                free_signature = _clearance_free_signature(scenario)
                free_mirror = _clearance_free_signature(scenario, mirror=True)
                if free_signature == free_mirror:
                    raise ValueError(f"clearance-free origin is its own reflection: {spec['block']}")
                actual = _actual_foot_clearance(scenario)
                if not math.isclose(actual, clearance, rel_tol=0.0, abs_tol=1e-9):
                    raise ValueError(f"reconstructed foot clearance differs for {row['id']}: {actual}")
                item = {
                    "row": row,
                    "scenario": scenario,
                    "signature": free_signature,
                    "mirror": free_mirror,
                }
                pair_items.append(item)
                pair_rows.append(row)
                pair_files[row["scenario"]] = json_bytes(scenario)
            if pair_items[0]["signature"] != pair_items[1]["signature"] or pair_items[0]["mirror"] != pair_items[1]["mirror"]:
                raise ValueError(f"paired starts do not share a clearance-free origin: {spec['block']}")
            normalized = [_pair_normalized_bytes(item["scenario"]) for item in pair_items]
            if normalized[0] != normalized[1]:
                raise ValueError(f"paired scenarios differ beyond y, id, or name: {spec['block']}")

            comparison_rows = confirm.screen._origin_comparisons(
                _free_rows(pair_items), old_source_sets
            )
            overlapping_sources = sorted(
                name for name, result in comparison_rows.items()
                if result["either_match_cases"]
            )
            new_overlap = bool(
                pair_items[0]["signature"] in selected_origin_signatures
                or pair_items[0]["mirror"] in selected_origin_signatures
                or pair_items[0]["signature"] == pair_items[0]["mirror"]
            )
            reasons = [f"direct_or_reflected_origin_overlap:{name}" for name in overlapping_sources]
            if new_overlap:
                reasons.append("direct_or_reflected_origin_overlap:new_clearance_backgrounds")
            if reasons:
                candidate_exclusions.append({
                    "block": spec["block"],
                    "generation_seed": seed,
                    "candidate_index": candidate_index,
                    "candidate_id": str(candidate["id"]),
                    "reasons": reasons,
                })
                for name in overlapping_sources:
                    exclusion_by_source[name] += int(comparison_rows[name]["either_match_cases"])
                continue
            chosen = (background, pair_items, pair_rows, pair_files)
            break
        if chosen is None:
            raise ValueError(f"no admissible outcome-blind source background for {spec['block']}")

        source_background, pair_items, pair_rows, selected_file_set = chosen
        rows.extend(pair_rows)
        scenario_files.update(selected_file_set)
        signatures = tuple(pair_items[0]["signature"])
        mirror = tuple(pair_items[0]["mirror"])
        selected_origin_signatures.update((signatures, mirror))
        selected_clearance_free_pairs.append({
            "block": str(spec["block"]),
            "case_ids": [str(row["id"]) for row in pair_rows],
            "origin_signature_without_clearance": list(signatures),
            "reflected_origin_signature_without_clearance": list(mirror),
        })
        backgrounds.append({
            "block": str(spec["block"]),
            "family": "descending",
            "half": str(spec["half"]),
            "side": str(spec["side"]),
            "speed_band": str(spec["speed_band"]),
            "replicate": int(spec["replicate"]),
            "generation_seed": seed,
            "generator_shift": str(spec["generator_shift"]),
            "source_candidate_id": str(source_background["source_candidate_id"]),
            "source_candidate_sha256": str(source_background["source_candidate_sha256"]),
            "source_candidate_scenario_sha256": str(source_background["source_candidate_scenario_sha256"]),
            "candidate_index": int(source_background["candidate_index"]),
            "far_distance_m": float(source_background["far_distance_m"]),
            "speed_abs_mps": float(source_background["speed_abs_mps"]),
            "authored_attitude_rad": float(source_background["authored_attitude_rad"]),
            "pair_clearance_free_sha256": sha256_bytes(_pair_normalized_bytes(pair_items[0]["scenario"])),
        })

    expected_background_count = int(plan["background_count"])
    if len(backgrounds) != expected_background_count or len(rows) != 2 * expected_background_count:
        raise ValueError("generated pair/background counts differ from the registered plan")
    half_counts = Counter(str(item["half"]) for item in backgrounds)
    expected_per_half = expected_background_count // 2
    if half_counts != Counter({"A": expected_per_half, "B": expected_per_half}):
        raise ValueError(f"A/B background balance differs from the plan: {half_counts}")
    stratum_counts = Counter(
        (str(item["half"]), str(item["side"]), str(item["speed_band"]))
        for item in backgrounds
    )
    expected_replicates = expected_background_count // 8
    if len(stratum_counts) != 8 or set(stratum_counts.values()) != {expected_replicates}:
        raise ValueError("backgrounds do not balance across half, side, and speed strata")
    if any(set(row) != CASE_FIELDS for row in rows):
        raise ValueError("case rows do not match the prior lateral fields plus clearance and replicate")

    source_input_hashes = list(provenance["screen"]["input_hashes"])
    final_root = evidence / student.FINAL_TEST_RELATIVE
    final_seal = (final_root / "input-seal.json").read_bytes()
    source_input_hashes.append({
        "root": "evidence_repo",
        "path": (student.FINAL_TEST_RELATIVE / "input-seal.json").as_posix(),
        "sha256": sha256_bytes(final_seal),
    })
    final_seal_value = json.loads(final_seal)
    for name in ("manifest", "origin_exclusion", "readback"):
        ref = final_seal_value[name]
        path = confirm.away.safe_join(final_root, ref["path"], f"final confirm {name}")
        source_input_hashes.append({
            "root": "evidence_repo",
            "path": (student.FINAL_TEST_RELATIVE / ref["path"]).as_posix(),
            "sha256": sha256_bytes(path.read_bytes()),
        })
    _final_manifest_raw, final_manifest = _read_json(final_root / "manifest.json")
    for row in final_manifest["cases"]:
        path = confirm.away.safe_join(final_root, row["scenario"], "final confirm scenario")
        source_input_hashes.append({
            "root": "evidence_repo",
            "path": (student.FINAL_TEST_RELATIVE / row["scenario"]).as_posix(),
            "sha256": sha256_bytes(path.read_bytes()),
        })

    student_root = evidence / STUDENT_ROSTER_RELATIVE
    for filename in ("input-seal.json", "manifest.json", "plan.json", "readback.json"):
        path = student_root / filename
        source_input_hashes.append({
            "root": "evidence_repo",
            "path": (STUDENT_ROSTER_RELATIVE / filename).as_posix(),
            "sha256": sha256_bytes(path.read_bytes()),
        })
    for item in provenance["student_fit_test"]["case_hashes"]:
        source_input_hashes.append({
            "root": "evidence_repo",
            "path": (STUDENT_ROSTER_RELATIVE / item["scenario"]).as_posix(),
            "sha256": str(item["sha256"]),
        })
    source_input_hashes.sort(key=lambda item: (item["root"], item["path"], item["sha256"]))

    origin_exclusion = {
        "schema": "entry-lateral-clearance-origin-exclusion-v1",
        "selected_background_count": len(backgrounds),
        "selected_case_count": len(rows),
        "prior_source_case_counts": source_counts,
        "candidate_exclusions": candidate_exclusions,
        "candidate_overlap_case_counts_by_source": dict(sorted(exclusion_by_source.items())),
        "direct_or_reflected_overlaps_by_source": {name: 0 for name in sorted(source_counts)},
        "direct_or_reflected_overlaps_between_new_backgrounds": 0,
        "all_direct_and_reflected_origin_twins": 0,
        "same_pair_clearance_free_origin_matches": len(backgrounds),
        "selected_pairs": selected_clearance_free_pairs,
    }
    origin_exclusion_raw = json_bytes(origin_exclusion)
    manifest = {
        "schema": SCHEMA,
        "generator": {"path": GENERATOR_RELATIVE, "sha256": sha256_bytes(Path(__file__).read_bytes())},
        "helpers": {
            "entry_lateral_roster.py": sha256_bytes(Path(confirm.screen.__file__).read_bytes()),
            "entry_lateral_confirm_roster.py": sha256_bytes(Path(confirm.__file__).read_bytes()),
            "entry_lateral_student_roster.py": sha256_bytes(Path(student.__file__).read_bytes()),
        },
        "plan_sha256": sha256_bytes(plan_raw),
        "plan": json.loads(plan_raw),
        "design": {
            "outcome_blind": True,
            "game_or_simulator_runs": False,
            "family": "descending",
            "distance": "far",
            "motion": "toward",
            "background_count": len(backgrounds),
            "case_count": len(rows),
            "clearance_bands_m": CLEARANCE_BANDS_M,
            "halves": list(confirm.HALVES),
            "sides": list(confirm.SIDES),
            "speed_bands": list(confirm.SPEED_BANDS),
            "replicates_per_half_side_speed": expected_replicates,
            "case_fields": sorted(CASE_FIELDS),
        },
        "predecessors": {
            "screen_sources": source_counts,
            "final_independent_entry_lateral_48": {
                "path": student.FINAL_TEST_RELATIVE.as_posix(),
                "input_seal_sha256": provenance["final_confirm"]["seal_sha256"],
                "case_count": 48,
                "background_count": 16,
            },
            "student_fit_test_144": provenance["student_fit_test"],
        },
        "input_hashes": source_input_hashes,
        "backgrounds": backgrounds,
        "cases": rows,
        "origin_exclusion": {"path": "origin-exclusion.json", "sha256": sha256_bytes(origin_exclusion_raw)},
    }
    manifest_raw = json_bytes(manifest)
    receipt_digest = sha256_bytes(origin_exclusion_raw)
    if manifest["origin_exclusion"]["sha256"] != receipt_digest:
        raise ValueError("origin exclusion receipt digest is inconsistent")
    return {
        "manifest": manifest,
        "manifest_raw": manifest_raw,
        "origin_exclusion": origin_exclusion,
        "origin_exclusion_raw": origin_exclusion_raw,
        "plan_raw": plan_raw,
        "rows": rows,
        "backgrounds": backgrounds,
        "scenario_files": scenario_files,
        "half_counts": dict(sorted(half_counts.items())),
        "stratum_counts": {
            f"{half}-{side}-{speed}": count
            for (half, side, speed), count in sorted(stratum_counts.items())
        },
        "source_counts": source_counts,
    }


def _verify_material(output: Path, prepared: Mapping[str, Any]) -> tuple[dict[str, Any], bytes]:
    plan_raw, _plan = _read_json(output / "plan.json")
    if plan_raw != prepared["plan_raw"]:
        raise ValueError("stored plan bytes differ from the prospective plan")
    manifest_raw, _manifest = _read_json(output / "manifest.json")
    receipt_raw, _receipt = _read_json(output / "origin-exclusion.json")
    if manifest_raw != prepared["manifest_raw"] or receipt_raw != prepared["origin_exclusion_raw"]:
        raise ValueError("written manifest or exclusion receipt differs from fresh preflight")
    for relative, expected in prepared["scenario_files"].items():
        path = confirm.away.safe_join(output, relative, "clearance scenario")
        if path.read_bytes() != expected:
            raise ValueError(f"written scenario differs from deterministic preflight: {relative}")
    for row in prepared["rows"]:
        path = confirm.away.safe_join(output, row["scenario"], "clearance scenario")
        raw, scenario = _read_json(path)
        if sha256_bytes(raw) != row["sha256"] or scenario.get("id") != row["id"]:
            raise ValueError(f"scenario hash or ID mismatch: {row['id']}")
        actual = _actual_foot_clearance(scenario)
        if not math.isclose(actual, float(row["clearance_m"]), rel_tol=0.0, abs_tol=1e-9):
            raise ValueError(f"reconstructed foot clearance differs for {row['id']}")
    manifest_digest = sha256_bytes(manifest_raw)
    receipt_digest = sha256_bytes(receipt_raw)
    case_hashes = [
        {"id": row["id"], "scenario": row["scenario"], "sha256": row["sha256"]}
        for row in prepared["rows"]
    ]
    readback = {
        "schema": "entry-lateral-clearance-readback-v1",
        "status": "verified",
        "output": str(output),
        "case_count": len(prepared["rows"]),
        "background_count": len(prepared["backgrounds"]),
        "replicate_count_per_stratum": int(prepared["manifest"]["design"]["replicates_per_half_side_speed"]),
        "half_background_counts": prepared["half_counts"],
        "stratum_background_counts": prepared["stratum_counts"],
        "manifest_sha256": manifest_digest,
        "origin_exclusion_sha256": receipt_digest,
        "case_hashes": case_hashes,
        "pair_checks": {
            "only_position_y_id_name_byte_matches": len(prepared["backgrounds"]),
            "same_pair_clearance_free_origin_matches": len(prepared["backgrounds"]),
            "reconstructed_actual_foot_clearances": len(prepared["rows"]),
        },
        "direct_or_reflected_overlaps_by_source": {
            name: 0 for name in sorted(prepared["source_counts"])
        },
        "direct_or_reflected_overlaps_between_new_backgrounds": 0,
        "all_direct_and_reflected_origin_twins": 0,
    }
    return readback, json_bytes(readback)


def _verify_seal(output: Path, readback_raw: bytes, plan_raw: bytes) -> str:
    seal_raw, seal = _read_json(output / "input-seal.json")
    readback = json.loads(readback_raw)
    expected = {
        "schema": "entry-lateral-clearance-input-seal-v1",
        "case_count": readback["case_count"],
        "background_count": readback["background_count"],
        "plan": {"path": "plan.json", "sha256": sha256_bytes(plan_raw)},
        "manifest": {"path": "manifest.json", "sha256": readback["manifest_sha256"]},
        "case_hashes": readback["case_hashes"],
    }
    if seal != expected:
        raise ValueError("input seal references/counts differ from verified disk readback")
    return sha256_bytes(seal_raw)


def _summary(output: Path, prepared: Mapping[str, Any], *, dry_run: bool) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "output": str(output),
        "case_count": len(prepared["rows"]),
        "background_count": len(prepared["backgrounds"]),
        "plan_sha256": sha256_bytes(prepared["plan_raw"]),
        "dry_run": dry_run,
    }


def generate(evidence: Path, plan_path: Path, output: Path, *, dry_run: bool = False) -> dict[str, Any]:
    plan_raw, plan = _load_plan(plan_path)
    output = output.expanduser().resolve()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"create-only output path already exists: {output}")
    prepared = _prepare(evidence, plan_raw, plan)
    summary = _summary(output, prepared, dry_run=dry_run)
    if dry_run:
        return summary
    output.mkdir(parents=True, exist_ok=False)
    (output / "scenarios").mkdir()
    _write_new(output / "plan.json", plan_raw)
    for relative, data in sorted(prepared["scenario_files"].items()):
        _write_new(output / relative, data)
    _write_new(output / "origin-exclusion.json", prepared["origin_exclusion_raw"])
    _write_new(output / "manifest.json", prepared["manifest_raw"])
    readback, readback_raw = _verify_material(output, prepared)
    _write_new(output / "readback.json", readback_raw)
    seal = {
        "schema": "entry-lateral-clearance-input-seal-v1",
        "case_count": readback["case_count"],
        "background_count": readback["background_count"],
        "plan": {"path": "plan.json", "sha256": sha256_bytes((output / "plan.json").read_bytes())},
        "manifest": {"path": "manifest.json", "sha256": sha256_bytes((output / "manifest.json").read_bytes())},
        "case_hashes": readback["case_hashes"],
    }
    _write_new(output / "input-seal.json", json_bytes(seal))
    summary.update({
        "status": "verified",
        "input_seal_sha256": _verify_seal(output, readback_raw, plan_raw),
        "manifest_sha256": readback["manifest_sha256"],
        "origin_exclusion_sha256": readback["origin_exclusion_sha256"],
        "direct_or_reflected_overlaps_by_source": readback["direct_or_reflected_overlaps_by_source"],
        "all_direct_and_reflected_origin_twins": 0,
        "dry_run": False,
    })
    return summary


def verify(evidence: Path, plan_path: Path, output: Path) -> dict[str, Any]:
    plan_raw, plan = _load_plan(plan_path)
    output = output.expanduser().resolve(strict=True)
    if output.is_symlink() or not output.is_dir():
        raise ValueError(f"expected a regular clearance roster directory: {output}")
    prepared = _prepare(evidence, plan_raw, plan)
    readback, readback_raw = _verify_material(output, prepared)
    stored_raw, stored = _read_json(output / "readback.json")
    if stored_raw != readback_raw or stored != readback:
        raise ValueError("stored readback differs from fresh on-disk verification")
    seal_sha256 = _verify_seal(output, readback_raw, plan_raw)
    return {
        "schema": SCHEMA,
        "status": "verified",
        "output": str(output),
        "case_count": readback["case_count"],
        "background_count": readback["background_count"],
        "input_seal_sha256": seal_sha256,
        "manifest_sha256": readback["manifest_sha256"],
        "origin_exclusion_sha256": readback["origin_exclusion_sha256"],
        "half_background_counts": readback["half_background_counts"],
        "stratum_background_counts": readback["stratum_background_counts"],
        "pair_checks": readback["pair_checks"],
        "direct_or_reflected_overlaps_by_source": readback["direct_or_reflected_overlaps_by_source"],
        "direct_or_reflected_overlaps_between_new_backgrounds": 0,
        "all_direct_and_reflected_origin_twins": 0,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("generate", "verify"):
        child = subparsers.add_parser(command)
        child.add_argument("--evidence", type=Path, required=True)
        child.add_argument("--plan", type=Path, required=True)
        child.add_argument("--output", type=Path, required=True)
        if command == "generate":
            child.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = (
            generate(args.evidence, args.plan, args.output, dry_run=args.dry_run)
            if args.command == "generate"
            else verify(args.evidence, args.plan, args.output)
        )
        print(json.dumps(result, indent=2, sort_keys=True))
    except (FileExistsError, OSError, ValueError, KeyError, TypeError, AssertionError) as error:
        print(f"entry lateral clearance roster: error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
