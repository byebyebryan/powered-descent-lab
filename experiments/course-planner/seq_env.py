"""Drive the native live-session API and reconstruct sequential flight evidence."""
from hashlib import sha256
import json
import math
from operator import index as integer_index
from pathlib import Path
import struct
import tarfile
from tempfile import TemporaryDirectory

from executor import BANK, HORIZON, comparable, coast_crossing, digest, read, requested_course, shortlist, write
from seq_policy import SEQUENTIAL_ACTIONS

LIMIT = 24_000_000
PLANNER_TICKS = 60


def checked_action_index(value):
    if isinstance(value, bool):
        raise ValueError("policy selected an invalid high-level request index")
    try:
        value = integer_index(value)
    except TypeError as error:
        raise ValueError("policy selected an invalid high-level request index") from error
    if not 0 <= value < len(SEQUENTIAL_ACTIONS):
        raise ValueError("policy selected an invalid high-level request index")
    return value


def projected_crossing(state):
    # The terminal controller can still be available when the coast datum
    # has already been passed. Expose that state without a fabricated crossing.
    if state["height_above_target_m"] <= 5:
        return None
    try:
        return coast_crossing(state)
    except ValueError:
        return None


def observation_features(state, direction, used, rejected):
    crossing = projected_crossing(state)
    x, t = crossing or (0., 0.)
    v = state["velocity_mps"]
    attitude = state["attitude_rad"]
    return [state["target_dx_m"] * direction / 1000, state["height_above_target_m"] / 600,
            v["x"] * direction / 180, v["y"] / 60, math.sin(attitude) * direction, math.cos(attitude),
            state["angular_rate_radps"] * direction / 2, state["fuel_kg"] / 6300,
            x * direction / 500, t / 12, float(crossing is not None), float(used), float(rejected)]


def legacy_features(state):
    crossing = projected_crossing(state)
    if crossing is None:
        return None
    v = state["velocity_mps"]
    x, t = crossing
    return [abs(v["x"]), -v["y"], state["height_above_target_m"],
            x * (1 if v["x"] >= 0 else -1), t]


def try_correction(ep, state, action, single_decision_baseline):
    if projected_crossing(state) is None:
        raise ValueError("correction has no supported coast crossing")
    request = requested_course(action, state)
    catalog = json.loads(ep.sequential_catalog(json.dumps(request), BANK, LIMIT))
    endpoints = shortlist(catalog)
    skipped = []
    preview_count = 0
    if endpoints:
        direct = json.loads(ep.sequential_preview(None, LIMIT))
        if direct["origin_tick"] != state["physics_step"]:
            raise ValueError("direct preview started from a different live state")
        for endpoint in endpoints:
            key = endpoint["endpoint_id"]
            preview = json.loads(ep.sequential_preview(key, LIMIT))
            if preview.get("preview_skipped"):
                skipped.append(dict(endpoint_id=key, reason=preview["reason"],
                                    work_used=preview["work_used"]))
                break
            if preview["origin_tick"] != direct["origin_tick"] or preview["endpoint_id"] != key:
                raise ValueError("correction preview does not bind the live decision and endpoint")
            preview_count += 1
            if comparable(direct, preview):
                applied = json.loads(ep.sequential_apply(key, LIMIT))
                if applied["observation"] != endpoint["predicted_handoff"] or preview["handoff"] != endpoint["predicted_handoff"]:
                    raise ValueError("live correction diverged from the qualifying forecast")
                return applied, True, preview_count, None, skipped
    reject = ep.sequential_decline_and_commit if single_decision_baseline else ep.sequential_reject
    status = json.loads(reject(LIMIT))
    return status, False, preview_count, status.get("rejection_guard"), skipped


def finish_outcome(info, final, trace, landing=None):
    charged = sum(info.get(field, 0) for field in
                  ("physics_steps", "forecast_steps", "course_forecast_steps", "sequential_preview_steps"))
    if info["faulted"] or charged != info["work_used"] or not 0 < charged <= LIMIT:
        raise ValueError("sequential episode faulted or exceeded native work")
    metrics = info["sequential"]["geometry"]
    landed = final["physical_outcome"] == "landed_on_target" and final["mission_outcome"] == "success"
    steps = final["physics_step"]
    if (landed != info["native_success"] or steps != info["physics_steps"] or steps != metrics["physical_steps"]
            or metrics["sample_count"] != steps + 1):
        raise ValueError("native terminal outcome and sequential geometry disagree")
    attempts = [step for step in trace if step["action"] in SEQUENTIAL_ACTIONS[2:]]
    if landed and (landing is None or not math.isfinite(landing["touchdown_center_offset_m"])):
        raise ValueError("target touchdown has no native landing-center measurement")
    elapsed = (steps - trace[0]["tick"]) / 120
    error = abs(landing["touchdown_center_offset_m"]) if landed else None
    return dict(metrics, landed=landed, work=info["work_used"], outcome=final["physical_outcome"],
                mission=final["mission_outcome"], stop=info["stop"],
                flight_time_s=elapsed, touchdown_error_m=error,
                applied=sum(step["applied"] for step in attempts),
                preview_count=sum(step["preview_count"] for step in attempts), requests=len(attempts),
                rejected=sum(not step["applied"] for step in attempts), handoff=info["handoff"],
                attempt_charge=sum(step["work"] for step in attempts))


def drive(ex, cell, offset, decide, *, files=(), capture_dir=None, single_decision_baseline=False):
    path = Path(cell["path"])
    if digest(path) != cell["sha256"]:
        raise ValueError(f"declared origin changed at {path}")
    inputs = {str(Path(p).resolve(strict=True)): digest(p) for p in (*files, path, ex.runtime)}
    config = dict(policy_start_tick=offset, input_hashes=inputs, sequential=True,
                  single_decision_baseline=single_decision_baseline)
    ep = ex.episode(path, capture_dir is not None, config=config, input_paths=list(inputs))
    status = json.loads(ep.sequential_start(offset, LIMIT, single_decision_baseline))
    if status["stop"] is not None or status["observation"]["physics_step"] != offset:
        raise ValueError("the planner must enter at its declared live airborne tick")
    trace = []
    used = rejected = False
    while status["stop"] is None:
        state, start_work = status["observation"], status["work_used"]
        tick = state["physics_step"]
        if tick % PLANNER_TICKS or tick >= HORIZON:
            raise ValueError("off-grid sequential planner state")
        correction = not used and projected_crossing(state) is not None
        mask = [not single_decision_baseline, True, correction, correction, correction]
        x = observation_features(state, cell["direction"], used, rejected)
        action_index, logp, value = decide(state, x, mask)
        action_index = checked_action_index(action_index)
        if not mask[action_index]:
            raise ValueError("policy selected an unavailable high-level request")
        action = SEQUENTIAL_ACTIONS[action_index]
        applied, count = False, 0
        rejection_guard, skipped_previews = None, []
        try:
            if action == "wait":
                status = json.loads(ep.sequential_wait(LIMIT))
            elif action == "direct":
                status = json.loads(ep.sequential_commit(LIMIT))
            else:
                status, applied, count, rejection_guard, skipped_previews = try_correction(
                    ep, state, action, single_decision_baseline
                )
                used |= applied
                rejected = not applied
        except ValueError as error:
            info = json.loads(ep.status_json())
            raise ValueError(
                f"{cell['origin']} offset {offset}, tick {tick}, action {action}, "
                f"attitude {state['attitude_rad']}, native stop {info['stop']}: {error}"
            ) from error
        end = status["observation"]["physics_step"]
        if not tick < end <= HORIZON:
            raise ValueError("a sequential transition did not advance the live clock")
        step = dict(tick=tick, next_tick=end, action=action, action_index=action_index,
                    features=x, eligible=mask, logp=logp, value=value, applied=applied,
                    preview_count=count, work=status["work_used"]-start_work)
        if rejection_guard is not None:
            step["rejection_guard"] = rejection_guard
        if skipped_previews:
            step["skipped_previews"] = skipped_previews
        trace.append(step)
    if capture_dir is None:
        data = json.loads(ep.finish_json())
        summary = data["summary"]
        return finish_outcome(data["info"], summary["final_state"], trace,
                              summary["manifest"]["summary"].get("landing")), trace
    receipt = json.loads(ep.save_capture(str(capture_dir)))
    ev = read(capture_dir/"evaluation.json")
    info = read(capture_dir/"decisions.json")
    flight = ev["execution"]["episode"]
    outcome = finish_outcome(info, flight["final_state"], trace,
                             flight["run"]["manifest"]["summary"].get("landing"))
    verify_capture(capture_dir, ex, inputs, receipt, ev, info, outcome)
    return outcome, trace


def verify_capture(path, ex, inputs, receipt, ev, info, outcome):
    evaluation_hash = digest(path/"evaluation.json")
    assert evaluation_hash == read(path/"seal.json")["evaluation_sha256"]
    assert receipt["info"] == info and ev["execution"]["descriptor"] == info["descriptor"]
    assert ev["agent_descriptor_unchanged"] and ev["evidence_before"] == ev["evidence_after"]
    assert ev["evidence_before"]["source_files"] == ex.identity["source_files"]
    assert {x["path"]:x["sha256"] for x in ev["evidence_before"]["input_files"]} == inputs
    assert ev["integrity_passed"] and receipt["integrity_passed"] and receipt["replay"] == ev["replay"]
    assert ev["replay"]["physical_prefix_verified"] and ev["replay"]["complete_episode_verified"]
    assert receipt["neutral_replay_passes"] == 3
    flight = ev["execution"]["episode"]
    assert flight["failure"] is None and flight["stop"] == outcome["stop"]
    assert flight["limits"] == dict(hard_end_physics_step=HORIZON, command_coverage_end_physics_step=HORIZON)
    assert flight["final_state"]["physics_step"] == receipt["native_replay_steps"] == outcome["physical_steps"]
    assert ev["verified_target_landing"] == receipt["verified_target_landing"] == outcome["landed"]
    if outcome["landed"]:
        assert flight["incoming_contact"]["state"]["physics_step"] == outcome["physical_steps"]
    tick_commands = flight["run"]["actions"]
    tape = sha256(b"".join(struct.pack("<Qdd", a["physics_step"], a["command"]["throttle_frac"],
                                      a["command"]["target_attitude_rad"]) for a in tick_commands)).hexdigest()
    assert tape == outcome["commands_sha256"]


def seal(ex, cell, offset, decide, expected, files, archive, *, single_decision_baseline=False):
    with TemporaryDirectory(prefix="pd-sequential-replay-") as scratch:
        name = Path(scratch)/"flight"
        outcome, trace = drive(ex,cell,offset,decide,files=files,capture_dir=name,
                               single_decision_baseline=single_decision_baseline)
        if (outcome, trace) != expected:
            raise ValueError("captured and independently sampled Summary decisions differ")
        ev = read(name/"evaluation.json")
        proof = dict(verified_target_landing=outcome["landed"], integrity_passed=True, physical_replay=True,
                     controller_reconstruction=True, planner_reconstruction=True, neutral_replay_passes=3,
                     commands_sha256=outcome["commands_sha256"], physical_sha256=ev["physical_sha256"],
                     capture_sha256=digest(name/"evaluation.json"), decisions_sha256=digest(name/"decisions.json"))
        write(name/"proof.json",proof)
        write(name/"planner-transitions.json",trace)
        with tarfile.open(archive,"x:gz",compresslevel=4) as tar:
            for item in sorted(name.iterdir()):
                tar.add(item,arcname=item.name)
    return dict(proof,archive=str(archive),archive_sha256=digest(archive))
