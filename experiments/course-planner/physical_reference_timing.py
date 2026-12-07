"""Run paired launch-hold and exposed 400 m history diagnostics."""

from bisect import bisect_right
from collections import Counter, defaultdict
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import sys
import torch


HERE = Path(__file__).resolve().parent
DEFAULT_RUN = Path(
    "/home/bryan/code/powered-descent-lab/outputs/course-planner/"
    "physical-mixed.Cq1i1xlu"
)
ARMS = tuple(
    f"{branch}-{seed}" for branch in ("A", "B", "C") for seed in (419, 773, 947)
)
HZ = 120
RELEASE_TICK = 480
HISTORY_HEIGHTS = {"low": 63.02824590868907, "high": 99.02824590868906}
OLD_HISTORY = {
    "low": Path(
        "/home/bryan/code/powered-descent-lab/outputs/course-planner/"
        "native-transfer-rl.3ipVD1vb/evidence/prep-0.75-live-419-400.tar.gz"
    ),
    "high": Path(
        "/home/bryan/code/powered-descent-lab/outputs/course-planner/"
        "native-transfer-rl.3ipVD1vb/evidence/prep-1.25-live-419-400.tar.gz"
    ),
}


def helpers():
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    from executor import digest, native_module, read, write
    from landing_objective import cost_kg
    from physical_reference_flight import PROOF_SCHEMA, _episode, geometry
    from physical_reference_policy import PhysicalReferencePolicy
    from transfer_evidence import (
        _check_evaluation, _decode_json, _input_hashes, _json_bytes,
        _native_identity,
    )
    from transfer_qualification import _commands, _read_transfer_archive

    return locals()


def band(distance):
    if 400 <= distance < 650:
        return "short"
    if 650 <= distance < 950:
        return "middle"
    if 950 <= distance <= 1200:
        return "long"
    return "outside"


def sign(elevation):
    return "flat" if elevation == 0 else "uphill" if elevation > 0 else "downhill"


def load_registry(run, h):
    read, digest = h["read"], h["digest"]
    protocol_path = run / "timing" / "protocol.json"
    amendment_path = run / "timing" / "protocol-amendment-1.json"
    freeze_path, routes_path = run / "freeze.json", run / "routes.json"
    protocol, amendment = read(protocol_path), read(amendment_path)
    freeze, rows = read(freeze_path), read(routes_path)
    protocol_sha, amendment_sha, routes_sha = (
        digest(protocol_path), digest(amendment_path), digest(routes_path)
    )
    if protocol.get("schema") != "physical-reference-timing-preregistration-v1":
        raise ValueError("unexpected timing preregistration")
    if amendment.get("amends_protocol_sha256") != protocol_sha:
        raise ValueError("timing amendment is not bound to its preregistration")
    if freeze.get("routes_sha256") != routes_sha:
        raise ValueError("freeze manifest does not bind routes.json")
    if not isinstance(rows, list):
        raise ValueError("routes.json must be an array")
    panel = [row for row in rows if row.get("group") == "panel"]
    if len(panel) != 72:
        raise ValueError(f"expected 72 reserved routes, found {len(panel)}")
    if set(freeze.get("checkpoints", {})) != set(ARMS):
        raise ValueError("freeze manifest does not contain all nine exact fits")
    native = freeze.get("native", {})
    native_path = Path(native["path"]).resolve(strict=True)
    if digest(native_path) != native.get("sha256"):
        raise ValueError("frozen native binary hash differs")
    checkpoints = {}
    for arm, record in freeze["checkpoints"].items():
        cp = Path(record["path"]).resolve(strict=True)
        actor_path = Path(record["actor_path"]).resolve(strict=True)
        if digest(cp) != record.get("sha256"):
            raise ValueError(f"checkpoint hash differs for {arm}")
        if digest(actor_path) != record.get("actor_sha256"):
            raise ValueError(f"compact actor hash differs for {arm}")
        actor = read(actor_path)
        if not isinstance(actor, dict) or not isinstance(actor.get("weights"), dict):
            raise ValueError(f"compact actor has no weights for {arm}")
        checkpoints[arm] = {
            "record": record, "path": cp, "actor_path": actor_path,
            "actor": actor, "model": h["PhysicalReferencePolicy"].restored(actor["weights"]),
        }
    routes = {}
    for row in panel:
        route_id = row.get("id")
        if not isinstance(route_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", route_id):
            raise ValueError("unsafe panel route ID")
        if route_id in routes:
            raise ValueError(f"duplicate panel route ID {route_id}")
        scenario_path = Path(row["scenario"]).resolve(strict=True)
        if digest(scenario_path) != row.get("scenario_sha256"):
            raise ValueError(f"scenario hash differs for {route_id}")
        scenario = read(scenario_path)
        dx, dy = h["geometry"](scenario)
        d, e = float(row["distance_m"]), float(row["elevation_m"])
        if not math.isclose(abs(dx), d, abs_tol=1e-8) or not math.isclose(dy, e, abs_tol=1e-8):
            raise ValueError(f"scenario geometry differs for {route_id}")
        if band(d) != row.get("distance_band") or sign(e) != row.get("elevation_group"):
            raise ValueError(f"stratum differs from preregistration for {route_id}")
        routes[route_id] = {
            **row, "scenario_path": scenario_path, "scenario": scenario,
            "distance_band": band(d), "elevation_group": sign(e),
        }
    cells = Counter((r["distance_band"], r["elevation_group"]) for r in routes.values())
    if len(cells) != 9 or any(value != 8 for value in cells.values()):
        raise ValueError(f"reserved panel is not nine matched cells of eight: {cells}")
    return {
        "protocol_sha": protocol_sha, "amendment_sha": amendment_sha,
        "routes_sha": routes_sha, "freeze_path": freeze_path,
        "freeze": freeze, "routes_path": routes_path, "native_path": native_path,
        "native_sha": native["sha256"], "checkpoints": checkpoints, "routes": routes,
    }


def actor_state(scenario, status, previous, geometry):
    dx, elevation = geometry(scenario)
    direction = math.copysign(1.0, dx)
    obs = status["observation"]
    return {
        "distance_m": abs(dx), "elevation_m": elevation,
        "remaining_distance_m": direction * obs["target_dx_m"],
        "height_above_target_m": obs["height_above_target_m"],
        "along_velocity_mps": direction * obs["velocity_mps"]["x"],
        "vertical_velocity_mps": obs["velocity_mps"]["y"],
        "attitude_rad": direction * obs["attitude_rad"],
        "angular_rate_radps": direction * obs["angular_rate_radps"],
        "fuel_kg": obs["fuel_kg"], "elapsed_s": obs["sim_time_s"],
        "phase": status["phase"], "previous_target_m": previous,
    }


def actor_trace(transitions, scenario, model, geometry, verify):
    result, previous = [], None
    for row in transitions:
        status = row["status"]
        state = actor_state(scenario, status, previous, geometry)
        predicted, detail = model.act(state, None)
        action = float(row["action"])
        if verify and not math.isclose(predicted, action, rel_tol=0.0, abs_tol=1e-10):
            raise ValueError(f"frozen actor differs at tick {status['tick']}")
        result.append({
            "tick": int(status["tick"]), "phase": status["phase"], "state": state,
            "action_m": action, "predicted_action_m": float(predicted),
            "value": float(detail["value"]),
        })
        previous = action
    if not result or result[0]["tick"] != 0:
        raise ValueError("flight has no policy decision at launch tick zero")
    return result


def run_data(evaluation):
    execution = evaluation.get("execution", {})
    episode = execution.get("episode", {})
    run = episode.get("run", {})
    actions = run.get("actions")
    if not isinstance(actions, list):
        raise ValueError("native evaluation has no full actuator tape")
    return actions, run


def phase_timeline(evaluation):
    rows = evaluation.get("execution", {}).get("controller_updates", [])
    result = []
    for row in rows:
        frame = row.get("frame", {})
        tick = row.get("physics_step", frame.get("physics_step"))
        if isinstance(tick, int) and not isinstance(tick, bool):
            phase = frame.get("metrics", {}).get("transfer.phase", frame.get("phase"))
            result.append((tick, phase))
    return sorted(result)


def phase_at(tick, timeline):
    index = bisect_right([row[0] for row in timeline], tick) - 1
    return timeline[index][1] if index >= 0 else None


def command_map(commands):
    result = {}
    for tick, throttle, attitude in commands:
        if tick in result:
            raise ValueError(f"duplicate actuator command at tick {tick}")
        result[tick] = (throttle, attitude)
    return result


def compare_tapes(left_commands, right_commands, left_eval, right_eval, start_tick=0):
    left, right = command_map(left_commands), command_map(right_commands)
    lp, rp = phase_timeline(left_eval), phase_timeline(right_eval)
    events = []
    first_full = first_boost = first_both_boost = None
    for tick in sorted(set(left) | set(right)):
        if tick < start_tick or left.get(tick) == right.get(tick):
            continue
        lcmd, rcmd = left.get(tick), right.get(tick)
        lphase, rphase = phase_at(tick, lp), phase_at(tick, rp)
        event = {
            "physics_step": tick, "sim_time_s": tick / HZ,
            "left_phase": lphase, "right_phase": rphase,
            "left_command": (
                {"throttle_frac": lcmd[0], "target_attitude_rad": lcmd[1]}
                if lcmd else None
            ),
            "right_command": (
                {"throttle_frac": rcmd[0], "target_attitude_rad": rcmd[1]}
                if rcmd else None
            ),
        }
        events.append(event)
        powered = (lcmd is not None and lcmd[0] > 0) or (rcmd is not None and rcmd[0] > 0)
        if first_full is None:
            first_full = event
        if powered and (lphase == "boost" or rphase == "boost") and first_boost is None:
            first_boost = event
        if (
            powered and lphase == "boost" and rphase == "boost"
            and first_both_boost is None
        ):
            first_both_boost = event
    return {
        "exact_full_tape_match": not events,
        "left_action_count": len(left_commands), "right_action_count": len(right_commands),
        "differing_physics_steps": len(events),
        "first_full_tape_difference": first_full,
        "first_powered_difference_during_boost": first_boost,
        "first_powered_difference_while_both_in_boost": first_both_boost,
    }


def summary_outcome(outcome, evaluation, run, cost_kg):
    manifest = run.get("manifest", {})
    summary = manifest.get("summary", {})
    landing = summary.get("landing")
    requests = [
        float(row["requested_height_m"])
        for row in outcome.get("decisions", [])
        if isinstance(row, dict) and isinstance(row.get("requested_height_m"), (int, float))
    ]
    heights = [
        float(row["observation"]["height_above_target_m"])
        for row in run.get("samples", [])
        if isinstance(row, dict)
        and isinstance(row.get("observation"), dict)
        and isinstance(row["observation"].get("height_above_target_m"), (int, float))
    ]
    center = (
        abs(float(landing["touchdown_center_offset_m"]))
        if isinstance(landing, dict)
        and isinstance(landing.get("touchdown_center_offset_m"), (int, float))
        else outcome.get("touchdown_error_m")
    )
    return {
        "diagnostic_observed_landing": outcome.get("landed"),
        "physical_outcome": manifest.get("physical_outcome", outcome.get("physical")),
        "mission_outcome": manifest.get("mission_outcome", outcome.get("mission")),
        "fuel_kg": outcome.get("fuel_kg", summary.get("fuel_used_kg")),
        "flight_time_s": outcome.get("flight_time_s", manifest.get("sim_time_s")),
        "abs_center_m": center,
        "cost_kg_equivalent": cost_kg(outcome),
        "request_count": len(requests),
        "launch_height_m": requests[0] if requests else None,
        "request_min_m": min(requests) if requests else None,
        "request_max_m": max(requests) if requests else None,
        "request_range_m": max(requests) - min(requests) if requests else None,
        "sampled_height_min_m": min(heights) if heights else None,
        "sampled_height_max_m": max(heights) if heights else None,
        "sampled_height_range_m": max(heights) - min(heights) if heights else None,
        "handoff": outcome.get("handoff"),
        "native_commands_sha256": outcome.get("commands_sha256"),
        "native_physical_sha256": evaluation.get("physical_sha256"),
        "diagnostic_only": True, "not_a_landing_proof": True,
    }


def stats(values):
    values = sorted(float(x) for x in values if isinstance(x, (int, float)))
    if not values:
        return {"n": 0}
    def q(p):
        pos = (len(values) - 1) * p
        lo, hi = math.floor(pos), math.ceil(pos)
        return values[lo] if lo == hi else values[lo] * (hi - pos) + values[hi] * (pos - lo)
    return {
        "n": len(values), "min": values[0], "q1": q(.25),
        "median": statistics.median(values), "mean": statistics.fmean(values),
        "q3": q(.75), "max": values[-1],
    }


def write_new(path, value, write):
    path.parent.mkdir(parents=True, exist_ok=True)
    write(path, value)


def live_archive(run, arm, route_id, h):
    path = run / "candidates" / "archives" / arm / f"{route_id}.tar.gz"
    archive = h["_read_transfer_archive"](path, schema=h["PROOF_SCHEMA"])
    return path, h["digest"](path), archive


def validate_live(arm, route, checkpoint, archive, native_identity, h):
    if archive["scenario.json"] != route["scenario"]:
        raise ValueError(f"live scenario differs for {arm}/{route['id']}")
    evaluation = archive["evaluation.json"]
    if evaluation.get("evidence_before", {}).get("source_files") != native_identity.get("source_files"):
        raise ValueError(f"live native source identity differs for {arm}/{route['id']}")
    if evaluation.get("scenario") != route["scenario"]:
        raise ValueError(f"live evaluation scenario differs for {arm}/{route['id']}")
    trace = actor_trace(
        archive["transitions.json"], route["scenario"], checkpoint["model"],
        h["geometry"], verify=True,
    )
    commands = h["_commands"](archive, f"live {arm}/{route['id']}")
    actions, _ = run_data(evaluation)
    if len(actions) != len(commands):
        raise ValueError(f"live native tape length differs for {arm}/{route['id']}")
    return trace, commands


def verify_evaluation(native, outcome, evaluation, scenario, files, identity, h):
    expected, found_identity = h["_input_hashes"](native, files)
    if found_identity != identity:
        raise ValueError("held capture native identity differs")
    h["_check_evaluation"](evaluation, scenario, outcome, expected, identity)
    encoded = h["_json_bytes"](evaluation).decode("utf-8")
    verified = h["_decode_json"](
        native.verify_evaluation_json(encoded), "independent held evaluation"
    )
    if verified != evaluation:
        raise ValueError("native independent evaluation verification changed the result")
    h["_check_evaluation"](verified, scenario, outcome, expected, identity)
    return verified


def input_files(run, route, checkpoint):
    return (
        route["scenario_path"], checkpoint["path"], checkpoint["actor_path"],
        Path(__file__).resolve(), HERE / "physical_reference_policy.py",
        HERE / "physical_reference_flight.py", HERE / "executor.py",
        run / "freeze.json", run / "routes.json",
        run / "timing" / "protocol.json",
        run / "timing" / "protocol-amendment-1.json",
    )


def held_decider(model, trace):
    cache, calls = None, 0
    def decide(state):
        nonlocal cache, calls
        if cache is None:
            cache, value = model.act(state, None)
            calls += 1
            trace.append({"state": dict(state), "action_m": float(cache), "value": float(value["value"])})
        return cache
    return decide, lambda: calls


def pair_binding(arm, route, checkpoint, registry, script_sha, live_sha):
    return {
        "protocol_sha256": registry["protocol_sha"],
        "amendment_sha256": registry["amendment_sha"],
        "script_sha256": script_sha,
        "routes_sha256": registry["routes_sha"],
        "native_sha256": registry["native_sha"],
        "checkpoint_sha256": checkpoint["record"]["sha256"],
        "actor_sha256": checkpoint["record"]["actor_sha256"],
        "scenario_sha256": route["scenario_sha256"],
        "live_archive_sha256": live_sha,
        "arm": arm, "route_id": route["id"],
    }


def run_pair(arm, route, checkpoint, registry, run, native, identity, h, script_sha):
    path, live_sha, live = live_archive(run, arm, route["id"], h)
    output_path = run / "timing" / "pairs" / arm / f"{route['id']}.json"
    binding = pair_binding(arm, route, checkpoint, registry, script_sha, live_sha)
    if output_path.exists():
        cached = h["read"](output_path)
        if cached.get("bindings") != binding:
            raise ValueError(f"existing pair binding differs: {output_path}")
        return cached
    live_trace, live_commands = validate_live(arm, route, checkpoint, live, identity, h)
    trace_sink = []
    decider, calls = held_decider(checkpoint["model"], trace_sink)
    files = input_files(run, route, checkpoint)
    outcome, transitions, evaluation = h["_episode"](
        native, route["scenario"], decider, captured=True, input_files=files
    )
    held_eval = verify_evaluation(
        native, outcome, evaluation, route["scenario"], files, identity, h
    )
    if calls() != 1 or len(trace_sink) != 1:
        raise ValueError("held control called actor other than exactly once")
    if transitions[0]["status"]["tick"] != 0:
        raise ValueError("held control did not decide at launch tick zero")
    held_trace = actor_trace(
        transitions, route["scenario"], checkpoint["model"], h["geometry"], verify=False
    )
    live_first, held_first = live["transitions.json"][0], transitions[0]
    if live_first["status"] != held_first["status"] or live_trace[0]["state"] != held_trace[0]["state"]:
        raise ValueError(f"live and held launch states differ for {arm}/{route['id']}")
    if not math.isclose(float(live_first["action"]), float(held_first["action"]), abs_tol=1e-10):
        raise ValueError(f"live and held launch requests differ for {arm}/{route['id']}")
    held_like = {"outcome.json": outcome, "evaluation.json": held_eval}
    held_commands = h["_commands"](held_like, f"held {arm}/{route['id']}")
    comparison = compare_tapes(
        live_commands, held_commands, live["evaluation.json"], held_eval
    )
    live_run = run_data(live["evaluation.json"])[1]
    held_run = run_data(held_eval)[1]
    live_metrics = summary_outcome(
        live["outcome.json"], live["evaluation.json"], live_run, h["cost_kg"]
    )
    held_metrics = summary_outcome(outcome, held_eval, held_run, h["cost_kg"])
    record = {
        "schema": "physical-reference-timing-pair-v1",
        "arm": arm, "route_id": route["id"],
        "distance_m": float(route["distance_m"]),
        "elevation_m": float(route["elevation_m"]),
        "distance_band": route["distance_band"],
        "elevation_group": route["elevation_group"],
        "bindings": binding,
        "launch": {
            "policy_state": held_trace[0]["state"],
            "live_request_m": float(live_first["action"]),
            "held_request_m": float(held_first["action"]),
            "state_equal": True, "request_equal": True,
            "held_actor_calls": calls(),
            "live_decisions_reproduced_from_frozen_actor": len(live_trace),
        },
        "live": live_metrics, "launch_hold": held_metrics,
        "command_comparison": comparison,
        "paired_outcome_deltas_held_minus_live": {
            key: (
                float(held_metrics[key]) - float(live_metrics[key])
                if isinstance(held_metrics.get(key), (int, float))
                and isinstance(live_metrics.get(key), (int, float))
                else None
            )
            for key in ("fuel_kg", "flight_time_s", "abs_center_m", "cost_kg_equivalent")
        },
        "held_evaluation_sha256": hashlib.sha256(h["_json_bytes"](held_eval)).hexdigest(),
        "held_native_evaluation_verified": True,
        "diagnostic_only": True, "not_a_landing_proof": True,
    }
    write_new(output_path, record, h["write"])
    return record


def old_histories(route, identity, h):
    result = {}
    for label, path in OLD_HISTORY.items():
        archive = h["_read_transfer_archive"](path)
        if archive["scenario.json"] != route["scenario"]:
            raise ValueError(f"prior {label} history scenario differs from reg-400")
        evaluation = archive["evaluation.json"]
        release = next(
            (row["status"] for row in archive["transitions.json"]
             if row.get("status", {}).get("tick") == RELEASE_TICK),
            None,
        )
        boost = next(
            (row for row in evaluation.get("execution", {}).get("controller_updates", [])
             if row.get("physics_step") == 120
             and row.get("frame", {}).get("metrics", {}).get("transfer.phase") == "boost"),
            None,
        )
        effective = (
            boost["frame"]["metrics"].get("transfer.boost_apex_target_m")
            if boost else None
        )
        expected = HISTORY_HEIGHTS[label]
        if effective is not None and not math.isclose(float(effective), expected, abs_tol=1e-9):
            raise ValueError(f"prior {label} boost reference differs from preregistration")
        sources = evaluation.get("evidence_before", {}).get("source_files", [])
        result[label] = {
            "path": str(path), "sha256": h["digest"](path),
            "archive": archive, "release": release,
            "effective_reference_at_tick_120_m": effective,
            "same_native_source_identity": sources == identity.get("source_files"),
            "commands": h["_commands"](archive, f"prior {label} history"),
        }
    return result


def prefix_comparison(new_commands, old_commands):
    a = [row for row in new_commands if row[0] < RELEASE_TICK]
    b = [row for row in old_commands if row[0] < RELEASE_TICK]
    first, differences = None, 0
    for i in range(max(len(a), len(b))):
        x = a[i] if i < len(a) else None
        y = b[i] if i < len(b) else None
        if x != y:
            differences += 1
            if first is None:
                first = {"index": i, "new": x, "old": y}
    return {
        "new_prefix_commands": len(a), "old_prefix_commands": len(b),
        "differing_rows": differences, "exact": differences == 0,
        "first_difference": first,
    }


def state_delta(new, old):
    if new is None or old is None:
        return None
    a, b = new.get("observation", {}), old.get("observation", {})
    result = {}
    for name in (
        "target_dx_m", "height_above_target_m", "fuel_kg", "sim_time_s",
        "attitude_rad", "angular_rate_radps",
    ):
        if isinstance(a.get(name), (int, float)) and isinstance(b.get(name), (int, float)):
            result[name + "_new_minus_old"] = float(a[name]) - float(b[name])
    for axis in ("x", "y"):
        x = a.get("velocity_mps", {}).get(axis)
        y = b.get("velocity_mps", {}).get(axis)
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            result["velocity_" + axis + "_mps_new_minus_old"] = float(x) - float(y)
    return result


def run_history(label, arm, route, checkpoint, registry, run, native, identity, old, h, script_sha):
    height = HISTORY_HEIGHTS[label]
    output_path = run / "timing" / "history" / arm / f"{label}.json"
    binding = {
        "protocol_sha256": registry["protocol_sha"],
        "amendment_sha256": registry["amendment_sha"],
        "script_sha256": script_sha, "routes_sha256": registry["routes_sha"],
        "native_sha256": registry["native_sha"],
        "checkpoint_sha256": checkpoint["record"]["sha256"],
        "actor_sha256": checkpoint["record"]["actor_sha256"],
        "scenario_sha256": route["scenario_sha256"],
        "history": label, "preparation_reference_m": height,
        "release_tick": RELEASE_TICK, "old_history_archive_sha256": old["sha256"],
    }
    if output_path.exists():
        saved = h["read"](output_path)
        if saved.get("bindings") != binding:
            raise ValueError(f"existing history binding differs: {output_path}")
        return saved, None
    trace_sink, calls = [], 0
    def decide(state):
        nonlocal calls
        tick = int(round(float(state["elapsed_s"]) * HZ))
        if tick < RELEASE_TICK:
            return height
        action, details = checkpoint["model"].act(state, None)
        calls += 1
        trace_sink.append({
            "tick": tick, "state": dict(state),
            "action_m": float(action), "value": float(details["value"]),
        })
        return action
    files = input_files(run, route, checkpoint)
    outcome, transitions, evaluation = h["_episode"](
        native, route["scenario"], decide, captured=True, input_files=files
    )
    verified = verify_evaluation(native, outcome, evaluation, route["scenario"], files, identity, h)
    commands = h["_commands"](
        {"outcome.json": outcome, "evaluation.json": verified},
        f"history {arm}/{label}",
    )
    if any(row["tick"] < RELEASE_TICK for row in trace_sink):
        raise ValueError("history actor was evaluated before tick 480")
    run_obj = run_data(verified)[1]
    metrics = summary_outcome(outcome, verified, run_obj, h["cost_kg"])
    release_status = next(
        (row["status"] for row in transitions if row.get("status", {}).get("tick") == RELEASE_TICK),
        None,
    )
    release_request = next(
        (float(row["action"]) for row in transitions
         if row.get("status", {}).get("tick") == RELEASE_TICK),
        None,
    )
    metrics.update({
        "release_tick_present": release_status is not None,
        "release_status": release_status,
        "release_request_m": release_request,
        "release_request_minus_preparation_m": (
            release_request - height if release_request is not None else None
        ),
        "policy_release_inference_calls": calls,
        "release_actor_trace": trace_sink,
    })
    phase_rows = phase_timeline(verified)
    tape = command_map(commands)
    powered = [
        {
            "physics_step": tick, "sim_time_s": tick / HZ,
            "command": {"throttle_frac": tape[tick][0], "target_attitude_rad": tape[tick][1]},
        }
        for tick in sorted(tape)
        if tick >= RELEASE_TICK and phase_at(tick, phase_rows) == "boost" and tape[tick][0] > 0
    ]
    metrics["powered_boost_command_count_after_release"] = len(powered)
    metrics["first_powered_command_at_or_after_release"] = powered[0] if powered else None
    old_release = old["release"]
    old_prefix = prefix_comparison(commands, old["commands"])
    old_cmp = {
        "old_archive_sha256": old["sha256"], "scenario_equal": True,
        "same_native_source_identity": old["same_native_source_identity"],
        "old_effective_reference_at_tick_120_m": old["effective_reference_at_tick_120_m"],
        "new_prefix_vs_old_before_tick_480": old_prefix,
        "release_state_exact_equal": release_status == old_release,
        "release_state_delta_new_minus_old": state_delta(release_status, old_release),
        "old_release_phase": old_release.get("phase") if old_release else None,
        "new_release_phase": release_status.get("phase") if release_status else None,
        "claim_limit": (
            "exact source parity"
            if old["same_native_source_identity"]
            else "historical command/state comparison; native source identities differ"
        ),
    }
    record = {
        "schema": "physical-reference-400m-history-v1",
        "arm": arm, "route_id": route["id"], "history": label,
        "preparation_reference_m": height, "release_tick": RELEASE_TICK,
        "release_time_s": RELEASE_TICK / HZ, "bindings": binding,
        "outcome": metrics, "old_prefix_comparison": old_cmp,
        "evaluation_sha256": hashlib.sha256(h["_json_bytes"](verified)).hexdigest(),
        "native_evaluation_verified": True,
        "diagnostic_only": True, "not_a_landing_proof": True,
    }
    write_new(output_path, record, h["write"])
    transient = {
        "outcome": outcome, "transitions": transitions,
        "evaluation": verified, "commands": commands,
    }
    return record, transient


def describe_history_pair(low, high, low_transient, high_transient):
    lo, hi = low["outcome"], high["outcome"]
    result = {
        "low_release_request_m": lo["release_request_m"],
        "high_release_request_m": hi["release_request_m"],
        "high_minus_low_release_request_m": (
            hi["release_request_m"] - lo["release_request_m"]
            if hi["release_request_m"] is not None and lo["release_request_m"] is not None
            else None
        ),
        "release_state_delta_high_minus_low": state_delta(
            hi["release_status"], lo["release_status"]
        ),
        "release_low_minus_preparation_m": lo["release_request_minus_preparation_m"],
        "release_high_minus_preparation_m": hi["release_request_minus_preparation_m"],
        "first_powered_boost_difference_after_release": None,
        "low_outcome": {
            key: lo.get(key) for key in (
                "diagnostic_observed_landing", "physical_outcome", "mission_outcome",
                "fuel_kg", "flight_time_s", "abs_center_m", "cost_kg_equivalent",
                "first_powered_command_at_or_after_release",
            )
        },
        "high_outcome": {
            key: hi.get(key) for key in (
                "diagnostic_observed_landing", "physical_outcome", "mission_outcome",
                "fuel_kg", "flight_time_s", "abs_center_m", "cost_kg_equivalent",
                "first_powered_command_at_or_after_release",
            )
        },
        "high_minus_low_outcome": {
            key: (
                float(hi[key]) - float(lo[key])
                if isinstance(hi.get(key), (int, float)) and isinstance(lo.get(key), (int, float))
                else None
            )
            for key in ("fuel_kg", "flight_time_s", "abs_center_m", "cost_kg_equivalent")
        },
        "best_continuation_claim": False,
    }
    if low_transient and high_transient:
        result["first_powered_boost_difference_after_release"] = compare_tapes(
            low_transient["commands"], high_transient["commands"],
            low_transient["evaluation"], high_transient["evaluation"],
            start_tick=RELEASE_TICK,
        )["first_powered_difference_during_boost"]
    return result


def aggregate(pairs):
    cells = defaultdict(list)
    for row in pairs:
        cells[f"{row['distance_band']}/{row['elevation_group']}"].append(
            row["live"]["launch_height_m"]
        )
    changed = defaultdict(list)
    for row in pairs:
        label = "altered" if row["command_comparison"]["differing_physics_steps"] else "identical"
        changed[label].append(row)
    outcomes = {}
    for label, rows in changed.items():
        outcomes[label] = {
            "pairs": len(rows),
            "physical_outcome_pairs": dict(Counter(
                f"held={row['launch_hold']['physical_outcome']};live={row['live']['physical_outcome']}"
                for row in rows
            )),
            "held_minus_live_fuel_kg": stats(row["paired_outcome_deltas_held_minus_live"]["fuel_kg"] for row in rows),
            "held_minus_live_flight_time_s": stats(row["paired_outcome_deltas_held_minus_live"]["flight_time_s"] for row in rows),
            "held_minus_live_abs_center_m": stats(row["paired_outcome_deltas_held_minus_live"]["abs_center_m"] for row in rows),
            "held_minus_live_cost_kg_equivalent": stats(row["paired_outcome_deltas_held_minus_live"]["cost_kg_equivalent"] for row in rows),
        }
    return {
        "panel_pairs": len(pairs),
        "exact_full_tape_pairs": sum(row["command_comparison"]["exact_full_tape_match"] for row in pairs),
        "changed_command_pairs": sum(bool(row["command_comparison"]["differing_physics_steps"]) for row in pairs),
        "powered_boost_difference_pairs": sum(row["command_comparison"]["first_powered_difference_during_boost"] is not None for row in pairs),
        "native_full_tapes_recomputed": 2 * len(pairs),
        "launch_height_overall": stats(row["live"]["launch_height_m"] for row in pairs),
        "launch_height_by_distance_and_elevation": {
            key: stats(values) for key, values in sorted(cells.items())
        },
        "live_request_range_m": stats(row["live"]["request_range_m"] for row in pairs),
        "live_sampled_vehicle_height_range_m": stats(row["live"]["sampled_height_range_m"] for row in pairs),
        "outcomes_by_command_effect": outcomes,
        "diagnostic_only": True, "not_a_landing_proof": True,
    }


def markdown(result):
    summary = result["summary"]
    lines = [
        "# Physical-reference timing diagnostics", "",
        "Paired command and behavior diagnostics only. Observed landings are not scored proofs or competence evidence.", "",
        "## Reserved launch-hold comparisons", "",
        f"- Paired routes: {summary['panel_pairs']} across nine sealed fits.",
        f"- Exact full actuator tapes: {summary['exact_full_tape_pairs']}.",
        f"- Changed full actuator tapes: {summary['changed_command_pairs']}.",
        f"- Pairs with a changed powered command during native boost: {summary['powered_boost_difference_pairs']}.",
        f"- Native command hashes independently recomputed from full action arrays: {summary['native_full_tapes_recomputed']}/{2 * summary['panel_pairs']}.",
        "",
        "| Distance / elevation | n | Min | Q1 | Median | Mean | Q3 | Max |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, cell in summary["launch_height_by_distance_and_elevation"].items():
        lines.append(
            f"| {key} | {cell['n']} | {cell['min']:.3f} | {cell['q1']:.3f} | "
            f"{cell['median']:.3f} | {cell['mean']:.3f} | {cell['q3']:.3f} | {cell['max']:.3f} |"
        )
    lines.extend([
        "", "Outcome deltas for altered-command and identical-tape routes are separated in results.json. Each route row contains the first differing simulator physics step and its time in seconds.",
        "", "## Exposed 400 m matched histories", "",
        "The prior effective physical references are 63.02824590868907 m (old 0.75) and 99.02824590868906 m (old 1.25). The actor begins at physics tick 480 (4.0 s). No best-continuation claim is made.", "",
        "| Fit | Low release (m) | High release (m) | High minus low (m) | Low observed landing | High observed landing |",
        "| --- | ---: | ---: | ---: | --- | --- |",
    ])
    for arm, row in sorted(result["histories"].items()):
        lines.append(
            f"| {arm} | {row['low_release_request_m']:.3f} | {row['high_release_request_m']:.3f} | "
            f"{row['high_minus_low_release_request_m']:.3f} | "
            f"{row['low_outcome']['diagnostic_observed_landing']} | "
            f"{row['high_outcome']['diagnostic_observed_landing']} |"
        )
    lines.extend(["", "Per-fit history entries include tick-480 state separation, release requests, post-release powered commands, outcomes, and comparisons with the prior four-second command/state prefixes.", ""])
    return "\n".join(lines)


def run(args):
    h = helpers()
    run_root = args.run_root.resolve(strict=True)
    registry = load_registry(run_root, h)
    native = h["native_module"](registry["native_path"])
    identity = h["_native_identity"](native)
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    script_sha = h["digest"](Path(__file__).resolve())
    rows_doc = h["read"](registry["routes_path"])
    reg400 = next(
        row for row in rows_doc
        if row.get("group") == "regression"
        and float(row.get("distance_m", -1)) == 400.0
        and float(row.get("elevation_m", 1)) == 0.0
    )
    reg400_path = Path(reg400["scenario"]).resolve(strict=True)
    reg400_scenario = h["read"](reg400_path)
    if h["digest"](reg400_path) != reg400["scenario_sha256"]:
        raise ValueError("registered 400 m scenario hash differs")
    history_route = {
        **reg400, "scenario_path": reg400_path, "scenario": reg400_scenario,
        "distance_band": "short", "elevation_group": "flat",
    }
    old = old_histories(history_route, identity, h)
    selected_arms = args.arm or list(ARMS)
    if set(selected_arms) - set(ARMS):
        raise ValueError(f"unknown arms: {sorted(set(selected_arms) - set(ARMS))}")
    pairs, done = [], 0
    total = len(selected_arms) * 72
    for arm in selected_arms:
        checkpoint = registry["checkpoints"][arm]
        for route in registry["routes"].values():
            pairs.append(run_pair(
                arm, route, checkpoint, registry, run_root, native, identity, h, script_sha
            ))
            done += 1
            if done % 24 == 0 or done == total:
                print(f"launch-hold pairs: {done}/{total}", flush=True)

    histories = {}
    for arm in selected_arms:
        checkpoint = registry["checkpoints"][arm]
        low, low_raw = run_history(
            "low", arm, history_route, checkpoint, registry, run_root,
            native, identity, old["low"], h, script_sha,
        )
        high, high_raw = run_history(
            "high", arm, history_route, checkpoint, registry, run_root,
            native, identity, old["high"], h, script_sha,
        )
        histories[arm] = describe_history_pair(low, high, low_raw, high_raw)
        if low_raw:
            low["old_prefix_comparison"]["new_prefix_vs_old_before_tick_480"] = prefix_comparison(
                low_raw["commands"], old["low"]["commands"]
            )
        if high_raw:
            high["old_prefix_comparison"]["new_prefix_vs_old_before_tick_480"] = prefix_comparison(
                high_raw["commands"], old["high"]["commands"]
            )
        print(f"400 m history diagnostics: {arm}", flush=True)

    result = {
        "schema": "physical-reference-timing-results-v1",
        "protocol_sha256": registry["protocol_sha"],
        "amendment_sha256": registry["amendment_sha"],
        "run_bindings": {
            "freeze_sha256": h["digest"](registry["freeze_path"]),
            "routes_sha256": registry["routes_sha"],
            "native_sha256": registry["native_sha"],
            "script_sha256": script_sha,
        },
        "summary": aggregate(pairs),
        "pairs": pairs,
        "histories": histories,
        "history_reference": {
            "low_archive_sha256": old["low"]["sha256"],
            "high_archive_sha256": old["high"]["sha256"],
            "low_source_identity_matches": old["low"]["same_native_source_identity"],
            "high_source_identity_matches": old["high"]["same_native_source_identity"],
            "best_continuation_claim": False,
        },
        "diagnostic_only": True,
        "not_a_landing_proof": True,
    }
    results_path = run_root / "timing" / "results.json"
    report_path = run_root / "timing" / "results.md"
    write_new(results_path, result, h["write"])
    with report_path.open("x", encoding="utf-8") as stream:
        stream.write(markdown(result))
    print(f"wrote {results_path}", flush=True)
    print(f"wrote {report_path}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-root", type=Path, default=DEFAULT_RUN)
    parser.add_argument("--arm", action="append")
    args = parser.parse_args()
    run(args)


if __name__ == "__main__":
    main()
