"""Capture the ordinary native transfer controller on a sealed route set.

The simulator is built from the corrected signed-elevation study's archived
source. The output-local Rust runner retains its ordinary schedule and adds a
route-id entrypoint for the mixed-transfer panel and regression routes.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import gzip
import hashlib
import importlib.util
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import subprocess
import tarfile
from typing import Any


MAIN = Path("/home/bryan/code/powered-descent-lab")
COURSE = MAIN / "outputs/course-planner"
DEFAULT_RUN = COURSE / "physical-mixed.Cq1i1xlu"
FLAT_STUDY = COURSE / "native-transfer-rl.3ipVD1vb"
SIGNED_STUDY = COURSE / "signed-elevation-20261124-corrected"
RUNNER_TEMPLATE = SIGNED_STUDY / "build-tree/experiments/signed-elevation-probe"
ROUTE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
ANCHOR_LABELS = (
    "flat-400",
    "flat-800",
    "flat-1200",
    "signed-uphill-800",
    "signed-downhill-800",
)
EXPECTED_CHECKPOINTS = {
    "A-419", "A-773", "A-947",
    "B-419", "B-773", "B-947",
    "C-419", "C-773", "C-947",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(path.read_bytes())


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n").encode()


def write_new(path: Path, value: Any) -> None:
    write_bytes_new(path, json_bytes(value))


def write_bytes_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
            raise FileExistsError(f"create-only output differs: {path}")
        return
    with path.open("xb") as stream:
        stream.write(data)


def copy_new(source: Path, dest: Path, expected_sha256: str | None = None) -> str:
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"source must be a regular file: {source}")
    digest = sha256_file(source)
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError(f"source hash changed: {source}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if dest.is_symlink() or not dest.is_file() or sha256_file(dest) != digest:
            raise FileExistsError(f"create-only destination differs: {dest}")
    else:
        with source.open("rb") as src, dest.open("xb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
    return digest


def extract_source_archive(archive_path: Path, dest: Path) -> None:
    if dest.exists():
        raise FileExistsError(f"refusing to extract over existing directory: {dest}")
    dest.mkdir(parents=True)
    with tarfile.open(archive_path, "r:") as archive:
        for member in archive.getmembers():
            relative = PurePosixPath(member.name)
            if relative.is_absolute() or ".." in relative.parts or member.issym() or member.islnk():
                raise ValueError(f"unsafe baseline source archive member: {member.name}")
            target = dest.joinpath(*relative.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError(f"unreadable baseline source archive member: {member.name}")
                with target.open("xb") as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
                target.chmod(member.mode & 0o777)
            else:
                raise ValueError(f"unsupported baseline source archive member: {member.name}")


def patch_existing_copy(path: Path, expected_original: bytes, replacement: bytes) -> None:
    current = path.read_bytes()
    if current == replacement:
        return
    if current != expected_original:
        raise ValueError(f"output-local patch input differs from expected archive copy: {path}")
    path.write_bytes(replacement)


def apply_runner_overlay(build_tree: Path) -> dict[str, Any]:
    workspace_manifest = build_tree / "Cargo.toml"
    workspace_before = workspace_manifest.read_bytes()
    workspace_text = workspace_before.decode()
    member = '  "experiments/signed-elevation-probe",\n'
    workspace_after = workspace_before
    if member not in workspace_text:
        anchor = '  "examples/coast-ignite-policy",\n'
        if workspace_text.count(anchor) != 1:
            raise ValueError("baseline Cargo workspace has no unique runner member insertion point")
        workspace_after = workspace_text.replace(anchor, anchor + member).encode()
        patch_existing_copy(workspace_manifest, workspace_before, workspace_after)

    runner_dir = build_tree / "experiments/signed-elevation-probe"
    runner_dir.mkdir(parents=True, exist_ok=True)
    runner_cargo = RUNNER_TEMPLATE / "Cargo.toml"
    copy_new(runner_cargo, runner_dir / "Cargo.toml")
    source_main = RUNNER_TEMPLATE / "src/main.rs"
    original = source_main.read_text()
    patched = original

    scope_old = '''    let mut inputs = vec![
        root.join("protocol.json"),
        root.join("protocol.md"),
        root.join("input_manifest.json"),
        case_path.to_path_buf(),
    ];'''
    scope_new = '''    let mut inputs = vec![
        root.join("protocol.json"),
        root.join("protocol.md"),
        root.join("input_manifest.json"),
        root.join("routes.json"),
        root.join("freeze.json"),
        root.join("anchor-plan.json"),
        root.join("ordinary-source-delta.json"),
        case_path.to_path_buf(),
    ];'''
    if patched.count(scope_old) != 1:
        raise ValueError("restored runner evidence-scope patch point is not unique")
    patched = patched.replace(scope_old, scope_new)

    setter_old = '''    let no_setter_at_or_after_terminal_selection =
        agent
            .first_terminal_selection_tick
            .is_some_and(|terminal_tick| {
                agent.decisions.iter().all(|decision| {
                    decision.tick < terminal_tick
                        || (decision.tick == terminal_tick
                            && decision.terminal_due_before_update
                            && !decision.setter_called
                            && decision.applied_multiplier.is_none())
                })
            });'''
    setter_new = '''    let no_setter_at_or_after_terminal_selection =
        matches!(schedule, Schedule::Ordinary) && agent.decisions.is_empty();'''
    if patched.count(setter_old) != 1:
        raise ValueError("restored runner ordinary-proof patch point is not unique")
    patched = patched.replace(setter_old, setter_new)

    ordinary_function = '''fn run_ordinary(case_name: &str) -> Result<(), String> {
    if case_name.is_empty()
        || !case_name
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.'))
    {
        return Err("ordinary route id contains unsupported characters".to_owned());
    }
    let root = output_root()?;
    let output_dir = root.join("runs").join(case_name).join("ordinary");
    let summary = run_final_cell(case_name, Schedule::Ordinary, &output_dir)?;
    write_json_new(&output_dir.join("receipt.json"), &summary)?;
    println!(
        "ordinary captured: {} verified_landing={}",
        case_name, summary["complete_target_landing_claim"]
    );
    Ok(())
}

'''
    if patched.count("fn main() -> Result<(), String> {") != 1:
        raise ValueError("restored runner main insertion point is not unique")
    patched = patched.replace("fn main() -> Result<(), String> {", ordinary_function + "fn main() -> Result<(), String> {")

    main_old = '''    match mode.as_str() {
        "preflight" => run_preflight(),
        "final" => run_final(),
        other => Err(format!("unknown mode {other}; use preflight or final")),
    }'''
    main_new = '''    match mode.as_str() {
        "preflight" => run_preflight(),
        "final" => run_final(),
        "ordinary" => {
            let case_name = env::args()
                .nth(2)
                .ok_or_else(|| "ordinary mode requires one route id".to_owned())?;
            if env::args().nth(3).is_some() {
                return Err("ordinary mode accepts exactly one route id".to_owned());
            }
            run_ordinary(&case_name)
        }
        other => Err(format!("unknown mode {other}; use preflight, final, or ordinary")),
    }'''
    if patched.count(main_old) != 1:
        raise ValueError("restored runner command-line patch point is not unique")
    patched = patched.replace(main_old, main_new)

    source_dir = runner_dir / "src"
    source_dir.mkdir(parents=True, exist_ok=True)
    output_main = source_dir / "main.rs"
    write_bytes_new(output_main, patched.encode())
    return {
        "workspace_cargo_toml_sha256": sha256_file(workspace_manifest),
        "runner_cargo_toml_sha256": sha256_file(runner_dir / "Cargo.toml"),
        "runner_template_main_sha256": sha256_file(source_main),
        "runner_main_sha256": sha256_file(output_main),
        "runner_overlay": "output-local ordinary route-id entrypoint over restored signed-elevation runner",
        "patches": [
            "bind routes, freeze, anchor plan and source delta into evaluator evidence scope",
            "accept zero setter decisions as the ordinary no-setter proof even for a nonlanding",
            "add an ordinary route-id entrypoint using the runner's native capture and reconstruction path",
        ],
        "simulator_source_changed": False,
        "tracked_controller_changed": False,
    }


def scenario_geometry(scenario: dict[str, Any]) -> tuple[float, float]:
    route = scenario["mission"]["transfer_route"]
    pads = {pad["id"]: pad for pad in scenario["world"]["landing_pads"]}
    source = pads[route["source_pad_id"]]
    target = pads[route["target_pad_id"]]
    return (
        abs(float(target["center_x_m"]) - float(source["center_x_m"])),
        float(target["surface_y_m"]) - float(source["surface_y_m"]),
    )


def load_native_identity(path: Path) -> dict[str, Any]:
    spec = importlib.util.spec_from_file_location("pd_coast_native", path)
    if spec is None or spec.loader is None:
        raise ValueError(f"cannot load frozen physical runtime: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    identity = json.loads(module.source_identity_json())
    if not isinstance(identity, dict) or not isinstance(identity.get("source_files"), list):
        raise ValueError("frozen physical runtime has no source-file identity")
    return identity


def relative_source_path(path: Path) -> Path | None:
    indexes = [index for index, part in enumerate(path.parts) if part == "source"]
    if not indexes:
        return None
    suffix = path.parts[indexes[-1] + 1 :]
    return Path(*suffix) if suffix else None


def compare_frozen_sources(freeze: dict[str, Any], source_root: Path) -> dict[str, Any]:
    native = freeze["native"]
    runtime_path = Path(native["path"]).resolve(strict=True)
    runtime_hash = sha256_file(runtime_path)
    if runtime_hash != native["sha256"]:
        raise ValueError("frozen physical runtime differs from freeze.json")
    identity = load_native_identity(runtime_path)
    comparisons = []
    for item in identity["source_files"]:
        path = Path(item["path"]).resolve(strict=True)
        current_hash = sha256_file(path)
        if current_hash != item["sha256"]:
            raise ValueError(f"frozen runtime source identity drift: {path}")
        relative = relative_source_path(path)
        baseline = source_root / relative if relative is not None else None
        baseline_hash = sha256_file(baseline) if baseline and baseline.is_file() else None
        comparisons.append({
            "runtime_path": str(path),
            "relative_path": relative.as_posix() if relative else None,
            "runtime_sha256": current_hash,
            "baseline_archive_sha256": baseline_hash,
            "same_bytes": baseline_hash == current_hash if baseline_hash is not None else None,
        })
    controller_rows = [
        row for row in comparisons
        if row["relative_path"] and row["relative_path"].startswith("pd-control/")
    ]
    if not controller_rows:
        raise ValueError("frozen runtime identity does not expose pd-control source")
    return {
        "schema": "physical-reference-ordinary-source-delta-v1",
        "baseline_source_archive": str(SIGNED_STUDY / "source.tar"),
        "baseline_source_archive_sha256": sha256_file(SIGNED_STUDY / "source.tar"),
        "baseline_source_commit": "b219fa1956c0fc2031a9a61b80f2b85433d49011",
        "baseline_source_tree": "efdcc0ba4f5715a43bbe367113f53031b1129e59",
        "frozen_physical_runtime": str(runtime_path),
        "frozen_physical_runtime_sha256": runtime_hash,
        "native_source_identity": identity,
        "source_file_comparison": comparisons,
        "pd_control_source_file_count": len(controller_rows),
        "pd_control_source_bytes_equal": all(row["same_bytes"] is True for row in controller_rows),
        "runtime_only_or_different_files": [row for row in comparisons if row["same_bytes"] is not True],
        "interpretation": (
            "The ordinary baseline is compiled from the restored signed-elevation source archive. "
            "This compares files named by the frozen learned runtime with that archive. Controller "
            "source equality is separate from experiment adapter and runtime differences."
        ),
    }


def validate_inputs(run_root: Path, ordinary_root: Path) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    routes_path = run_root / "routes.json"
    freeze_path = run_root / "freeze.json"
    routes_bytes = routes_path.read_bytes()
    freeze_bytes = freeze_path.read_bytes()
    routes = json.loads(routes_bytes)
    freeze = json.loads(freeze_bytes)
    if not isinstance(routes, list) or len(routes) != 102:
        raise ValueError("expected the 72-route panel plus 30 regression routes")
    routes_hash = sha256_bytes(routes_bytes)
    freeze_hash = sha256_bytes(freeze_bytes)
    if freeze.get("routes_sha256") != routes_hash:
        raise ValueError("freeze.json does not bind the supplied routes.json bytes")
    native = freeze.get("native")
    if not isinstance(native, dict) or sha256_file(Path(native["path"])) != native["sha256"]:
        raise ValueError("freeze.json native runtime identity does not verify")
    qualification_path = Path(native["path"]).resolve().parent / "qualification.json"
    if sha256_file(qualification_path) != freeze.get("qualification_sha256"):
        raise ValueError("freeze.json does not bind its physical-reference qualification")
    checkpoints = freeze.get("checkpoints")
    if not isinstance(checkpoints, dict) or set(checkpoints) != EXPECTED_CHECKPOINTS:
        raise ValueError("freeze.json does not seal all nine final fits")
    for name, checkpoint in checkpoints.items():
        for path_key, hash_key in (("path", "sha256"), ("actor_path", "actor_sha256")):
            path = Path(checkpoint[path_key])
            if path.is_symlink() or not path.is_file() or sha256_file(path) != checkpoint[hash_key]:
                raise ValueError(f"sealed checkpoint identity differs: {name} {path_key}")

    normalized = []
    seen_ids: set[str] = set()
    seen_scenarios: set[str] = set()
    for route in routes:
        if not isinstance(route, dict) or not isinstance(route.get("id"), str) or not ROUTE_ID.fullmatch(route["id"]):
            raise ValueError("route manifest has an invalid route id")
        if route["id"] in seen_ids:
            raise ValueError(f"duplicate route id: {route['id']}")
        seen_ids.add(route["id"])
        scenario_path = Path(route["scenario"])
        if scenario_path.is_symlink() or not scenario_path.is_file():
            raise ValueError(f"route scenario is missing or unsafe: {scenario_path}")
        resolved = scenario_path.resolve(strict=True)
        scenario_hash = sha256_file(resolved)
        if scenario_hash != route.get("scenario_sha256"):
            raise ValueError(f"scenario hash differs from frozen route row: {route['id']}")
        if str(resolved) in seen_scenarios:
            raise ValueError(f"scenario file is reused: {route['id']}")
        seen_scenarios.add(str(resolved))
        distance, elevation = scenario_geometry(read_json(resolved))
        if not math.isclose(distance, float(route["distance_m"]), abs_tol=1e-6):
            raise ValueError(f"scenario horizontal distance differs from route row: {route['id']}")
        if not math.isclose(elevation, float(route["elevation_m"]), abs_tol=1e-6):
            raise ValueError(f"scenario signed elevation differs from route row: {route['id']}")
        normalized.append(dict(route, scenario=str(resolved)))

    groups = Counter(route["group"] for route in normalized)
    if groups != Counter({"panel": 72, "regression": 30}) or len(seen_scenarios) != 102:
        raise ValueError(f"unexpected route inventory: groups={dict(groups)} scenarios={len(seen_scenarios)}")
    ordinary_root.mkdir(parents=True, exist_ok=True)
    copy_new(routes_path, ordinary_root / "routes.json", routes_hash)
    copy_new(freeze_path, ordinary_root / "freeze.json", freeze_hash)
    for route in normalized:
        copy_new(
            Path(route["scenario"]),
            ordinary_root / "inputs" / f"{route['id']}.json",
            route["scenario_sha256"],
        )
    return normalized, freeze, {
        "routes_sha256": routes_hash,
        "freeze_sha256": freeze_hash,
        "groups": dict(groups),
        "route_count": len(normalized),
    }


def read_anchor_reference(label: str) -> dict[str, Any]:
    if label.startswith("flat-"):
        distance = int(label.split("-")[1])
        archive_path = FLAT_STUDY / "evidence" / f"qual-fixed-1.0-{distance}.tar.gz"
        with tarfile.open(archive_path, "r:gz") as archive:
            names = set(archive.getnames())
            required = {"scenario.json", "evaluation.json", "outcome.json", "proof.json"}
            if not required.issubset(names):
                raise ValueError(f"flat anchor archive lacks required members: {archive_path}")
            data = {}
            for name in required:
                stream = archive.extractfile(name)
                if stream is None:
                    raise ValueError(f"flat anchor archive member is unreadable: {name}")
                data[name[:-5] if name.endswith(".json") else name] = json.load(stream)
        return {
            "label": label,
            "source_path": str(archive_path),
            "source_sha256": sha256_file(archive_path),
            "scenario": data["scenario"],
            "evaluation": data["evaluation"],
            "outcome": data["outcome"],
            "proof": data["proof"],
        }

    case_name = "uphill_15deg" if label == "signed-uphill-800" else "downhill_15deg"
    directory = SIGNED_STUDY / "runs" / case_name / "ordinary"
    evaluation = read_json(directory / "evaluation.json")
    summary = read_json(directory / "summary.json")
    return {
        "label": label,
        "source_path": str(directory / "evaluation.json"),
        "source_sha256": sha256_file(directory / "evaluation.json"),
        "scenario": evaluation["scenario"],
        "evaluation": evaluation,
        "outcome": None,
        "proof": {
            "integrity_passed": summary["integrity_passed"],
            "physical_replay": summary["physical_prefix_verified"] and summary["complete_episode_verified"],
            "controller_reconstruction": summary["controller_reconstruction_passed"],
            "neutral_replay_passes": 3,
        },
    }


def evaluation_parts(evaluation: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    execution = evaluation["execution"]
    episode = execution["episode"]
    run = episode["run"]
    return run["manifest"], execution.get("controller_updates", []), run


def phase_summary(updates: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int | None]:
    phases = []
    handoff_tick = None
    previous = object()
    for update in updates:
        frame = update["frame"]
        metrics = frame.get("metrics", {})
        phase = metrics.get("transfer.phase", frame.get("phase"))
        if phase != previous:
            phases.append({"tick": update["physics_step"], "phase": phase})
            previous = phase
        if phase == "terminal" and handoff_tick is None:
            handoff_tick = int(update["physics_step"])
    return phases, handoff_tick


def command_digest(evaluation: dict[str, Any]) -> str:
    _, _, run = evaluation_parts(evaluation)
    actions = run.get("actions")
    if not isinstance(actions, list) or not actions:
        raise ValueError("native evaluation has no complete action tape")
    digest = hashlib.sha256()
    for action in actions:
        command = action["command"]
        digest.update(struct.pack(
            "<Qdd",
            int(action["physics_step"]),
            float(command["throttle_frac"]),
            float(command["target_attitude_rad"]),
        ))
    return digest.hexdigest()


def physical_metrics(evaluation: dict[str, Any]) -> dict[str, Any]:
    manifest, updates, _ = evaluation_parts(evaluation)
    summary = manifest["summary"]
    landing = summary.get("landing")
    phases, handoff_tick = phase_summary(updates)
    return {
        "physical_outcome": manifest["physical_outcome"],
        "mission_outcome": manifest["mission_outcome"],
        "verified_landing": bool(evaluation.get("verified_target_landing")),
        "fuel_kg": float(summary["fuel_used_kg"]),
        "fuel_remaining_kg": float(summary["fuel_remaining_kg"]),
        "time_s": float(manifest["sim_time_s"]),
        "abs_center_m": abs(float(landing["touchdown_center_offset_m"])) if landing else None,
        "phase_boundaries": phases,
        "handoff_tick": handoff_tick,
    }


def expected_anchor_routes(routes: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    matches = {}
    used_routes = set()
    for label in ANCHOR_LABELS:
        reference = read_anchor_reference(label)
        route = next(
            (candidate for candidate in routes if read_json(Path(candidate["scenario"])) == reference["scenario"]),
            None,
        )
        if route is None:
            raise ValueError(f"route manifest omits qualified anchor {label}")
        if route["id"] in used_routes:
            raise ValueError(f"one route matches more than one qualified anchor: {route['id']}")
        used_routes.add(route["id"])
        reference["route"] = route
        matches[label] = reference
    return matches


def anchor_plan(routes: list[dict[str, Any]]) -> dict[str, Any]:
    references = expected_anchor_routes(routes)
    return {
        "schema": "physical-reference-ordinary-anchor-plan-v1",
        "all_five_required": True,
        "anchors": [
            {
                "label": label,
                "route_id": reference["route"]["id"],
                "scenario_sha256": reference["route"]["scenario_sha256"],
                "reference_path": reference["source_path"],
                "reference_sha256": reference["source_sha256"],
                "comparison": [
                    "full action tape", "command digest", "physical and mission outcome",
                    "fuel", "time", "center error", "phase boundaries", "terminal handoff tick",
                ],
            }
            for label, reference in references.items()
        ],
    }


def prepare_output(run_root: Path, ordinary_root: Path, routes: list[dict[str, Any]], freeze: dict[str, Any], identity: dict[str, Any]) -> dict[str, Any]:
    archive = SIGNED_STUDY / "source.tar"
    signed_protocol = read_json(SIGNED_STUDY / "protocol.json")
    archive_hash = sha256_file(archive)
    if archive_hash != signed_protocol["source"]["archive_sha256"]:
        raise ValueError("signed-elevation source archive differs from its retained protocol")
    copy_new(archive, ordinary_root / "source.tar", archive_hash)

    source_root = ordinary_root / "source"
    if not source_root.exists():
        extract_source_archive(archive, source_root)
    elif not (source_root / "Cargo.toml").is_file():
        raise ValueError("incomplete output-local source extraction")
    build_tree = ordinary_root / "build-tree"
    if not build_tree.exists():
        extract_source_archive(archive, build_tree)
    elif not (build_tree / "Cargo.toml").is_file():
        raise ValueError("incomplete output-local build-tree extraction")

    overlay = apply_runner_overlay(build_tree)
    source_delta = compare_frozen_sources(freeze, source_root)
    write_new(ordinary_root / "ordinary-source-delta.json", source_delta)
    script_snapshot = ordinary_root / "prepare_inputs.py"
    if not script_snapshot.exists():
        copy_new(Path(__file__), script_snapshot, sha256_file(Path(__file__)))
    elif script_snapshot.is_symlink() or not script_snapshot.is_file():
        raise ValueError("run-bound preparation script snapshot is missing or unsafe")
    write_new(ordinary_root / "anchor-plan.json", anchor_plan(routes))

    protocol = {
        "schema": "physical-reference-ordinary-run-v1",
        "question": "How does the frozen ordinary TransferPdgController perform on the exact panel and regression routes?",
        "ordinary_controller": "pd_control::TransferPdgController::default() with the embedded native terminal controller; no setter or ML action",
        "source": {
            "study": str(SIGNED_STUDY),
            "source_archive_sha256": archive_hash,
            "source_commit": signed_protocol["source"]["commit"],
            "source_tree": signed_protocol["source"]["tree"],
        },
        "frozen_physical_runtime": freeze["native"],
        "routes_sha256": identity["routes_sha256"],
        "freeze_sha256": identity["freeze_sha256"],
        "route_count": identity["route_count"],
        "groups": identity["groups"],
        "proof_contract": {
            "evaluator_integrity": True,
            "complete_physical_replay": True,
            "two_additional_neutral_replay_passes": True,
            "fresh_controller_reconstruction": True,
            "full_native_action_tape_and_state_trace": True,
            "landing_requires_target_physical_outcome_and_mission_success": True,
        },
        "command_digest": "SHA-256 over native actions: little-endian u64 physics_step, little-endian f64 throttle_frac, little-endian f64 target_attitude_rad",
        "create_only": True,
    }
    write_new(ordinary_root / "protocol.json", protocol)
    write_bytes_new(
        ordinary_root / "protocol.md",
        (
            "# Ordinary transfer baseline\n\n"
            "This run uses the original TransferPdgController::default() from the restored "
            "signed-elevation source archive. The output-local Rust runner invokes its ordinary "
            "no-setter schedule on each supplied scenario. It records the full native evaluation, "
            "then requires evaluator integrity, complete replay, two additional replay checks, and "
            "fresh controller reconstruction. Physical/mission landing is reported separately from "
            "proof completeness.\n\n"
            "The sealed parent routes.json and freeze.json are copied byte-for-byte and bound into "
            "every capture's evaluator evidence scope. No scenario is regenerated. Each route gets "
            "a create-only capture directory, proof archive, and compact receipt.\n"
        ).encode(),
    )
    route_manifest = {
        "schema": "physical-reference-ordinary-input-manifest-v1",
        "routes_path": str(run_root / "routes.json"),
        "routes_sha256": identity["routes_sha256"],
        "freeze_path": str(run_root / "freeze.json"),
        "freeze_sha256": identity["freeze_sha256"],
        "source_archive_sha256": archive_hash,
        "frozen_runtime_sha256": freeze["native"]["sha256"],
        "routes": [
            {
                "id": route["id"],
                "group": route["group"],
                "distance_m": route["distance_m"],
                "elevation_m": route["elevation_m"],
                "scenario_sha256": route["scenario_sha256"],
            }
            for route in routes
        ],
    }
    write_new(ordinary_root / "input_manifest.json", route_manifest)
    return overlay


def build_runner(ordinary_root: Path, workers: int) -> tuple[Path, dict[str, Any]]:
    build_tree = ordinary_root / "build-tree"
    target = ordinary_root / "target"
    binary = target / "release/signed-elevation-probe"
    if not binary.exists():
        command = [
            "rtk", "proxy", "cargo", "build", "--release", "--offline",
            "--manifest-path", str(build_tree / "experiments/signed-elevation-probe/Cargo.toml"),
            "--target-dir", str(target),
        ]
        env = dict(os.environ, CARGO_BUILD_JOBS=str(workers), CARGO_INCREMENTAL="0")
        completed = subprocess.run(command, cwd=build_tree, env=env, text=True, capture_output=True)
        log_path = ordinary_root / "build.log"
        with log_path.open("xb") as stream:
            stream.write((completed.stdout + completed.stderr).encode())
        if completed.returncode:
            raise RuntimeError(f"ordinary runner build failed; see {log_path}")
    if not binary.is_file():
        raise FileNotFoundError("ordinary runner binary was not produced")

    overlay = read_json(ordinary_root / "build_overlay.json") if (ordinary_root / "build_overlay.json").exists() else {}
    return binary, overlay


def write_build_overlay(ordinary_root: Path, overlay: dict[str, Any]) -> None:
    build_tree = ordinary_root / "build-tree"
    value = {
        "schema": "physical-reference-ordinary-build-overlay-v1",
        "baseline_source_archive_sha256": sha256_file(ordinary_root / "source.tar"),
        "workspace_and_runner": overlay,
        "build_tree_cargo_toml_sha256": sha256_file(build_tree / "Cargo.toml"),
        "build_tree_cargo_lock_sha256": sha256_file(build_tree / "Cargo.lock"),
        "runner_cargo_toml_sha256": sha256_file(build_tree / "experiments/signed-elevation-probe/Cargo.toml"),
        "runner_source_sha256": sha256_file(build_tree / "experiments/signed-elevation-probe/src/main.rs"),
        "simulator_source_changed": False,
        "tracked_controller_changed": False,
    }
    write_new(ordinary_root / "build_overlay.json", value)


def run_one(binary: Path, ordinary_root: Path, route: dict[str, Any]) -> None:
    capture = ordinary_root / "runs" / route["id"] / "ordinary"
    if (capture / "receipt.json").is_file():
        return
    if capture.exists() and any(capture.iterdir()):
        raise FileExistsError(f"partial create-only route output exists: {capture}")
    result = subprocess.run(
        [str(binary), "ordinary", route["id"]],
        cwd=ordinary_root,
        text=True,
        capture_output=True,
    )
    if result.returncode:
        log = ordinary_root / "logs" / f"{route['id']}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("xb") as stream:
            stream.write((result.stdout + result.stderr).encode())
        raise RuntimeError(f"ordinary route capture failed: {route['id']} (see {log})")


def write_or_check(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
            raise FileExistsError(f"create-only result differs: {path}")
        return
    with path.open("xb") as stream:
        stream.write(data)


def make_archive(path: Path, members: dict[str, bytes], proof: dict[str, Any]) -> None:
    proof_bytes = json_bytes(proof)
    expected = dict(members)
    expected["proof.json"] = proof_bytes
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        with tarfile.open(path, "r:gz") as archive:
            names = set(archive.getnames())
            if names != set(expected):
                raise ValueError(f"existing archive member set differs: {path}")
            for name, data in expected.items():
                stream = archive.extractfile(name)
                if stream is None or stream.read() != data:
                    raise ValueError(f"existing archive member differs: {path}:{name}")
        return
    with path.open("xb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=5, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w") as archive:
                for name, data in sorted(expected.items()):
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    info.mode = 0o644
                    info.mtime = 0
                    archive.addfile(info, io.BytesIO(data))


def verify_capture(route: dict[str, Any], ordinary_root: Path) -> dict[str, Any]:
    route_id = route["id"]
    capture = ordinary_root / "runs" / route_id / "ordinary"
    names = ("evaluation.json", "summary.json", "observations.json", "setter_decisions.json", "receipt.json")
    paths = {name: capture / name for name in names}
    for path in paths.values():
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"incomplete ordinary capture for {route_id}: {path.name}")
    evaluation = read_json(paths["evaluation.json"])
    summary = read_json(paths["summary.json"])
    decisions = read_json(paths["setter_decisions.json"])
    route_copy = next(row for row in read_json(ordinary_root / "routes.json") if row["id"] == route_id)
    freeze = read_json(ordinary_root / "freeze.json")
    scenario_path = ordinary_root / "inputs" / f"{route_id}.json"
    scenario = read_json(scenario_path)

    if sha256_file(scenario_path) != route["scenario_sha256"] or scenario != read_json(Path(route["scenario"])):
        raise ValueError(f"ordinary route scenario changed: {route_id}")
    if evaluation.get("scenario") != scenario:
        raise ValueError(f"captured scenario differs from frozen input: {route_id}")
    if any(route_copy.get(key) != route.get(key) for key in route_copy):
        raise ValueError(f"captured route identity differs from routes.json: {route_id}")
    if evaluation.get("integrity_passed") is not True:
        raise ValueError(f"evaluator integrity failed: {route_id}")
    replay = evaluation.get("replay")
    if not isinstance(replay, dict) or replay.get("physical_prefix_verified") is not True or replay.get("complete_episode_verified") is not True:
        raise ValueError(f"complete physical replay failed: {route_id}")
    if summary.get("integrity_passed") is not True or summary.get("complete_episode_verified") is not True:
        raise ValueError(f"summary replay/integrity flags failed: {route_id}")
    if summary.get("additional_replay_passes") != 2 or summary.get("additional_replay_passes_match") is not True:
        raise ValueError(f"three native replay assessments did not match: {route_id}")
    if summary.get("controller_reconstruction_passed") is not True:
        raise ValueError(f"fresh controller reconstruction failed: {route_id}")
    if summary.get("evidence_before_equals_after") is not True:
        raise ValueError(f"captured input evidence changed during evaluation: {route_id}")
    if decisions or summary.get("setter_decisions"):
        raise ValueError(f"ordinary run unexpectedly called the experimental setter: {route_id}")
    if summary.get("no_setter_at_or_after_terminal_selection") is not True:
        raise ValueError(f"ordinary no-setter proof failed: {route_id}")

    metrics = physical_metrics(evaluation)
    digest = command_digest(evaluation)
    runner_receipt = read_json(paths["receipt.json"])
    if summary.get("action_sha256") != digest or runner_receipt.get("action_sha256") != digest:
        raise ValueError(f"command digest differs from full native action tape: {route_id}")
    if runner_receipt.get("complete_target_landing_claim") != metrics["verified_landing"]:
        raise ValueError(f"landing claim differs from physical and mission outcomes: {route_id}")

    members = {
        **{name: path.read_bytes() for name, path in paths.items()},
        "scenario.json": scenario_path.read_bytes(),
        "route.json": json_bytes(route_copy),
        "routes.json": (ordinary_root / "routes.json").read_bytes(),
        "freeze.json": (ordinary_root / "freeze.json").read_bytes(),
    }
    member_hashes = {name: sha256_bytes(data) for name, data in members.items()}
    proof = {
        "schema": "ordinary-transfer-route-proof-v1",
        "route_id": route_id,
        "route_group": route["group"],
        "scenario_sha256": route["scenario_sha256"],
        "routes_sha256": sha256_file(ordinary_root / "routes.json"),
        "freeze_sha256": sha256_file(ordinary_root / "freeze.json"),
        "native_runtime_sha256": freeze["native"]["sha256"],
        "baseline_source_archive_sha256": sha256_file(ordinary_root / "source.tar"),
        "verified_landing": metrics["verified_landing"],
        "integrity_passed": True,
        "physical_replay": True,
        "controller_reconstruction": True,
        "neutral_replay_passes": 3,
        "commands_sha256": digest,
        "member_sha256": member_hashes,
    }
    archive_path = ordinary_root / "archives" / f"{route_id}.tar.gz"
    make_archive(archive_path, members, proof)
    row = {
        "id": route_id,
        "group": route["group"],
        "block": route.get("block"),
        "distance_m": float(route["distance_m"]),
        "elevation_m": float(route["elevation_m"]),
        "scenario_sha256": route["scenario_sha256"],
        **metrics,
        "command_sha256": digest,
        "integrity_passed": True,
        "physical_replay": True,
        "controller_reconstruction": True,
        "neutral_replay_passes": 3,
        "capture_directory": str(capture),
        "archive": str(archive_path),
        "archive_sha256": sha256_file(archive_path),
        "proof_sha256": sha256_bytes(json_bytes(proof)),
        "evaluation_sha256": sha256_file(paths["evaluation.json"]),
        "capture_receipt_sha256": sha256_file(paths["receipt.json"]),
    }
    write_or_check(capture / "ordinary-route-receipt.json", json_bytes(row))
    return row


def compare_anchor(route: dict[str, Any], captured_row: dict[str, Any], reference: dict[str, Any], ordinary_root: Path) -> dict[str, Any]:
    old_evaluation = reference["evaluation"]
    old_metrics = physical_metrics(old_evaluation)
    new_metrics = {key: captured_row[key] for key in old_metrics}
    old_actions = evaluation_parts(old_evaluation)[2]["actions"]
    new_evaluation = read_json(ordinary_root / "runs" / route["id"] / "ordinary/evaluation.json")
    new_actions = evaluation_parts(new_evaluation)[2]["actions"]
    old_hash = command_digest(old_evaluation)
    return {
        "label": reference["label"],
        "route_id": route["id"],
        "scenario_sha256": route["scenario_sha256"],
        "reference_path": reference["source_path"],
        "reference_sha256": reference["source_sha256"],
        "old_command_sha256": old_hash,
        "new_command_sha256": captured_row["command_sha256"],
        "old_command_count": len(old_actions),
        "full_action_tape_equal": old_actions == new_actions,
        "metrics_equal": old_metrics == new_metrics,
        "outcome_equal": old_metrics["physical_outcome"] == new_metrics["physical_outcome"],
        "mission_equal": old_metrics["mission_outcome"] == new_metrics["mission_outcome"],
        "fuel_equal": old_metrics["fuel_kg"] == new_metrics["fuel_kg"],
        "time_equal": old_metrics["time_s"] == new_metrics["time_s"],
        "center_error_equal": old_metrics["abs_center_m"] == new_metrics["abs_center_m"],
        "phase_boundaries_equal": old_metrics["phase_boundaries"] == new_metrics["phase_boundaries"],
        "handoff_tick_equal": old_metrics["handoff_tick"] == new_metrics["handoff_tick"],
        "full_command_hash_equal": old_hash == captured_row["command_sha256"],
    }


def verify_anchor_set(routes: list[dict[str, Any]], ordinary_root: Path) -> dict[str, Any]:
    rows = []
    for label, reference in expected_anchor_routes(routes).items():
        route = reference["route"]
        capture = verify_capture(route, ordinary_root)
        row = compare_anchor(route, capture, reference, ordinary_root)
        row["exact_anchor_match"] = all(
            row[key] for key in (
                "full_action_tape_equal", "metrics_equal", "outcome_equal", "mission_equal",
                "fuel_equal", "time_equal", "center_error_equal", "phase_boundaries_equal",
                "handoff_tick_equal", "full_command_hash_equal",
            )
        )
        rows.append(row)
    result = {
        "schema": "physical-reference-ordinary-anchor-verification-v1",
        "status": "complete",
        "anchor_plan_sha256": sha256_file(ordinary_root / "anchor-plan.json"),
        "all_five_exact_matches": len(rows) == 5 and all(row["exact_anchor_match"] for row in rows),
        "anchors": rows,
    }
    if not result["all_five_exact_matches"]:
        write_new(ordinary_root / "anchor-verification-failed.json", result)
        raise ValueError("ordinary runner failed exact reproduction of one or more qualified anchors")
    write_new(ordinary_root / "anchor-verification.json", result)
    return result


def run_routes(routes: list[dict[str, Any]], ordinary_root: Path, binary: Path, workers: int, selected_ids: set[str] | None = None) -> list[dict[str, Any]]:
    selected = [route for route in routes if selected_ids is None or route["id"] in selected_ids]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run_one, binary, ordinary_root, route): route for route in selected}
        for future in as_completed(futures):
            future.result()
    return [verify_capture(route, ordinary_root) for route in selected]


def close_run(routes: list[dict[str, Any]], ordinary_root: Path, freeze: dict[str, Any], identity: dict[str, Any], anchor_result: dict[str, Any]) -> dict[str, Any]:
    rows = {route["id"]: verify_capture(route, ordinary_root) for route in routes}
    counts = Counter(route["group"] for route in routes)
    landings = Counter(row["group"] for row in rows.values() if row["verified_landing"])
    result = {
        "schema": "physical-reference-ordinary-results-v1",
        "status": "complete",
        "source_archive_sha256": sha256_file(ordinary_root / "source.tar"),
        "source_delta_sha256": sha256_file(ordinary_root / "ordinary-source-delta.json"),
        "build_overlay_sha256": sha256_file(ordinary_root / "build_overlay.json"),
        "routes_sha256": identity["routes_sha256"],
        "freeze_sha256": identity["freeze_sha256"],
        "frozen_native_runtime_sha256": freeze["native"]["sha256"],
        "anchor_verification_sha256": sha256_file(ordinary_root / "anchor-verification.json"),
        "anchor_verification_passed": anchor_result["all_five_exact_matches"],
        "route_count": len(rows),
        "group_counts": dict(counts),
        "landing_counts": {group: landings[group] for group in sorted(counts)},
        "failure_count": len(rows) - sum(landings.values()),
        "routes": [rows[route["id"]] for route in routes],
    }
    write_new(ordinary_root / "ordinary-results.json", result)
    return result


def write_cli_crosscheck(run_root: Path, ordinary_root: Path, results: dict[str, Any]) -> dict[str, Any]:
    cli_path = run_root / "ordinary-cli/results.json"
    if not cli_path.is_file():
        raise FileNotFoundError(f"independent ordinary CLI result is missing: {cli_path}")
    cli = read_json(cli_path)
    own_rows = results["routes"]
    mismatches = []
    for own in own_rows:
        external = cli.get(own["id"])
        if not isinstance(external, dict):
            mismatches.append({"id": own["id"], "missing_from_cli": True})
            continue
        own_phases = [[row["tick"], row["phase"]] for row in own["phase_boundaries"]]
        checks = {
            "scenario_sha256": own["scenario_sha256"] == external.get("scenario_sha256"),
            "physical_outcome": own["physical_outcome"] == external.get("physical"),
            "mission_outcome": own["mission_outcome"] == external.get("mission"),
            "fuel_kg": own["fuel_kg"] == external.get("fuel_kg"),
            "time_s": own["time_s"] == external.get("time_s"),
            "abs_center_m": own["abs_center_m"] == external.get("abs_center_m"),
            "command_sha256": own["command_sha256"] == external.get("command_sha256"),
            "phase_boundaries": own_phases == external.get("phases"),
        }
        if not all(checks.values()):
            mismatches.append({"id": own["id"], "failed_fields": [key for key, passed in checks.items() if not passed]})
    source_delta_path = ordinary_root / "ordinary-source-delta.json"
    source_delta = read_json(source_delta_path)
    different_paths = [
        row["relative_path"]
        for row in source_delta["runtime_only_or_different_files"]
    ]
    runtime_changes = [path for path in different_paths if path and not path.endswith("/tests.rs")]
    test_changes = [path for path in different_paths if path and path.endswith("/tests.rs")]
    document = {
        "schema": "physical-reference-ordinary-independent-crosscheck-v1",
        "ordinary_cli_results": str(cli_path),
        "ordinary_cli_results_sha256": sha256_file(cli_path),
        "ordinary_results_sha256": sha256_file(ordinary_root / "ordinary-results.json"),
        "routes_compared": len(own_rows),
        "all_route_results_match": len(own_rows) == 102 and not mismatches,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "compared_fields": [
            "scenario_sha256", "physical outcome", "mission outcome", "fuel", "time",
            "absolute center error", "full command digest", "phase boundaries",
        ],
        "source_delta": {
            "path": str(source_delta_path),
            "sha256": sha256_file(source_delta_path),
            "baseline_source_archive_sha256": source_delta["baseline_source_archive_sha256"],
            "frozen_runtime_sha256": source_delta["frozen_physical_runtime_sha256"],
            "changed_runtime_paths": runtime_changes,
            "changed_test_paths": test_changes,
            "pd_control_sources_identical": source_delta["pd_control_source_bytes_equal"],
            "ordinary_no_setter_comparison": (
                "The archived default-controller runner and the frozen-runtime product CLI "
                "produced exact command-tape hashes and physical/mission metrics for all supplied routes."
            ),
        },
        "anchor_verification_path": str(ordinary_root / "anchor-verification.json"),
        "anchor_verification_sha256": sha256_file(ordinary_root / "anchor-verification.json"),
        "five_qualified_anchors_exact": read_json(ordinary_root / "anchor-verification.json")["all_five_exact_matches"],
    }
    if not document["all_route_results_match"]:
        write_new(ordinary_root / "ordinary-crosscheck-failed.json", document)
        raise ValueError("ordinary captures differ from the independently captured product CLI routes")
    write_new(ordinary_root / "ordinary-crosscheck.json", document)
    return document


def prepare_all(run_root: Path, ordinary_root: Path, routes: list[dict[str, Any]], freeze: dict[str, Any], identity: dict[str, Any], workers: int) -> Path:
    overlay = prepare_output(run_root, ordinary_root, routes, freeze, identity)
    binary, _ = build_runner(ordinary_root, workers)
    write_build_overlay(ordinary_root, overlay)
    return binary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("anchors", "all"))
    parser.add_argument("--run-root", type=Path, default=DEFAULT_RUN)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if not 1 <= args.workers <= 4:
        parser.error("workers must be between 1 and 4")
    run_root = args.run_root.resolve(strict=True)
    global COURSE, FLAT_STUDY, SIGNED_STUDY, RUNNER_TEMPLATE
    COURSE = run_root.parent
    FLAT_STUDY = COURSE / "native-transfer-rl.3ipVD1vb"
    SIGNED_STUDY = COURSE / "signed-elevation-20261124-corrected"
    RUNNER_TEMPLATE = SIGNED_STUDY / "build-tree/experiments/signed-elevation-probe"
    ordinary_root = run_root / "ordinary"
    routes, freeze, identity = validate_inputs(run_root, ordinary_root)
    binary = prepare_all(run_root, ordinary_root, routes, freeze, identity, args.workers)
    anchors = expected_anchor_routes(routes)
    anchor_ids = {reference["route"]["id"] for reference in anchors.values()}

    if args.stage == "anchors":
        run_routes(routes, ordinary_root, binary, args.workers, anchor_ids)
        verify_anchor_set(routes, ordinary_root)
        return

    anchor_path = ordinary_root / "anchor-verification.json"
    if not anchor_path.is_file():
        raise ValueError("five exact qualified anchors must pass before the full route run")
    anchor_result = read_json(anchor_path)
    if anchor_result.get("all_five_exact_matches") is not True:
        raise ValueError("ordinary anchor verification is incomplete or failed")
    run_routes(routes, ordinary_root, binary, args.workers)
    results = close_run(routes, ordinary_root, freeze, identity, anchor_result)
    write_cli_crosscheck(run_root, ordinary_root, results)


if __name__ == "__main__":
    main()
