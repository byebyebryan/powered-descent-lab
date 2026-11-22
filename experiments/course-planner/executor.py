"""One-decision course executor over native recovery-enabled Poly."""
from hashlib import file_digest, sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import math
from pathlib import Path
import struct
import tarfile
from tempfile import TemporaryDirectory

from learner import ACTIONS

BANK = "fixed97_plus_retro_v1"
CALL_LIMIT = 3_000_000
MAX_PREVIEWS = 6
CATALOG_LIMIT = 98 * 480
HORIZON = 10_800
GEOMETRY = ("fuel_kg", "overshoot_edge_m", "reverse_travel_m")
WORK_FIELDS = ("physics_steps", "forecast_steps", "course_forecast_steps")


def read(path):
    return json.loads(Path(path).read_bytes())


def write(path, value):
    with Path(path).open("x") as stream:
        json.dump(value, stream, allow_nan=False, indent=2, sort_keys=True)
        stream.write("\n")


def digest(path):
    with Path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def native_module(path):
    spec = spec_from_file_location("pd_coast_native", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def coast_crossing(state):
    dt = 1 / 120
    gravity = state["gravity_mps2"]
    velocity = state["velocity_mps"]
    height = state["height_above_target_m"] - 5
    b = velocity["y"] - gravity * dt / 2
    crossing = (b + math.sqrt(b * b + 2 * gravity * height)) / gravity
    ticks = 2 * math.floor(crossing / (2 * dt) + .5)
    if ticks < 2:
        raise ValueError("course start has no positive projected crossing")
    return velocity["x"] * (ticks * dt) - state["target_dx_m"], ticks / 120


def features(state):
    if state["physics_step"] != 0:
        raise ValueError("course planner takes one decision at the original start")
    velocity = state["velocity_mps"]
    x, t = coast_crossing(state)
    return [abs(velocity["x"]), -velocity["y"], state["height_above_target_m"],
            x * (1 if velocity["x"] >= 0 else -1), t]


def requested_course(action, state):
    if action not in ACTIONS:
        raise ValueError(f"unknown approach action {action}")
    if action == "direct":
        return None
    x, _ = coast_crossing(state)
    lateral = dict(center_shift_m=-math.copysign(min(140., .8 * abs(x)), x), half_width_m=25.)
    return dict(lateral=None if action == "time" else lateral,
                min_time_gain_s=0. if action == "lateral" else .4)


def native_work(info):
    work = info["work_used"]
    if info["faulted"] or work != sum(info.get(key, 0) for key in WORK_FIELDS) or not 0 < work <= CALL_LIMIT:
        raise ValueError("native execution fault or inconsistent work receipt")
    return work


def signature(endpoint):
    handoff = endpoint["predicted_handoff"]
    theta = handoff["attitude_rad"]
    velocity = handoff["velocity_mps"]
    return (endpoint["cutoff_tick"] / 240, velocity["x"] / 20, velocity["y"] / 10, math.sin(theta), math.cos(theta))


def shortlist(catalog):
    """Keep the lowest prefix cost, varied handoffs, and room for retrograde."""
    candidates = sorted(
        (e for e in catalog["endpoints"] if e["status"] == "reached" and e["cutoff_tick"] > 0 and e["fuel_used_kg"] > 0),
        key=lambda e:(e["residual"], e["fuel_used_kg"], e["cutoff_tick"], e["profile"]["index"]),
    )
    by_tape = {}
    for e in candidates:
        tape = e["cutoff_tick"], e["command_sha256"]
        previous = by_tape.setdefault(tape, e)
        if previous["predicted_handoff"] != e["predicted_handoff"]:
            raise ValueError("identical course tapes disagree on handoff")
    distinct = list(by_tape.values())
    fixed = [e for e in distinct if e["profile"]["kind"] == "constant"]
    retro = next((e for e in distinct if e["profile"]["kind"] == "retrograde"), None)
    if not fixed:
        return [retro] if retro else []
    selected = [fixed.pop(0)]
    while fixed and len(selected) < MAX_PREVIEWS - int(retro is not None):
        i = max(range(len(fixed)), key=lambda i:min(math.dist(signature(fixed[i]), signature(a)) for a in selected))
        selected.append(fixed.pop(i))
    if retro:
        selected.insert(min(2, len(selected)), retro)
    return selected


def comparable(direct, candidate):
    return candidate["landed"] and (
        not direct["landed"] or (
            candidate["fuel_kg"] <= 1.10 * direct["fuel_kg"] + 1e-8
            and candidate["overshoot_edge_m"] <= direct["overshoot_edge_m"] + 25 + 1e-8
            and candidate["reverse_travel_m"] <= direct["reverse_travel_m"] + 25 + 1e-8
        )
    )


class Executor:
    def __init__(self, runtime):
        if not __debug__:
            raise RuntimeError("flight replay assertions must be enabled")
        self.runtime = Path(runtime).resolve(strict=True)
        self.native = native_module(self.runtime)
        self.identity = json.loads(self.native.source_identity_json())
        for item in self.identity["source_files"]:
            if digest(item["path"]) != item["sha256"]:
                raise ValueError(f"native source drift at {item['path']}")
        self.grid_json = self.native.ApproachEpisode.scripted_candidate_grid_json()
        self.grid = json.loads(self.grid_json)
        if len(self.grid) != 198:
            raise ValueError("expected the exact 198-entry landing bank")

    def episode(self, path, captured, config=None, input_paths=None):
        descriptor = dict(schema_version=1, implementation="flat-airborne-course-planner-v1",
            checkpoint_sha256=None, configuration=dict(no_plan_recovery=True, **(config or {})))
        return self.native.ApproachEpisode(Path(path).read_text(), self.grid_json, captured=captured,
             input_files=input_paths, descriptor_json=json.dumps(descriptor, allow_nan=False), no_plan_recovery=True)

    def fly(self, path, request=None, candidate=None, *, captured=True, config=None, input_paths=None):
        episode = self.episode(path, captured, config, input_paths)
        if candidate is None:
            episode.step(2, CALL_LIMIT)
        else:
            episode.run_course_endpoint_v2(json.dumps(request), BANK, candidate["endpoint_id"], CALL_LIMIT)
        return episode

    def preview(self, path, request=None, candidate=None):
        episode = self.fly(path, request, candidate)
        data = json.loads(episode.finish_course_preview_json())
        info, g = data["info"], data["geometry"]
        terminal = data["summary"]["final_state"]
        landed = terminal["physical_outcome"] == "landed_on_target" and terminal["mission_outcome"] == "success"
        assert landed == info["native_success"] and g["physical_steps"] == info["physics_steps"]
        assert g["sample_count"] == g["physical_steps"] + 1
        if candidate:
            course = info["course"]
            assert course["selected_endpoint_id"] == candidate["endpoint_id"] and course["status"] == "reached"
            assert info["handoff"] == course["actual_handoff"] == candidate["predicted_handoff"]
            assert course["command_sha256"] == candidate["command_sha256"]
        return dict(landed=landed, outcome=terminal["physical_outcome"], mission=terminal["mission_outcome"],
            stop=info["stop"], branch_work=native_work(info), fingerprint=info["fingerprint"],
            handoff=info["handoff"], **g)

    def direct(self, path):
        return dict(self.preview(path), applied=False, preview_count=0, catalog_work=0, preview_work=0)

    def resolve(self, path, action, state, direct):
        if action == "direct":
            return dict(direct, request=None, chosen=None, attempts=[], work=direct["branch_work"])
        request = requested_course(action, state)
        episode = self.episode(path, False)
        catalog = json.loads(episode.course_endpoints_v2(json.dumps(request), BANK, CALL_LIMIT))
        assert json.loads(episode.physical_json()) == state
        assert 0 < catalog["forecast_steps"] <= CATALOG_LIMIT and catalog["request"] == request
        attempts = []
        chosen = None
        result = direct
        for endpoint in shortlist(catalog):
            trial = self.preview(path, request, endpoint)
            adequate = comparable(direct, trial)
            attempts.append(dict(endpoint=endpoint["endpoint_id"], adequate=adequate, **trial))
            if adequate:
                chosen, result = endpoint, trial
                break
        preview_work = sum(a["branch_work"] for a in attempts)
        selection_work = catalog["forecast_steps"] + preview_work
        return dict(result, applied=chosen is not None, preview_count=len(attempts),
            catalog_work=catalog["forecast_steps"], preview_work=preview_work, request=request,
            chosen=chosen, attempts=attempts, work=direct["branch_work"] + selection_work + result["branch_work"])

    def capture(self, path, action, outcome, bindings, archive):
        """Save the selected flight and independently reconstruct its execution."""
        if archive.exists():
            raise FileExistsError(archive)
        inputs = {str(Path(p).resolve(strict=True)): digest(p) for p in (*bindings, path, self.runtime)}
        request, choice = outcome["request"], outcome["chosen"]
        config = dict(action=action, request=request, selected_endpoint=choice["endpoint_id"] if choice else None,
                      input_hashes=inputs)
        with TemporaryDirectory(prefix="pd-course-planner-capture-") as tmp:
            captured = Path(tmp) / "flight"
            ep = self.fly(path, request, choice, config=config, input_paths=list(inputs))
            receipt = json.loads(ep.save_capture(str(captured)))
            ev = read(captured / "evaluation.json")
            info = read(captured / "decisions.json")
            evaluation_hash = digest(captured / "evaluation.json")
            assert evaluation_hash == read(captured / "seal.json")["evaluation_sha256"]
            assert receipt["info"] == info and info["descriptor"]["configuration"]["input_hashes"] == inputs
            assert ev["execution"]["descriptor"] == info["descriptor"] and ev["agent_descriptor_unchanged"]
            assert ev["evidence_before"] == ev["evidence_after"]
            assert ev["evidence_before"]["source_files"] == self.identity["source_files"]
            assert {x["path"]:x["sha256"] for x in ev["evidence_before"]["input_files"]} == inputs
            assert ev["integrity_passed"] and receipt["integrity_passed"] and receipt["replay"] == ev["replay"]
            assert ev["replay"]["physical_prefix_verified"] and ev["replay"]["complete_episode_verified"]
            assert receipt["neutral_replay_passes"] == 3
            captured_flight = ev["execution"]["episode"]
            assert captured_flight["limits"] == dict(hard_end_physics_step=HORIZON, command_coverage_end_physics_step=HORIZON)
            steps = captured_flight["final_state"]["physics_step"]
            assert captured_flight["failure"] is None and captured_flight["stop"] == outcome["stop"] == info["stop"]
            assert steps == outcome["physical_steps"] == info["physics_steps"] == receipt["native_replay_steps"]
            assert captured_flight["final_state"]["physical_outcome"] == outcome["outcome"]
            assert captured_flight["final_state"]["mission_outcome"] == outcome["mission"]
            assert ev["verified_target_landing"] == receipt["verified_target_landing"] == outcome["landed"]
            assert info["handoff"] == outcome["handoff"] and info["fingerprint"] == outcome["fingerprint"]
            actions = captured_flight["run"]["actions"]
            command_hash = sha256(b"".join(struct.pack("<Qdd", a["physics_step"], a["command"]["throttle_frac"],
                       a["command"]["target_attitude_rad"]) for a in actions)).hexdigest()
            assert command_hash == outcome["commands_sha256"]
            search = info["landing_search"]
            first = (search.get("no_plan_recovery") or {}).get("initial_no_plan", search)
            assert first["selection_observation"] == info["handoff"] and first["explicit_candidate_grid"] == self.grid
            if choice:
                assert info["course"]["actual_handoff"] == choice["predicted_handoff"]
                assert info["course"]["selected_endpoint_id"] == choice["endpoint_id"]
                assert info["course"]["command_sha256"] == choice["command_sha256"]
            else:
                assert info["handoff"]["physics_step"] == 0 and info.get("course") is None
            replay = self.fly(path, request, choice, captured=False, config=config, input_paths=list(inputs))
            assert json.loads(replay.finish_json())["info"] == info
            proof = dict(landed=outcome["landed"], verified_target_landing=outcome["landed"],
                         integrity_passed=True, physical_replay=True, controller_reconstruction=True,
                         neutral_replay_passes=3, evaluation_sha256=evaluation_hash,
                         capture_sha256=evaluation_hash, physical_sha256=ev["physical_sha256"],
                         decisions_sha256=digest(captured/"decisions.json"), commands_sha256=command_hash,
                         charged_work=2*native_work(info), replay_steps=3*steps, action=action)
            write(captured / "proof.json", proof)
            with tarfile.open(archive, "x:gz", compresslevel=4) as tar:
                for item in sorted(captured.iterdir()):
                    tar.add(item, arcname=item.name)
        return dict(proof, archive=str(archive), archive_sha256=digest(archive))
