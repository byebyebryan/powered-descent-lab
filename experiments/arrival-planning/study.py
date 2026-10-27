"""Frozen-controller arrival comparisons with complete failed-flight evidence."""
import argparse
import hashlib
import json
import shutil
import time
import traceback
from pathlib import Path

import pd_coast_native as native
from arrival import compact, encoded, read, sha, write_new
from composition_study import check_prefix

TIMING = "minimum_fuel_extended_grid_v1"
CHOICES = ["direct", "support_short", "brake_long"]
COUNTERS = ["native_steps", "model_steps", "forecast_steps", "neutral_replay_steps"]
FIELDS = {"native_steps": "physics_steps", "model_steps": "model_steps",
          "forecast_steps": "forecast_steps"}


def recipe(scenario, choice):
    """Two physical-state recipes, with no family labels or outcome queries."""
    if choice not in CHOICES[1:]:
        raise ValueError("unknown arrival recipe")
    seconds = 6.0 if choice == "support_short" else 7.5
    vx = scenario["initial_state"]["velocity_mps"]["x"]
    return {"physics_ticks": round(120*seconds), "prepare_ticks": 0,
            "thrust_accel_mps2": {"x": 0.0 if choice == "support_short" else -.35*vx/seconds,
                                   "y": 9.81}}


def eligible(row):
    return row["result"]["success"] and row["result"]["arrival_status"] in ["direct", "reached"]


def assert_selection(info):
    search = info["landing_search"]
    if not search["selector"]:
        assert info["arrival"] is not None and info["arrival"]["status"] == "native_end"
        assert search["selection_observation"] is None and not search["candidates"]
        return  # Native contact can end an unsuccessful arrival before continuation.
    assert search["selector"] == "poly_native_minimum_fuel_extended_coast_duration_grid_v1"
    pairs = [(p["coast_ticks"], p["duration_ticks"]) for p in search["candidates"]]
    expected = [(c, b) for c in [0, 60, 120, 240, 360, 480, 600, 720, 840, 960, 1080, 1200]
                for b in [720, 960, 1200, 1440, 1680, 1920, 2160, 2400, 2880, 3600, 4320]]
    assert pairs == expected, "incomplete or changed timing bank"
    passing = [p for p in search["candidates"] if p.get("result") == "predicted_target_landing"]
    if not passing:
        assert search["no_plan"] and search["chosen_coast_ticks"] is None
        return
    best = max(passing, key=lambda p: p["remaining_fuel_kg"])
    assert not search["no_plan"]
    assert (best["coast_ticks"], best["duration_ticks"]) == (
        search["chosen_coast_ticks"], search["chosen_duration_ticks"])
    assert info["native_success"]
    assert best["remaining_fuel_kg"] == info["observation"]["fuel_kg"]
    assert best["contact_tick"] == info["physics_steps"]


class Budget:
    def __init__(self, root, allocation):
        self.root, self.a = Path(root), allocation
        self.counts = dict.fromkeys(COUNTERS, 0)
        self.counts.update(originals=0, reconstructions=0, goal_generation_steps=0)
        self.started = time.time()
        self.ledger = self.root/"events.jsonl"
        self.ledger.open("x").close()

    def total(self):
        return sum(self.counts[k] for k in COUNTERS)

    def remaining(self):
        return self.a["max_steps"]-self.total()

    def check(self, reserve=0):
        if time.time() >= self.a["deadline"] or self.remaining() < reserve:
            raise RuntimeError("declared time/work reservation exhausted")
        if shutil.disk_usage(self.root).free < 40*1024**3:
            raise RuntimeError("free-space reserve")
        study_root = Path(self.a.get("study_root", self.root))
        size = sum(p.stat().st_size for p in study_root.rglob("*") if p.is_file())
        if size > self.a.get("max_bytes", 12*1024**3):
            raise RuntimeError("artifact allowance exhausted")

    def event(self, kind, case, counts, **details):
        for key, value in counts.items():
            self.counts[key] += value
        with self.ledger.open("a") as stream:
            stream.write(encoded({"kind": kind, "case": case, "counts": counts, **details})+"\n")
        self.check()

    def receipt(self):
        self.check()
        return {"counts": self.counts, "total_steps": self.total(),
                "seconds": time.time()-self.started, "optimizer_steps": 0,
                "event_sha256": sha(self.ledger)}


def goal_program(case, budget, category):
    if "recipe" not in case:
        assert case["choice"] == "direct"
        return {"arrival": None, "land": True}
    ticks = case["recipe"]["physics_ticks"]
    budget.check(ticks)
    try:
        generated = json.loads(native.generate_witness(
            encoded(read(case["scenario_path"])), encoded(case["recipe"])))
    except BaseException:
        budget.event("goal_fault_reservation", case["id"],
                     {"native_steps": ticks, "goal_generation_steps": ticks}, category=category)
        raise
    budget.event("goal", case["id"], {"native_steps": generated["native_steps"],
                 "goal_generation_steps": generated["native_steps"]}, category=category,
                 generated_sha256=hashlib.sha256(encoded(generated).encode()).hexdigest())
    if not generated["admitted"] or generated["request"] != case["program"]["arrival"]:
        raise RuntimeError("native goal reconstruction differs")
    return {"arrival": generated["request"], "land": True}


def invoke(budget, case, captured=False, forced=None, category="originals", inputs=None):
    budget.check(2_000_002)
    program = goal_program(case, budget, category) if forced is None else forced
    descriptor = {"schema_version": 1, "implementation": "arrival-planning-v1",
                  "checkpoint_sha256": None, "configuration": {
                      "choice": case["choice"], "program": program,
                      "timing_selection": TIMING, "actuation_profile": "native_pair_v2",
                      "native_library_sha256": sha(native.__file__)}}
    episode = native.ArrivalEpisode(encoded(read(case["scenario_path"])), encoded(program),
                                    captured, encoded(descriptor), inputs or [],
                                    actuation_profile="native_pair_v2", timing_selection=TIMING)
    budget.counts[category] += 1
    started, cpu = time.perf_counter(), time.process_time()
    fault = False
    try:
        episode.execute(budget.remaining())
    except BaseException:
        fault = True
        raise
    finally:
        info = json.loads(episode.status_json())
        budget.event("episode", case["id"], {k: info[f] for k, f in FIELDS.items()},
                     category=category, captured=captured, fault=fault,
                     fingerprint=info["fingerprint"])
    return episode, program, {"episode_wall_seconds": time.perf_counter()-started,
                              "episode_process_cpu_seconds": time.process_time()-cpu}


def capture(budget, case, item, allocation_path, expected):
    info = expected["info"]
    work = sum(info[f] for f in FIELDS.values())
    goal = case.get("recipe", {}).get("physics_ticks", 0)
    budget.check(3*work+3*info["physics_steps"]+3*goal+2_000_002)
    folder = budget.root/"captures"/case["id"]
    folder.parent.mkdir(exist_ok=True)
    inputs = [str(allocation_path), item["path"], case["scenario_path"], str(Path(native.__file__))]
    inputs += list(budget.a["harness_files"])
    if item.get("retained_capture"):
        inputs += [str(Path(item["retained_capture"])/n) for n in ["evaluation.json", "decisions.json", "seal.json"]]
    episode, program, _ = invoke(budget, case, True, inputs=inputs)
    budget.event("neutral_proof_reservation", case["id"], {"neutral_replay_steps": 3*info["physics_steps"]})
    saved = json.loads(episode.save_capture(str(folder)))
    if saved["info"] != info:
        raise RuntimeError("Summary/Captured differs")
    for forced in [program, None]:
        rebuilt, _, _ = invoke(budget, case, forced=forced, category="reconstructions")
        if json.loads(rebuilt.finish_json())["info"] != info:
            raise RuntimeError("controller or regenerated-goal reconstruction differs")
    prefix = None
    if item.get("retained_capture"):
        prefix = check_prefix(folder, item["retained_capture"])
        write_new(folder/"prefix-proof.json", prefix)
    proof = {"physical_replay": True, "controller_reconstruction": True,
             "planner_reconstruction": True, "summary_equality": True,
             "verified_target_landing": saved["verified_target_landing"],
             "capture_sha256": sha(folder/"evaluation.json"),
             "decisions_sha256": sha(folder/"decisions.json"),
             "timing_selection": TIMING, "prefix_preserved": prefix["passed"] if prefix else None,
             "case": case["id"], "choice": case["choice"], "capture": str(folder)}
    write_new(folder/"proof.json", proof)
    return proof


def validate_allocation(allocation):
    assert sha(native.__file__) == allocation["native_sha256"]
    for path, digest in allocation["harness_files"].items():
        assert sha(path) == digest, "harness source drift"
    ledger = json.loads(native.source_identity_json())
    for identity in ledger["source_files"]:
        assert sha(identity["path"]) == identity["sha256"], "native source drift"
    ids = set()
    for item in allocation["cases"]:
        assert sha(item["path"]) == item["sha256"]
        case = read(item["path"])
        assert case["id"] not in ids
        ids.add(case["id"])
        assert sha(case["scenario_path"]) == case["scenario_sha256"]
        assert case["choice"] in CHOICES
        assert case["choice"] == "direct" or "recipe" in case
    return ledger


def run(allocation_path):
    allocation_path = Path(allocation_path).resolve()
    a = read(allocation_path)
    ledger = validate_allocation(a)
    root = Path(a["output"])
    root.mkdir()
    budget = Budget(root, a)
    write_new(root/"runtime.json", {"native_path": str(Path(native.__file__)),
        "native_sha256": sha(native.__file__), "compiled_sources": ledger,
        "harness_files": a["harness_files"], "allocation_sha256": sha(allocation_path)})
    rows, captures = [], []
    try:
        for item in a["cases"]:
            case = read(item["path"])
            episode, _, cost = invoke(budget, case)
            result = json.loads(episode.finish_json())
            assert_selection(result["info"])
            write_new(root/"summaries"/(case["id"]+".json"), result)
            row = {"case": case["id"], "case_path": item["path"],
                   "state_id": case["state_id"], "population": case["population"],
                   "choice": case["choice"], "result": compact(result["info"]),
                   "measured_cost": cost, "reused": False}
            rows.append(row)
            if item["capture"]:
                if len(captures) >= a["max_captures"]:
                    raise RuntimeError("capture allocation exhausted")
                proof = capture(budget, case, item, allocation_path, result)
                row["capture"] = proof["capture"]
                captures.append(proof)
            print(encoded({"case": case["id"], "local": row["result"]["arrival_status"],
                           "landed": row["result"]["success"], "steps": budget.total()}), flush=True)
        write_new(root/"result.json", {"rows": rows, "captures": captures,
                                      "resources": budget.receipt()})
    except BaseException as error:
        write_new(root/"fault.json", {"error": repr(error), "traceback": traceback.format_exc(),
            "rows": rows, "captures": captures, "counts": budget.counts,
            "event_sha256": sha(budget.ledger)})
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("allocation", type=Path)
    run(parser.parse_args().allocation)
