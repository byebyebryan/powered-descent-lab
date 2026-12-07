#!/usr/bin/env python3
"""Run and audit create-only late Terminal PDG braking comparisons."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import subprocess
from pathlib import Path
from threading import Timer
from typing import Any

from terminal_handoff_audit import command_hash, episode, read


PROOF = {
    "integrity": True,
    "complete_replay": True,
    "reconstruction": True,
    "neutral_replays": [True, True, True],
}
ARMS = {
    "anchors": (
        ("handoff-contact-nominal-006", 419, "live"),
        ("handoff-contact-nominal-006", 419, "native"),
        ("handoff-contact-nominal-005", 419, "native"),
        ("handoff-contact-nominal-005", 419, "live"),
    ),
    "extend": (
        ("handoff-apex-shifted-004", 773, "live"),
        ("handoff-apex-shifted-004", 773, "clock"),
        ("handoff-apex-shifted-004", 947, "clock"),
        ("handoff-apex-shifted-004", 947, "live"),
        ("handoff-apex-shifted-000", 773, "live"),
        ("handoff-apex-shifted-000", 773, "clock"),
        ("handoff-descending-shifted-005", 419, "native"),
        ("handoff-descending-shifted-005", 419, "clock"),
        ("handoff-descending-shifted-005", 419, "live"),
    ),
    "replicate": (
        ("handoff-apex-shifted-000", 773, "live"),
        ("handoff-apex-shifted-000", 773, "clock"),
    ),
    "script": (
        ("handoff-contact-nominal-006", 419, "live"),
        ("handoff-contact-nominal-005", 419, "native"),
    ),
    "script-earlier": (
        ("handoff-contact-nominal-006", 419, "live"),
        ("handoff-contact-nominal-005", 419, "native"),
    ),
}
EXPECTED_OUTCOME = {
    ("handoff-contact-nominal-006", "live"): "crashed",
    ("handoff-contact-nominal-006", "native"): "landed_on_target",
    ("handoff-contact-nominal-005", "native"): "crashed",
    ("handoff-contact-nominal-005", "live"): "landed_on_target",
    ("handoff-apex-shifted-004", 773, "live"): "crashed",
    ("handoff-apex-shifted-004", 773, "clock"): "landed_on_target",
    ("handoff-apex-shifted-004", 947, "clock"): "crashed",
    ("handoff-apex-shifted-004", 947, "live"): "landed_on_target",
    ("handoff-apex-shifted-000", 773, "live"): "crashed",
    ("handoff-apex-shifted-000", 773, "clock"): "landed_on_target",
    ("handoff-descending-shifted-005", 419, "native"): "crashed",
    ("handoff-descending-shifted-005", 419, "clock"): "crashed",
    ("handoff-descending-shifted-005", 419, "live"): "landed_on_target",
}
MODES = {
    "anchors": ("measure", "suppress_centerward"),
    "extend": ("measure", "suppress_centerward"),
    "replicate": ("measure", "suppress_centerward"),
    "script": ("script",),
    "script-earlier": ("measure", "script"),
}


class StudyError(ValueError):
    """Input, capture, or proof validation failed."""


def require(ok: bool, message: str) -> None:
    if not ok:
        raise StudyError(message)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_new(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def stable_updates(document: dict[str, Any]) -> list[dict[str, Any]]:
    updates = document["evaluation"]["execution"]["controller_updates"]
    return [{key: value for key, value in row.items() if key != "compute_time_us"} for row in updates]


def outcome(document: dict[str, Any]) -> dict[str, Any]:
    e = episode(document)
    final = e["final_state"]
    return {
        "physical": final["physical_outcome"],
        "mission": final["mission_outcome"],
        "end_reason": final["end_reason"],
        "stop": e["stop"],
        "time_s": final["sim_time_s"],
        "fuel_used_kg": e["run"]["manifest"]["summary"]["fuel_used_kg"],
    }


def row_path(root: Path, ident: str, seed: int, arm: str) -> Path:
    return root / "results" / ident / ("native" if arm == "native" else f"{seed}/{arm}")


def scenario_for(seal: dict[str, Any], ident: str) -> tuple[Path, str]:
    rows = [row for row in seal["cases"] if row["id"] == ident]
    require(len(rows) == 1, f"sealed roster must contain exactly one {ident}")
    row = rows[0]
    path = Path(row["scenario_path"]).resolve()
    require(path.is_file(), f"sealed roster scenario is missing: {path}")
    actual = digest(path)
    require(actual == row["sha256"], f"sealed roster hash changed: {path}")
    return path, actual


def first_tick(
    document: dict[str, Any],
    *,
    earlier: bool = False,
    max_clearance_m: float | None = None,
    after_tick: int | None = None,
) -> int:
    initial = document["handoff"]["boundary"]
    require(initial is not None, "retained parent has no initial native takeover")
    initial_tick = initial["observation"]["physics_step"]
    clearance_limit = max_clearance_m if max_clearance_m is not None else (12.0 if earlier else 8.0)
    require(math.isfinite(clearance_limit) and clearance_limit > 0.0, "clearance limit must be positive and finite")
    for row in document["trace"]:
        tick = row["tick"]
        obs = row["obs"]
        clearance = obs["touchdown_clearance_m"]
        if (
            tick >= initial_tick
            and (after_tick is None or tick > after_tick)
            and tick % 60 == 0
            and row["owner"] == "terminal_pdg"
            and obs["velocity_mps"]["y"] < 0.0
            and 0.0 < clearance <= clearance_limit
        ):
            return tick
    raise StudyError("retained parent does not reach the registered late-braking boundary")


def load_teacher(path: Path):
    spec = importlib.util.spec_from_file_location("late_braking_frozen_teacher", path)
    require(spec is not None and spec.loader is not None, f"cannot load teacher: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    require(callable(getattr(module, "desired_motion", None)), "teacher has no desired_motion")
    return module.desired_motion


def capture_proof(
    document: dict[str, Any],
    spec: dict[str, Any],
    binary_sha: str,
    native_sources: dict[str, str],
) -> None:
    require(document.get("handoff", {}).get("spec") == spec, "capture handoff spec differs")
    require(document.get("proof") == PROOF, "capture proof tuple is incomplete")
    ev = document["evaluation"]
    require(ev.get("integrity_passed") is True, "capture integrity failed")
    require(ev.get("replay", {}).get("complete_episode_verified") is True, "complete replay failed")
    require(ev["evidence_before"] == ev["evidence_after"], "execution evidence changed during capture")
    require(ev["evidence_before"]["executable_sha256"] == binary_sha, "capture binary differs from seal")
    actual_sources = {
        str(Path(row["path"]).resolve()): row["sha256"]
        for row in ev["evidence_before"]["source_files"]
    }
    require(actual_sources == native_sources, "capture source inventory differs from pre-run seal")
    e = episode(document)
    require(e["failure"] is None, "episode records an execution failure")
    require(e["final_state"]["physical_outcome"] == e["run"]["manifest"]["physical_outcome"], "physical outcome disagrees")
    require(e["final_state"]["mission_outcome"] == e["run"]["manifest"]["mission_outcome"], "mission outcome disagrees")
    require(e["final_state"]["end_reason"] == e["run"]["manifest"]["end_reason"], "end reason disagrees")


def validate_frames(document: dict[str, Any], mode: str, branch_tick: int) -> dict[str, int]:
    record = document.get("late_braking")
    require(isinstance(record, dict), "capture has no late_braking record")
    require(record.get("spec") == document["handoff"]["spec"].get("late_braking"), "late-braking spec differs")
    require(record.get("boundary") is not None, "late-braking boundary was not reached")
    boundary = record["boundary"]
    require(boundary["observation"]["physics_step"] == branch_tick, "late-braking boundary tick differs")
    require(set(record) == {"spec", "boundary", "frames"}, "late_braking record shape differs")
    frames = record["frames"]
    require(isinstance(frames, list), "late_braking.frames must be an array")
    counts = {"frames": len(frames), "suppressed": 0}
    indexed = {row["tick"]: row for row in document["trace"]}
    for frame in frames:
        require(set(frame) == {"tick", "nominal_ax_mps2", "requested_ax_mps2", "requested_ay_mps2", "suppressed"}, "late-braking frame shape differs")
        tick = frame["tick"]
        require(isinstance(tick, int) and tick >= branch_tick and tick % 2 == 0, "late-braking frame tick is off physics cadence")
        for key in ("nominal_ax_mps2", "requested_ax_mps2", "requested_ay_mps2"):
            value = frame[key]
            require(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value), f"frame {key} must be finite")
        require(isinstance(frame["suppressed"], bool), "frame suppressed must be boolean")
        counts["suppressed"] += int(frame["suppressed"])
        require(tick in indexed, f"frame tick {tick} is absent from trace")
        row = indexed[tick]
        require(row["owner"] == "terminal_pdg" and row["request"] is None, f"frame {tick} is not native Terminal PDG owned")
        if frame["suppressed"]:
            require(mode in ("suppress_centerward", "settled_centering"), "unexpected suppressed frame")
            require(frame["requested_ax_mps2"] == 0.0, "suppressed lateral acceleration is not zero")
            require(row["command"]["target_attitude_rad"] == 0.0, "suppressed command did not issue level attitude")
    require(mode in ("suppress_centerward", "settled_centering") or counts["suppressed"] == 0, "unexpected suppressed frame")
    return counts


def metrics(document: dict[str, Any], frame_counts: dict[str, int]) -> dict[str, Any]:
    ev = document["evaluation"]["execution"]
    performance = ev.get("performance", {})
    updates = ev["controller_updates"]
    return {
        "outcome": outcome(document),
        "frames": frame_counts,
        "terminal_updates": sum(row.get("owner") == "terminal_pdg" for row in document["trace"]),
        "cost": {
            "wall_time_us": performance.get("wall_time_us"),
            "thread_cpu_time_us": performance.get("thread_cpu_time_us"),
            "controller_compute_time_us": sum(row.get("compute_time_us", 0) for row in updates),
        },
    }


def run_one(
    binary: Path,
    binary_sha: str,
    scenario: Path,
    scenario_sha: str,
    parent_path: Path,
    protocol_path: Path,
    output: Path,
    mode: str,
    branch_tick: int,
    teacher,
    source_fingerprints: dict[str, str],
    native_source_fingerprints: dict[str, str],
    *,
    comparison_tick: int | None = None,
) -> dict[str, Any]:
    parent = read(parent_path)
    calls = [json.loads(line) for line in protocol_path.read_text().splitlines() if line]
    initial_boundary = parent["handoff"]["boundary"]
    require(initial_boundary is not None, "parent initial takeover is missing")
    initial_tick = initial_boundary["observation"]["physics_step"]
    require(len(calls) == initial_tick // 60, "parent protocol length does not end at initial takeover")
    for index, call in enumerate(calls):
        require(call["observation"]["physics_step"] == 60 * index, "parent protocol is off cadence")

    spec = dict(parent["handoff"]["spec"])
    spec["late_braking"] = {"branch_tick": branch_tick, "mode": mode}
    if comparison_tick is not None:
        require(comparison_tick >= initial_tick and comparison_tick % 60 == 0, "comparison tick is not on the native request cadence")
        spec["comparison_tick"] = comparison_tick
    output.mkdir(parents=True, exist_ok=False)
    write_new(output / "handoff.json", spec)
    capture_path = output / "capture.json"
    sent: list[dict[str, Any]] = []
    source_i = 0
    script_started = False
    ended = False
    with (output / "stderr.log").open("x") as err, subprocess.Popen(
        [str(binary), str(scenario), str(capture_path), str(output / "handoff.json")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=err,
        text=True,
        bufsize=1,
    ) as process:
        watchdog = Timer(180, process.kill)
        watchdog.daemon = True
        watchdog.start()
        try:
            assert process.stdout is not None and process.stdin is not None
            for line in process.stdout:
                event = json.loads(line)
                require(not ended, "native process wrote after end")
                if event.get("type") == "end":
                    ended = True
                    continue
                require(event.get("type") == "observe", "unexpected native event")
                obs = event["observation"]
                tick = obs["physics_step"]
                require(tick % 60 == 0, "native observation is off request cadence")
                if tick < initial_tick:
                    require(source_i < len(calls), "native requested more prefix calls than retained")
                    call = calls[source_i]
                    require(obs == call["observation"], f"retained prefix observation differs at {tick}")
                    request = call["request"]
                    source_i += 1
                elif mode == "script" and tick >= branch_tick:
                    if not script_started:
                        require(tick == branch_tick, "script arm first request skipped its late branch")
                        script_started = True
                    request = teacher(obs)
                else:
                    raise StudyError(f"native unexpectedly requested a wire command at {tick}")
                sent.append({"observation": obs, "request": request})
                process.stdin.write(json.dumps(request, allow_nan=False) + "\n")
                process.stdin.flush()
            process.stdin.close()
            require(process.wait(timeout=20) == 0 and ended, "native run did not complete cleanly")
        finally:
            watchdog.cancel()
            if process.poll() is None:
                process.kill()
                process.wait()
    require(source_i == len(calls), "native did not consume the full retained prefix")
    if mode == "script":
        require(script_started, "script arm branch was not reached")
    require(capture_path.is_file(), "native run produced no capture")
    require(digest(binary) == binary_sha, "binary changed during run")
    require(digest(scenario) == scenario_sha, "sealed scenario changed during run")
    for path, expected in source_fingerprints.items():
        require(digest(Path(path)) == expected, f"source changed during run: {path}")
    document = read(capture_path)
    capture_proof(document, spec, binary_sha, native_source_fingerprints)
    require(document["scenario_sha256"] == scenario_sha, "capture scenario hash differs")
    require(document["handoff"]["boundary"] == parent["handoff"]["boundary"], "initial handoff boundary changed")
    counts = validate_frames(document, mode, branch_tick)
    trace = document["trace"]
    for call in sent:
        tick = call["observation"]["physics_step"]
        row = trace[tick // 2]
        require(row["tick"] == tick and row["obs"] == call["observation"] and row["request"] == call["request"], f"recorded wire call differs at {tick}")
    index = branch_tick // 2
    require(trace[index]["obs"] == document["late_braking"]["boundary"]["observation"], "late boundary observation differs from trace")
    require(document["late_braking"]["boundary"]["state"]["physics_step"] == branch_tick, "late boundary state tick differs")
    protocol_out = output / "protocol.jsonl"
    with protocol_out.open("x", encoding="utf-8") as stream:
        for call in sent:
            stream.write(json.dumps(call, allow_nan=False) + "\n")
    result = {
        "mode": mode,
        "branch_tick": branch_tick,
        "initial_takeover_tick": initial_tick,
        "raw_parent_outcome": outcome(parent),
        "result": metrics(document, counts),
        "capture_sha256": digest(capture_path),
        "protocol_sha256": digest(protocol_out),
        "parent_capture": str(parent_path),
        "parent_capture_sha256": digest(parent_path),
        "parent_protocol": str(protocol_path),
        "parent_protocol_sha256": digest(protocol_path),
        "scenario_path": str(scenario),
        "scenario_sha256": scenario_sha,
        "handoff_spec": spec,
        "pre_boundary_trace_sha256": hashlib.sha256(
            json.dumps(trace[:index], sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    }
    write_new(output / "receipt.json", result)
    return {"document": document, "receipt": result}


def compare_measure(candidate: dict[str, Any], measured: dict[str, Any], branch_tick: int, *, full: bool) -> None:
    idx = branch_tick // 2
    require(candidate["handoff"]["boundary"] == measured["handoff"]["boundary"], "initial boundary differs from measure")
    require(candidate["trace"][:idx] == measured["trace"][:idx], "pre-branch trace differs from measure")
    require(episode(candidate)["run"]["actions"][:idx] == episode(measured)["run"]["actions"][:idx], "pre-branch commands differ from measure")
    require(stable_updates(candidate)[:idx] == stable_updates(measured)[:idx], "pre-branch controller frames differ from measure")
    boundary = candidate["late_braking"]["boundary"]
    require(boundary["observation"] == measured["trace"][idx]["obs"], "late pre-command observation differs from measure")
    measured_late = measured.get("late_braking")
    if measured_late is not None and measured_late["spec"].get("branch_tick") == branch_tick:
        require(boundary == measured_late["boundary"], "full late pre-command boundary differs from measure")
    state = boundary["state"]
    obs = boundary["observation"]
    require(state["physics_step"] == branch_tick, "late pre-command state tick differs")
    for key in ("position_m", "velocity_mps", "attitude_rad", "angular_rate_radps", "fuel_kg", "sim_time_s"):
        require(state[key] == obs[key], f"late pre-command state {key} differs from observation")
    actions = episode(candidate)["run"]["actions"]
    require(boundary["prefix_command_sha256"] == command_hash(actions[:idx]), "late pre-command command prefix hash differs")
    if idx:
        require(state["held_command"] == actions[idx - 1]["command"], "late pre-command held command differs")
    if full:
        require(candidate["trace"] == measured["trace"], "measure trace differs from retained parent")
        require(episode(candidate) == episode(measured), "measure episode differs from retained parent")
        require(stable_updates(candidate) == stable_updates(measured), "stable controller updates differ from retained parent")


def source_fingerprints(seal: dict[str, Any], teacher: Path, runner: Path) -> dict[str, str]:
    paths = {Path(entry["path"]).resolve() for entry in seal["native_sources"]}
    paths.update(Path(path).resolve() for path in seal["sources"])
    paths.update({teacher.resolve(), runner.resolve()})
    return {str(path): digest(path) for path in sorted(paths)}


def native_fingerprints(seal: dict[str, Any]) -> dict[str, str]:
    paths = {Path(entry["path"]).resolve() for entry in seal["native_sources"]}
    return {str(path): digest(path) for path in sorted(paths)}


def model_fingerprints(seal: dict[str, Any]) -> dict[str, dict[str, str]]:
    result = {}
    for seed, model in seal["models"].items():
        path = Path(model["path"]).resolve()
        actual = digest(path)
        require(actual == model["sha256"], f"retained actor identity changed for seed {seed}")
        result[str(seed)] = {"path": str(path), "sha256": actual}
    return result


def build_plan(retained: Path, stage: str, roster: dict[str, Any], earlier: bool) -> list[dict[str, Any]]:
    rows = []
    for ident, seed, arm in ARMS[stage]:
        source = row_path(retained, ident, seed, arm)
        capture = source / "capture.json"
        protocol = source / "protocol.jsonl"
        require(capture.is_file() and protocol.is_file(), f"retained arm is incomplete: {source}")
        parent = read(capture)
        got = outcome(parent)["physical"]
        expected = EXPECTED_OUTCOME.get((ident, seed, arm), EXPECTED_OUTCOME.get((ident, arm)))
        require(expected is not None and got == expected, f"incoming outcome changed for {ident}/{seed}/{arm}: {got}")
        scenario, scenario_sha = scenario_for(roster, ident)
        require(parent["scenario_sha256"] == scenario_sha, f"retained parent does not use sealed roster scenario: {ident}")
        spec = parent["handoff"]["spec"]
        require(isinstance(spec, dict), f"retained handoff spec is missing: {source}")
        tick = first_tick(parent, earlier=earlier)
        if not earlier:
            expected_ticks = {
                ("handoff-contact-nominal-006", "live"): 1020,
                ("handoff-contact-nominal-006", "native"): 1140,
                ("handoff-contact-nominal-005", "native"): 900,
                ("handoff-contact-nominal-005", "live"): 780,
                ("handoff-apex-shifted-004", 773, "live"): 4440,
                ("handoff-apex-shifted-004", 773, "clock"): 4260,
                ("handoff-apex-shifted-004", 947, "clock"): 4260,
                ("handoff-apex-shifted-004", 947, "live"): 4080,
            }
            registered = expected_ticks.get((ident, arm), expected_ticks.get((ident, seed, arm)))
            require(registered is None or tick == registered, f"registered boundary differs for {ident}/{seed}/{arm}: {tick}")
        rows.append({"id": ident, "seed": seed, "arm": arm, "source": source, "capture": capture, "protocol": protocol, "parent": parent, "scenario": scenario, "scenario_sha256": scenario_sha, "tick": tick, "raw_outcome": outcome(parent)})
    return rows


def reference_capture(reference: Path | None, row: dict[str, Any], mode: str) -> Path | None:
    if reference is None:
        return None
    path = row_path(reference, row["id"], row["seed"], row["arm"]) / mode / "capture.json"
    require(path.is_file(), f"reference capture is missing: {path}")
    return path


def run_stage(args: argparse.Namespace) -> None:
    retained = args.retained.resolve()
    binary = args.binary.resolve()
    teacher_path = args.teacher.resolve()
    output = args.output.resolve()
    require(retained.is_dir() and binary.is_file() and teacher_path.is_file(), "retained root, binary, or teacher is missing")
    seal_path = retained / "input-seal.json"
    roster = load_json(seal_path)
    binary_sha = digest(binary)
    teacher_sha = digest(teacher_path)
    sealed_teacher = {
        Path(path).resolve(): expected for path, expected in roster["sources"].items()
    }
    require(sealed_teacher.get(teacher_path) == teacher_sha, "frozen teacher differs from retained input seal")
    actors = model_fingerprints(roster)
    fingerprints = source_fingerprints(roster, teacher_path, Path(__file__))
    native_source_set = native_fingerprints(roster)
    plan = build_plan(retained, args.stage, roster, args.stage == "script-earlier")
    teacher = load_teacher(teacher_path)
    if args.stage == "script":
        require(args.reference is not None, "script stage requires --reference anchors output")
        for row in plan:
            suppressed = reference_capture(args.reference.resolve(), row, "suppress_centerward")
            doc = read(suppressed)
            require(outcome(doc)["physical"] == "crashed", "script fallback requires both suppressed anchor arms to fail")
            require(validate_frames(doc, "suppress_centerward", row["tick"])["suppressed"] > 0, "script fallback requires an observed suppression on both anchor arms")
    if args.stage == "script-earlier":
        require(args.reference is not None, "script-earlier requires --reference script output")
        for row in plan:
            script = reference_capture(args.reference.resolve(), row, "script")
            require(outcome(read(script))["physical"] == "crashed", "earlier script branch is only allocated when both late script arms fail")
    require(not output.exists(), f"output must be new: {output}")
    output.mkdir(parents=True, exist_ok=False)
    seal_record = {
        "schema": 1,
        "stage": args.stage,
        "retained_root": str(retained),
        "retained_input_seal_sha256": digest(seal_path),
        "binary": {"path": str(binary), "sha256": binary_sha},
        "teacher": {"path": str(teacher_path), "sha256": teacher_sha},
        "actors": actors,
        "input_source_fingerprints": fingerprints,
        "native_source_fingerprints": native_source_set,
        "cohort": [{"id": r["id"], "seed": r["seed"], "arm": r["arm"], "capture": str(r["capture"]), "capture_sha256": digest(r["capture"]), "protocol": str(r["protocol"]), "protocol_sha256": digest(r["protocol"]), "scenario": str(r["scenario"]), "scenario_sha256": r["scenario_sha256"], "branch_tick": r["tick"]} for r in plan],
        "reference": str(args.reference.resolve()) if args.reference else None,
    }
    write_new(output / "study-seal.json", seal_record)
    write_new(output / "stage-plan.json", {"stage": args.stage, "modes": list(MODES[args.stage]), "cohort": seal_record["cohort"]})

    run_rows = []
    for row in plan:
        for mode in MODES[args.stage]:
            branch_tick = row["tick"]
            out = row_path(output, row["id"], row["seed"], row["arm"]) / mode
            execution = run_one(binary, binary_sha, row["scenario"], row["scenario_sha256"], row["capture"], row["protocol"], out, mode, branch_tick, teacher, fingerprints, native_source_set)
            document = execution["document"]
            if mode == "measure":
                compare_measure(document, row["parent"], branch_tick, full=True)
            elif mode == "suppress_centerward":
                measure = read(out.parent / "measure" / "capture.json")
                compare_measure(document, measure, branch_tick, full=False)
                ref = measure
                comparable = 0
                frames = document["late_braking"]["frames"]
                ref_frames = {frame["tick"]: frame for frame in ref["late_braking"]["frames"]}
                trace = document["trace"]
                measure_trace = ref["trace"]
                for frame in frames:
                    idx = frame["tick"] // 2
                    if trace[idx]["obs"] == measure_trace[idx]["obs"] and frame["tick"] in ref_frames:
                        comparable += 1
                        require(frame["requested_ay_mps2"] == ref_frames[frame["tick"]]["requested_ay_mps2"], "suppression changed allocated vertical request at a shared state")
                execution["receipt"]["shared_state_frame_count"] = comparable
                write_new(out / "pair-audit.json", {"measure_capture": str(out.parent / "measure/capture.json"), "shared_state_frame_count": comparable, "pre_boundary_equal": True})
            else:
                if args.stage == "script-earlier":
                    measure_path = out.parent / "measure" / "capture.json"
                else:
                    require(args.reference is not None, "script stage reference is missing")
                    measure_path = reference_capture(args.reference.resolve(), row, "measure")
                measured = read(measure_path)
                compare_measure(document, measured, branch_tick, full=False)
                write_new(out / "pair-audit.json", {"measure_capture": str(measure_path), "measure_capture_sha256": digest(measure_path), "pre_boundary_equal": True})
            run_rows.append({"id": row["id"], "seed": row["seed"], "arm": row["arm"], "mode": mode, "branch_tick": branch_tick, "raw_outcome": row["raw_outcome"], "result": execution["receipt"]["result"], "capture": str(out / "capture.json"), "capture_sha256": execution["receipt"]["capture_sha256"]})
            print(f"{row['id']} seed {row['seed']} {row['arm']} {mode} B={branch_tick}: {execution['receipt']['result']['outcome']['physical']}", flush=True)
    require(digest(seal_path) == seal_record["retained_input_seal_sha256"], "retained input seal changed during stage")
    require(digest(binary) == binary_sha and digest(teacher_path) == teacher_sha, "binary or teacher changed during stage")
    for path, expected in fingerprints.items():
        require(digest(Path(path)) == expected, f"source changed during stage: {path}")
    write_new(output / "summary.json", {"stage": args.stage, "runs": run_rows, "run_count": len(run_rows), "accepted_proofs": all(row["result"]["outcome"]["physical"] in ("crashed", "landed_on_target") for row in run_rows)})


def audit_stage(output: Path) -> dict[str, Any]:
    seal = load_json(output / "study-seal.json")
    plan = load_json(output / "stage-plan.json")
    summary = load_json(output / "summary.json")
    require(seal["stage"] == plan["stage"] == summary["stage"], "stage identity differs across receipts")
    for item in seal["cohort"]:
        require(digest(Path(item["capture"])) == item["capture_sha256"], "retained parent changed since stage seal")
        require(digest(Path(item["protocol"])) == item["protocol_sha256"], "retained protocol changed since stage seal")
        require(digest(Path(item["scenario"])) == item["scenario_sha256"], "sealed roster scenario changed since stage seal")
    require(digest(Path(seal["binary"]["path"])) == seal["binary"]["sha256"], "binary changed since stage seal")
    require(digest(Path(seal["teacher"]["path"])) == seal["teacher"]["sha256"], "teacher changed since stage seal")
    for path, expected in seal["input_source_fingerprints"].items():
        require(digest(Path(path)) == expected, f"native source changed since stage seal: {path}")
    audited = 0
    for row in summary["runs"]:
        capture = Path(row["capture"])
        require(digest(capture) == row["capture_sha256"], f"candidate capture hash differs: {capture}")
        document = read(capture)
        receipt = load_json(capture.parent / "receipt.json")
        capture_proof(document, receipt["handoff_spec"], seal["binary"]["sha256"], seal["native_source_fingerprints"])
        require(validate_frames(document, row["mode"], row["branch_tick"]) == receipt["result"]["frames"], f"frame summary differs: {capture}")
        audited += 1
    require(audited == summary["run_count"], "summary run count differs")
    return {"stage": summary["stage"], "runs": audited, "proofs": "pass", "output": str(output.resolve())}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--teacher", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stage", choices=tuple(ARMS))
    parser.add_argument("--reference", type=Path, help="suppressed anchor stage for script, or late script stage for script-earlier")
    parser.add_argument("--audit-only", action="store_true", help="read back an existing stage output without launching flights")
    args = parser.parse_args()
    if args.audit_only:
        result = audit_stage(args.output.resolve())
        print(json.dumps(result, indent=2))
        return
    require(args.stage is not None and args.binary is not None and args.retained is not None and args.teacher is not None, "--stage, --binary, --retained and --teacher are required for a run")
    run_stage(args)


if __name__ == "__main__":
    try:
        main()
    except (StudyError, OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"late braking study failed: {exc}") from exc
