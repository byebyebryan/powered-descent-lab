"""Create and verify disjoint, outcome-blind Lunar Lander student panels."""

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

import entry_lateral_confirm_roster as confirm

SCHEMA = "entry-lateral-student-roster-v1"
PLAN_SCHEMA = "entry-lateral-student-plan-v1"
GENERATOR_RELATIVE = "experiments/course-planner/entry_lateral_student_roster.py"
FINAL_TEST_RELATIVE = Path(
    "outputs/course-planner/entry-lateral-confirm.lWJVHGih/launch-roster"
)
FINAL_TEST_SEAL_SHA256 = "cbdad5126a81d5b66e4daa72753d6f8c00ec16c4936d94631162946aa23b9c05"
PANEL_FIELDS = {"name", "seed_start"}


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
    if plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"plan schema must be {PLAN_SCHEMA}")
    panels = plan.get("panels")
    if not isinstance(panels, list) or not panels:
        raise ValueError("plan must contain a non-empty panels list")
    names: set[str] = set()
    seeds: set[int] = set()
    retained_seeds = set(confirm.screen.BACKGROUND_SEEDS) | set(confirm.BACKGROUND_SEEDS)
    for panel in panels:
        if not isinstance(panel, dict) or set(panel) != PANEL_FIELDS:
            raise ValueError("each plan panel must contain exactly name and seed_start")
        name, seed_start = panel["name"], panel["seed_start"]
        if not isinstance(name, str) or not name or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in name):
            raise ValueError(f"invalid panel name: {name!r}")
        if name in names:
            raise ValueError(f"duplicate panel name: {name}")
        if type(seed_start) is not int or seed_start < 0:
            raise ValueError(f"panel {name} seed_start must be a non-negative integer")
        panel_seeds = set(range(seed_start, seed_start + 16))
        if retained_seeds & panel_seeds:
            raise ValueError(f"panel {name} reuses a retained screen or confirmation seed")
        if seeds & panel_seeds:
            raise ValueError("panel background seed ranges overlap")
        names.add(name)
        seeds.update(panel_seeds)
    if not any(name.startswith("fit") for name in names) or "test" not in names:
        raise ValueError("plan must include at least one fit panel and one test panel")
    return raw, plan


def _load_final_test(evidence: Path) -> dict[str, Any]:
    root = evidence / FINAL_TEST_RELATIVE
    seal_path = root / "input-seal.json"
    seal_raw, seal = confirm._read_json(seal_path)
    if sha256_bytes(seal_raw) != FINAL_TEST_SEAL_SHA256:
        raise ValueError("final independent roster input seal differs from the registered digest")
    if seal.get("schema") != "entry-lateral-confirm-input-seal-v1" or seal.get("case_count") != 48:
        raise ValueError("final independent roster seal has an unexpected schema or count")

    material: dict[str, tuple[bytes, dict[str, Any]]] = {}
    for name, filename in (
        ("manifest", "manifest.json"),
        ("origin_exclusion", "origin-exclusion.json"),
        ("readback", "readback.json"),
    ):
        ref = seal.get(name, {})
        path = confirm.away.safe_join(root, ref.get("path"), f"final independent {name}")
        if path.name != filename:
            raise ValueError(f"final independent seal references an unexpected {name} path")
        raw, value = confirm._read_json(path)
        if sha256_bytes(raw) != ref.get("sha256"):
            raise ValueError(f"final independent seal {name} hash mismatch")
        material[name] = (raw, value)

    manifest_raw, manifest = material["manifest"]
    receipt_raw, receipt = material["origin_exclusion"]
    readback_raw, readback = material["readback"]
    if manifest.get("schema") != confirm.SCHEMA:
        raise ValueError("final independent manifest has an unexpected schema")
    generator = manifest.get("generator", {})
    current_generator = sha256_bytes(Path(confirm.__file__).read_bytes())
    if generator.get("path") != confirm.GENERATOR_RELATIVE or generator.get("sha256") != current_generator:
        raise ValueError("final independent manifest generator differs from the current sealed helper")
    if manifest.get("origin_exclusion") != {
        "path": "origin-exclusion.json",
        "sha256": sha256_bytes(receipt_raw),
    }:
        raise ValueError("final independent manifest exclusion receipt reference/hash mismatch")
    if (
        readback.get("schema") != "entry-lateral-confirm-readback-v1"
        or readback.get("status") != "verified"
        or readback.get("case_count") != 48
        or readback.get("background_count") != 16
        or readback.get("all_direct_and_reflected_origin_twins") != 0
        or readback.get("manifest_sha256") != sha256_bytes(manifest_raw)
        or readback.get("origin_exclusion_sha256") != sha256_bytes(receipt_raw)
    ):
        raise ValueError("final independent roster readback is not verified")
    if receipt.get("selected_direct_or_reflected_twins") != 0:
        raise ValueError("final independent origin receipt reports origin twins")

    rows = manifest.get("cases")
    if not isinstance(rows, list) or len(rows) != 48 or any(set(row) != confirm.CASE_FIELDS for row in rows):
        raise ValueError("final independent manifest case schema/count is invalid")
    case_hashes = seal.get("case_hashes")
    if case_hashes != readback.get("case_hashes") or len(case_hashes) != 48:
        raise ValueError("final independent seal/readback case hashes differ")
    hashes_by_id = {str(row["id"]): row for row in case_hashes}
    if len(hashes_by_id) != 48:
        raise ValueError("final independent case hash list has duplicate IDs")

    origins: list[dict[str, Any]] = []
    physical_hashes: set[str] = set()
    for row in rows:
        ref = hashes_by_id.get(str(row["id"]))
        if ref is None or any(row[key] != ref[key] for key in ("id", "scenario", "sha256")):
            raise ValueError("final independent manifest/seal case row mismatch")
        path = confirm.away.safe_join(root, row["scenario"], "final independent scenario")
        raw, scenario = confirm._read_json(path)
        if sha256_bytes(raw) != row["sha256"] or scenario.get("id") != row["id"]:
            raise ValueError(f"final independent scenario hash/ID mismatch: {row['id']}")
        family = str(row["family"])
        origins.append({
            "id": str(row["id"]),
            "signature": confirm.roster._origin_signature(scenario, family),
            "mirror": confirm.roster._origin_signature(scenario, family, mirror=True),
        })
        physical_hashes.add(
            sha256_bytes(json_bytes(confirm.away._normalize_physical_scenario(scenario)))
        )
    if len(physical_hashes) != 16:
        raise ValueError("final independent roster does not contain 16 physical backgrounds")
    return {
        "seal_sha256": sha256_bytes(seal_raw),
        "manifest_sha256": sha256_bytes(manifest_raw),
        "origin_exclusion_sha256": sha256_bytes(receipt_raw),
        "readback_sha256": sha256_bytes(readback_raw),
        "origins": origins,
        "physical_hashes": physical_hashes,
    }


def _panel_specs(panel: Mapping[str, Any]) -> list[dict[str, Any]]:
    specs = []
    for index, (family, half, side, band) in enumerate(
        (f, h, s, b)
        for f in confirm.FAMILIES
        for h in confirm.HALVES
        for s in confirm.SIDES
        for b in confirm.SPEED_BANDS
    ):
        block = f"entry-lateral-student-{panel['name']}-{family}-{half}-{side}-{band}"
        specs.append({
            "panel": panel["name"],
            "block": block,
            "family": family,
            "half": half,
            "side": side,
            "speed_band": band,
            "seed": panel["seed_start"] + index,
            "generator_shift": confirm.crossed._block_source_shift(half, side, band),
        })
    return specs


def _namespace_cases(
    panel: str, spec: Mapping[str, Any], background: dict[str, Any], cases: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    background["panel"] = panel
    background["block"] = str(spec["block"])
    selected = []
    for item in cases:
        row = dict(item["row"])
        scenario = deepcopy(item["scenario"])
        old_id = str(row["id"])
        suffix = old_id.removeprefix("entry-lateral-confirm-")
        case_id = f"entry-lateral-student-{panel}-{suffix}"
        scenario["id"] = case_id
        scenario["name"] = f"Student {panel}: {scenario['name']}"
        metadata = scenario.setdefault("metadata", {})
        for key in tuple(metadata):
            if key.startswith("entry_lateral_confirm_"):
                metadata.pop(key)
        metadata.update({
            "scenario_generation": SCHEMA,
            "entry_lateral_student_roster_schema": SCHEMA,
            "entry_lateral_student_panel": panel,
            "entry_lateral_student_background_id": str(spec["block"]),
            "entry_lateral_student_generation_seed": str(spec["seed"]),
            "origin_group": str(spec["block"]),
        })
        tags = set(scenario.get("tags", []))
        tags.discard("entry_lateral_confirm")
        tags.add("entry_lateral_student")
        scenario["tags"] = sorted(tags)
        relative = f"scenarios/{case_id}.json"
        row.update({
            "id": case_id,
            "scenario": relative,
            "sha256": sha256_bytes(json_bytes(scenario)),
            "panel": panel,
            "block": str(spec["block"]),
        })
        selected.append({
            "row": row,
            "scenario": scenario,
            "signature": confirm.roster._origin_signature(scenario, str(row["family"])),
            "mirror": confirm.roster._origin_signature(
                scenario, str(row["family"]), mirror=True
            ),
        })
    background["matched_background_sha256"] = sha256_bytes(json_bytes(
        confirm.crossed._normalize_matched_scenario(selected[0]["scenario"])
    ))
    return background, selected


def _validate_panel(
    specs: list[dict[str, Any]],
    backgrounds: list[dict[str, Any]],
    cases: list[dict[str, Any]],
    inventory: Mapping[str, Any],
    source_origins: Mapping[str, list[dict[str, Any]]],
    source_physical: Mapping[str, set[str]],
) -> dict[str, Any]:
    by_path = {str(item["row"]["scenario"]): item["scenario"] for item in cases}
    manifest = {
        "declared_seeds": [int(spec["seed"]) for spec in specs],
        "backgrounds": [
            {key: value for key, value in row.items() if key != "panel"}
            for row in backgrounds
        ],
        "cases": [
            {key: value for key, value in item["row"].items() if key != "panel"}
            for item in cases
        ],
    }
    original_seeds, original_specs = confirm.BACKGROUND_SEEDS, confirm._block_specs
    confirm.BACKGROUND_SEEDS = tuple(int(spec["seed"]) for spec in specs)
    confirm._block_specs = lambda: specs
    try:
        return confirm._validate(
            manifest,
            by_path,
            historical_inventory=inventory,
            source_origin_rows=source_origins,
            source_physical_hashes=source_physical,
        )
    finally:
        confirm.BACKGROUND_SEEDS, confirm._block_specs = original_seeds, original_specs


def _prepare(evidence: Path, plan_raw: bytes, plan: Mapping[str, Any]) -> dict[str, Any]:
    evidence = evidence.expanduser().resolve(strict=True)
    screen_state = confirm._load_screen(evidence)
    prior = _load_final_test(evidence)
    inventory = screen_state["prepared"]["historical_inventory"]
    source_origins = {name: [dict(row) for row in rows] for name, rows in screen_state["source_origin_rows"].items()}
    source_origins["final_independent_entry_lateral_48"] = prior["origins"]
    source_physical = {name: set(values) for name, values in screen_state["source_physical_hashes"].items()}
    source_physical["final_independent_entry_lateral_48"] = set(prior["physical_hashes"])
    cases_by_panel: dict[str, list[dict[str, Any]]] = {}
    backgrounds_by_panel: dict[str, list[dict[str, Any]]] = {}
    validations: dict[str, Any] = {}
    candidate_exclusions: list[dict[str, Any]] = []

    global_old_origins = {name: [dict(row) for row in rows] for name, rows in source_origins.items()}
    global_old_physical = {name: set(values) for name, values in source_physical.items()}
    for panel in plan["panels"]:
        name = str(panel["name"])
        specs = _panel_specs(panel)
        selected_cases: list[dict[str, Any]] = []
        selected_backgrounds: list[dict[str, Any]] = []
        seen_origins: set[tuple[int, ...]] = set()
        seen_physical: set[str] = set()
        seen_matched: set[str] = set()
        for spec in specs:
            family, seed = str(spec["family"]), int(spec["seed"])
            candidates = confirm.screen._source_candidates(inventory, family, seed)
            matching = [
                item for item in candidates
                if item["family"] == family and item["shift"] == spec["generator_shift"]
            ]
            expected_candidates = confirm.roster.CASES_PER_FAMILY_SHIFT
            if len(matching) != expected_candidates:
                raise ValueError(f"source sampler returned an unexpected count for {spec['block']}")
            start = confirm.mixed._randbelow(
                seed, f"entry-lateral-student/{name}/{spec['block']}/candidate-index", len(matching)
            )
            chosen = None
            for offset in range(len(matching)):
                candidate_index = (start + offset) % len(matching)
                candidate = matching[candidate_index]
                background, cases = confirm._make_confirm_background(spec, candidate, inventory)
                background, cases = _namespace_cases(name, spec, background, cases)
                physical_hash = str(background["physical_background_sha256"])
                matched_hash = str(background["matched_background_sha256"])
                physical_matches = sorted(
                    source for source, hashes in global_old_physical.items()
                    if physical_hash in hashes
                )
                reasons = [f"physical_background_overlap:{source}" for source in physical_matches]
                if physical_hash in seen_physical:
                    reasons.append("physical_background_overlap:new_student_panels")
                if matched_hash in seen_matched:
                    reasons.append("matched_background_overlap:new_student_panel")
                origin_comparisons = confirm.screen._origin_comparisons(cases, global_old_origins)
                origin_matches = sorted(
                    source for source, result in origin_comparisons.items()
                    if result["either_match_cases"]
                )
                reasons.extend(f"direct_or_reflected_origin_overlap:{source}" for source in origin_matches)
                if confirm.screen._has_fresh_origin_twin(cases, seen_origins):
                    reasons.append("direct_or_reflected_origin_overlap:new_student_panels")
                if reasons:
                    candidate_exclusions.append({
                        "panel": name,
                        "block": spec["block"],
                        "generation_seed": seed,
                        "candidate_index": candidate_index,
                        "candidate_id": str(candidate["id"]),
                        "physical_background_sha256": physical_hash,
                        "matched_background_sha256": matched_hash,
                        "reasons": reasons,
                    })
                    continue
                chosen = (background, cases)
                break
            if chosen is None:
                raise ValueError(f"no admissible outcome-blind background for {spec['block']}")
            background, cases = chosen
            selected_backgrounds.append(background)
            selected_cases.extend(cases)
            seen_physical.add(str(background["physical_background_sha256"]))
            seen_matched.add(str(background["matched_background_sha256"]))
            for item in cases:
                signature, mirror = tuple(item["signature"]), tuple(item["mirror"])
                seen_origins.update((signature, mirror))
                global_old_origins.setdefault(name, []).append({
                    "id": str(item["row"]["id"]),
                    "signature": signature,
                    "mirror": mirror,
                })
        global_old_physical[name] = seen_physical
        counts = Counter(str(row["family"]) for row in selected_backgrounds)
        if counts != Counter({"apex": 8, "descending": 8}) or len(selected_cases) != 48:
            raise ValueError(f"student panel {name} is not balanced at 48 cases / 16 backgrounds")
        # Exclude this panel from its predecessor maps while keeping all earlier panels.
        prior_origins = {source: rows for source, rows in global_old_origins.items() if source != name}
        prior_physical = {source: hashes for source, hashes in global_old_physical.items() if source != name}
        validation = _validate_panel(
            specs, selected_backgrounds, selected_cases, inventory, prior_origins, prior_physical
        )
        validations[name] = validation
        cases_by_panel[name] = selected_cases
        backgrounds_by_panel[name] = selected_backgrounds

    rows = [item["row"] for panel in plan["panels"] for item in cases_by_panel[str(panel["name"])]]
    backgrounds = [row for panel in plan["panels"] for row in backgrounds_by_panel[str(panel["name"])]]
    generator_path = Path(__file__).resolve(strict=True)
    helper_hashes = {
        "entry_lateral_roster.py": sha256_bytes(Path(confirm.screen.__file__).read_bytes()),
        "entry_lateral_confirm_roster.py": sha256_bytes(Path(confirm.__file__).read_bytes()),
    }
    source_inputs = list(screen_state["screen_source_inputs"])
    source_inputs.extend([
        {"root": "evidence_repo", "path": (FINAL_TEST_RELATIVE / filename).as_posix(), "sha256": digest}
        for filename, digest in (
            ("input-seal.json", prior["seal_sha256"]),
            ("manifest.json", prior["manifest_sha256"]),
            ("origin-exclusion.json", prior["origin_exclusion_sha256"]),
            ("readback.json", prior["readback_sha256"]),
        )
    ])
    manifest = {
        "schema": SCHEMA,
        "generator": {"path": GENERATOR_RELATIVE, "sha256": sha256_bytes(generator_path.read_bytes())},
        "helpers": helper_hashes,
        "plan_sha256": sha256_bytes(plan_raw),
        "plan": plan,
        "design": {"outcome_blind": True, "game_or_simulator_runs": False, "cases_per_panel": 48, "backgrounds_per_panel": 16, "family_case_counts": {"apex": 32, "descending": 16}, "family_background_counts": {"apex": 8, "descending": 8}},
        "predecessors": {
            "development_sources": {name: len(items) for name, items in screen_state["source_origin_rows"].items()},
            "final_independent_entry_lateral_48": {"path": FINAL_TEST_RELATIVE.as_posix(), "input_seal_sha256": prior["seal_sha256"], "case_count": 48, "background_count": 16},
        },
        "input_hashes": source_inputs,
        "panels": [{"name": str(panel["name"]), "seed_start": int(panel["seed_start"]), "declared_seeds": list(range(int(panel["seed_start"]), int(panel["seed_start"]) + 16)), "validation": validations[str(panel["name"])]} for panel in plan["panels"]],
        "backgrounds": backgrounds,
        "cases": rows,
        "candidate_exclusions": candidate_exclusions,
        "origin_exclusion": {"path": "origin-exclusion.json", "sha256": "pending"},
    }
    receipt = {
        "schema": "entry-lateral-student-origin-exclusion-v1",
        "selected_count": len(rows),
        "selected_direct_or_reflected_twins": 0,
        "source_case_counts": {name: len(items) for name, items in global_old_origins.items()},
        "source_physical_background_counts": {name: len(items) for name, items in global_old_physical.items()},
        "panel_exclusions": {name: value["origin_exclusions"] for name, value in validations.items()},
        "physical_normalization_exclusions": {name: value["old_normalization_exclusions"] for name, value in validations.items()},
        "candidate_exclusions": candidate_exclusions,
        "selected_cases": [{"panel": item["row"]["panel"], "id": item["row"]["id"], "family": item["row"]["family"], "block": item["row"]["block"], "origin_signature_mm_urad": list(item["signature"]), "reflected_origin_signature_mm_urad": list(item["mirror"])} for panel in plan["panels"] for item in cases_by_panel[str(panel["name"])]],
    }
    receipt_raw = json_bytes(receipt)
    manifest["origin_exclusion"]["sha256"] = sha256_bytes(receipt_raw)
    manifest_raw = json_bytes(manifest)
    return {
        "manifest": manifest,
        "manifest_raw": manifest_raw,
        "receipt": receipt,
        "receipt_raw": receipt_raw,
        "scenario_files": {str(item["row"]["scenario"]): json_bytes(item["scenario"]) for panel in plan["panels"] for item in cases_by_panel[str(panel["name"])]},
        "plan_raw": plan_raw,
        "rows": rows,
        "backgrounds": backgrounds,
        "validations": validations,
        "panel_counts": {name: {"case_count": len(cases), "background_count": len(backgrounds_by_panel[name])} for name, cases in cases_by_panel.items()},
    }


def _verify_material(output: Path, prepared: Mapping[str, Any]) -> tuple[dict[str, Any], bytes]:
    plan_raw, _ = _read_json(output / "plan.json")
    if plan_raw != prepared["plan_raw"]:
        raise ValueError("stored plan bytes differ from the prospective source plan")
    manifest_raw, manifest = _read_json(output / "manifest.json")
    receipt_raw, _receipt = _read_json(output / "origin-exclusion.json")
    if (
        manifest_raw != prepared["manifest_raw"]
        or receipt_raw != prepared["receipt_raw"]
    ):
        raise ValueError("written manifest or origin exclusion receipt differs from fresh preflight")
    for relative, expected in prepared["scenario_files"].items():
        path = confirm.away.safe_join(output, relative, "student scenario")
        if path.read_bytes() != expected:
            raise ValueError(f"written student scenario differs from deterministic preflight: {relative}")
    if sha256_bytes(receipt_raw) != manifest["origin_exclusion"]["sha256"]:
        raise ValueError("origin exclusion receipt hash differs from manifest")
    case_hashes = [{"id": row["id"], "scenario": row["scenario"], "sha256": row["sha256"]} for row in prepared["rows"]]
    readback = {
        "schema": "entry-lateral-student-readback-v1",
        "status": "verified",
        "manifest_sha256": sha256_bytes(manifest_raw),
        "origin_exclusion_sha256": sha256_bytes(receipt_raw),
        "case_count": len(prepared["rows"]),
        "background_count": len(prepared["backgrounds"]),
        "panel_counts": prepared["panel_counts"],
        "all_direct_and_reflected_origin_twins": 0,
        "physical_normalization_overlaps": 0,
        "case_hashes": case_hashes,
    }
    return readback, json_bytes(readback)


def _verify_seal(output: Path, readback_raw: bytes, plan_raw: bytes) -> str:
    seal_raw, seal = _read_json(output / "input-seal.json")
    readback = json.loads(readback_raw)
    expected = {
        "schema": "entry-lateral-student-input-seal-v1",
        "case_count": readback["case_count"],
        "background_count": readback["background_count"],
        "case_hashes": readback["case_hashes"],
        "manifest": {"path": "manifest.json", "sha256": sha256_bytes((output / "manifest.json").read_bytes())},
        "plan": {"path": "plan.json", "sha256": sha256_bytes(plan_raw)},
    }
    if seal != expected:
        raise ValueError("student input seal references/counts differ from verified disk readback")
    return sha256_bytes(seal_raw)


def generate(evidence: Path, plan_path: Path, output: Path, *, dry_run: bool = False) -> dict[str, Any]:
    plan_raw, plan = _load_plan(plan_path)
    output = output.expanduser().absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"create-only output path already exists: {output}")
    prepared = _prepare(evidence, plan_raw, plan)
    summary = {"schema": SCHEMA, "output": str(output), "case_count": len(prepared["rows"]), "background_count": len(prepared["backgrounds"]), "panel_counts": prepared["panel_counts"], "plan_sha256": sha256_bytes(plan_raw), "dry_run": dry_run}
    if dry_run:
        return summary
    output.mkdir(parents=True, exist_ok=False)
    (output / "scenarios").mkdir()
    _write_new(output / "plan.json", plan_raw)
    for relative, data in sorted(prepared["scenario_files"].items()):
        _write_new(output / relative, data)
    _write_new(output / "origin-exclusion.json", prepared["receipt_raw"])
    _write_new(output / "manifest.json", prepared["manifest_raw"])
    readback, readback_raw = _verify_material(output, prepared)
    _write_new(output / "readback.json", readback_raw)
    seal = {
        "schema": "entry-lateral-student-input-seal-v1",
        "case_count": readback["case_count"],
        "background_count": readback["background_count"],
        "case_hashes": readback["case_hashes"],
        "manifest": {"path": "manifest.json", "sha256": sha256_bytes((output / "manifest.json").read_bytes())},
        "plan": {"path": "plan.json", "sha256": sha256_bytes((output / "plan.json").read_bytes())},
    }
    _write_new(output / "input-seal.json", json_bytes(seal))
    summary.update({"input_seal_sha256": _verify_seal(output, readback_raw, plan_raw), "manifest_sha256": readback["manifest_sha256"], "dry_run": False})
    return summary


def verify(evidence: Path, plan_path: Path, output: Path) -> dict[str, Any]:
    output = output.expanduser().absolute()
    if output.is_symlink() or not output.is_dir():
        raise ValueError(f"expected a regular student roster directory: {output}")
    output = output.resolve(strict=True)
    plan_raw, plan = _load_plan(plan_path)
    prepared = _prepare(evidence, plan_raw, plan)
    readback, readback_raw = _verify_material(output, prepared)
    stored_raw, stored = _read_json(output / "readback.json")
    if stored_raw != readback_raw or stored != readback:
        raise ValueError("stored student readback differs from fresh disk verification")
    seal_sha256 = _verify_seal(output, readback_raw, plan_raw)
    return {
        "schema": SCHEMA,
        "status": "verified",
        "output": str(output),
        "case_count": readback["case_count"],
        "background_count": readback["background_count"],
        "panel_counts": readback["panel_counts"],
        "input_seal_sha256": seal_sha256,
        "manifest_sha256": readback["manifest_sha256"],
        "all_direct_and_reflected_origin_twins": 0,
        "physical_normalization_overlaps": 0,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("generate", "verify"):
        child = subparsers.add_parser(command)
        child.add_argument("--evidence", type=Path, required=True)
        child.add_argument("--plan", type=Path, required=True, help="prospective sealed panel plan JSON")
        child.add_argument("--output", type=Path, required=True)
        if command == "generate":
            child.add_argument("--dry-run", action="store_true", help="prepare and audit without writing files")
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
        print(f"entry lateral student roster: error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
