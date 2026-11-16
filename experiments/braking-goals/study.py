"""Bounded native braking-goal study. No execution occurs on import."""
import argparse
import collections
import copy
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback

REPO = Path(os.environ.get("PD_BRAKING_REPO", Path(__file__).resolve().parents[2])).resolve()
OLD = REPO / "outputs/arrival-planning/loop-20261027T073615Z"
NATIVE = REPO / "outputs/timing-reference/loop-20261024T185303Z/native/pd_coast_native.so"
DEPS = Path(os.environ.get("PD_BRAKING_DEPS", REPO / "experiments"))
sys.path[:0] = [str(NATIVE.parent), str(DEPS / "airborne-arrival"), str(DEPS / "arrival-planning")]
import pd_coast_native as native
from arrival import compact, encoded, read, sha, write_new

# Import the older selection checker without importing another module named study.
import importlib.util
_spec = importlib.util.spec_from_file_location("retained_arrival_study", DEPS / "arrival-planning/study.py")
_old_study = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_old_study)
assert_selection = _old_study.assert_selection

CHOICES = ["direct"] + [f"t{t}-b{b}" for t in (2, 4) for b in (0, 50, 100)]
PILOT = (0, 7, 16, 23)
COUNTERS = ("native_steps", "model_steps", "forecast_steps", "neutral_replay_steps")
FIELDS = {"native_steps": "physics_steps", "model_steps": "model_steps", "forecast_steps": "forecast_steps"}
TIMING = "minimum_fuel_extended_grid_v1"


def scenarios(anchor):
    """Two directional executions per condition, sharing one original identity.

    Versioned IDs keep the corrected grid distinct from the closed unpaired
    study. Direction is crossed with every magnitude coordinate, not inferred
    from an index whose parity also selects distance.
    """
    for i, (height, vx, vy, distance) in enumerate(itertools.product(
            (450, 900), (100, 140, 180), (-20, -50), (800, 1600))):
        for side, direction in enumerate((1, -1)):
            s = copy.deepcopy(anchor)
            s.update(id=f"braking-paired-{2*i+side:03}", name=f"Descending h{height} vx{direction*vx:+} vy{vy} d{distance}",
                     description="Matched-direction braking diagnostic; two executions per original", seed=261115+i,
                     tags=["braking_goals_paired_v2", "flat", "descending"], metadata={"family": "descending_sideways",
                         "grid_version": "paired_v2", "original_id": f"braking-condition-{i:03}", "condition_index": str(i),
                         "height_m": str(height), "horizontal_speed_mps": str(vx),
                         "vertical_speed_mps": str(vy), "distance_m": str(distance), "reflection": str(direction)})
            s["sim"].update(max_time_s=90.0, sample_hz=120)
            s["mission"].pop("transfer_route", None)
            s["world"]["terrain"]["points_m"] = [{"x": -4000, "y": 0}, {"x": 4000, "y": 0}]
            s["world"]["landing_pads"] = [{"id": "pad_main", "center_x_m": 0.0, "surface_y_m": 0.0, "width_m": 36.0}]
            s["initial_state"] = {"position_m": {"x": -direction*distance, "y": height},
                                  "velocity_mps": {"x": direction*vx, "y": vy},
                                  "attitude_rad": 0.0, "angular_rate_radps": 0.0}
            yield s


def condition_index(case):
    return int(case.get("condition_index", case["state_id"].rsplit("-", 1)[1]))


def case_phase(case):
    return "pilot" if condition_index(case) in PILOT else "development"


def recipe(s, choice):
    t, b = choice.split("-")
    seconds, strength = int(t[1:]), int(b[1:])/100
    v, vehicle = s["initial_state"]["velocity_mps"], s["vehicle"]
    g = s["world"]["gravity_mps2"]
    mass = vehicle["dry_mass_kg"] + vehicle["initial_fuel_kg"]
    maximum = vehicle["max_thrust_n"]/mass
    limit = min(g*math.tan(.72), math.sqrt(max(0, maximum**2-g**2)), abs(v["x"])/seconds)
    return {"physics_ticks": 120*seconds, "prepare_ticks": 0,
            "thrust_accel_mps2": {"x": -math.copysign(strength*limit, v["x"]), "y": g}}


def physical_rule(s):
    p, v = s["initial_state"]["position_m"], s["initial_state"]["velocity_mps"]
    g = s["world"]["gravity_mps2"]
    ticks = max(1, math.ceil(120*(v["y"]+math.sqrt(v["y"]**2+2*g*max(0, p["y"]-5)))/g))
    direction = 1 if v["x"] >= 0 else -1
    past = direction*(p["x"]+v["x"]*ticks/120) > 18
    return "t4-b100" if past and abs(v["x"]) >= 140 and p["y"]+4*v["y"] > 100 else "direct"


def eligible(row):
    return bool(row["result"]["success"] and row["result"]["arrival_status"] in ("direct", "reached"))


def compare(a, b):
    shared = [k for k in a if eligible(a[k]) and eligible(b[k])]
    deltas = [a[k]["result"]["fuel_used_kg"]-b[k]["result"]["fuel_used_kg"] for k in shared]
    base = sum(a[k]["result"]["fuel_used_kg"] for k in shared)
    return {"shared_successes": len(shared), "additional_landings": sum(eligible(r) for r in b.values())-sum(eligible(r) for r in a.values()),
            "mean_saving_kg": sum(deltas)/len(deltas) if deltas else None,
            "saving_fraction": sum(deltas)/base if base else None, "saving_over_1kg": sum(x > 1 for x in deltas),
            "gains": [k for k in a if not eligible(a[k]) and eligible(b[k])],
            "losses": [k for k in a if eligible(a[k]) and not eligible(b[k])]}


def analyze(rows, cases):
    cells = collections.defaultdict(dict)
    for r in rows:
        assert r["choice"] not in cells[r["state_id"]]
        cells[r["state_id"]][r["choice"]] = r
    assert set(cells) == set(cases) and all(set(c) == set(CHOICES) for c in cells.values())
    common = [sid for sid, c in cells.items() if all(eligible(r) for r in c.values())]
    counts = {choice: sum(eligible(c[choice]) for c in cells.values()) for choice in CHOICES}
    fixed = min(CHOICES, key=lambda c: (-counts[c], sum(cells[k][c]["result"]["fuel_used_kg"] for k in common), CHOICES.index(c)))
    selected = {key: {} for key in ("direct", "constant", "rule", "hindsight")}
    for sid, c in cells.items():
        good = [r for r in c.values() if eligible(r)]
        best = min(good, key=lambda r: (r["result"]["fuel_used_kg"], CHOICES.index(r["choice"]))) if good else c["direct"]
        selected["direct"][sid] = c["direct"]
        selected["constant"][sid] = c[fixed]
        selected["rule"][sid] = c[physical_rule(cases[sid])]
        selected["hindsight"][sid] = best
    comparisons = {k: compare(selected[k], selected["hindsight"]) for k in ("direct", "constant", "rule")}
    distinct = sorted({r["choice"] for r in selected["hindsight"].values() if eligible(r)})
    def valuable(c):
        return c["additional_landings"] >= 2 or ((c["saving_fraction"] or 0) >= .01 and c["saving_over_1kg"] >= 3 and not c["losses"])
    paired = any(s.get("metadata", {}).get("grid_version") == "paired_v2" for s in cases.values())
    # The closed v1 allocation's gate is not a prospective declaration for a
    # corrected paired population. Never release training by doubling samples.
    released = not paired and len(distinct) >= 2 and all(valuable(comparisons[k]) for k in ("constant", "rule"))
    originals = {s.get("metadata", {}).get("original_id", sid) for sid, s in cases.items()}
    return {"originals": len(originals), "directional_cases": len(cells), "choices": CHOICES, "composite_successes": counts,
            "native_landings": {c: sum(r[c]["result"]["success"] for r in cells.values()) for c in CHOICES},
            "arrivals_reached": {c: sum(r[c]["result"]["arrival_status"] == "reached" for r in cells.values()) for c in CHOICES[1:]},
            "best_constant": fixed, "all_choices_common_successes": len(common), "comparisons": comparisons,
            "hindsight_distinct_choices": distinct, "learning_value_gate": released,
            "learning_gate_status": "not_declared_for_paired_grid" if paired else "closed_v1_gate",
            "selected": {role: {sid: r["case"] for sid, r in arm.items()} for role, arm in selected.items()},
            "scope": "Exposed development opportunity; hindsight is not a deployed or learned policy"}


class Budget:
    def __init__(self, root, phase_cap=None):
        self.root = Path(root)
        self.a = effective_allocation(self.root)
        self.events = self.root/"events.jsonl"
        self.counts = dict.fromkeys(COUNTERS, 0)
        self.started_total = 0
        if self.events.exists():
            for e in self.events.read_text().splitlines():
                for k, v in json.loads(e)["counts"].items():
                    self.counts[k] += v
        else:
            self.events.open("x").close()
        self.started_total = self.total()
        self.limit = min(self.a["max_steps"], self.total()+phase_cap) if phase_cap else self.a["max_steps"]
        self.check()

    def total(self):
        return sum(self.counts.values())

    def remaining(self):
        return self.limit-self.total()

    def check(self, reserve=0):
        if time.time() >= self.a["deadline"] or self.remaining() < reserve:
            raise RuntimeError("wall/work allowance exhausted")
        if shutil.disk_usage(self.root).free < self.a["min_free_bytes"]:
            raise RuntimeError("free-space reserve")
        size = sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file())
        if size > self.a["max_bytes"]:
            raise RuntimeError("study artifact allowance")
        return size

    def event(self, kind, case, counts, **details):
        assert all(k in COUNTERS and isinstance(v, int) and v >= 0 for k, v in counts.items())
        for k, v in counts.items():
            self.counts[k] += v
        with self.events.open("a") as f:
            f.write(encoded({"kind": kind, "case": case, "counts": counts, "unix": time.time(), **details})+"\n")
        self.check()


def effective_allocation(root):
    continuation = root/"continuation-allocation.json"
    return read(continuation if continuation.exists() else root/"allocation.json")


def validate(root):
    a = effective_allocation(root)
    initial = read(root/"allocation.json")
    if (root/"continuation-allocation.json").exists():
        assert a["initial_allocation_sha256"] == sha(root/"allocation.json")
        for key in ("deadline", "max_steps", "max_bytes", "max_captures", "choices", "native_sha256", "sampling_seeds"):
            assert a[key] == initial[key], ("continuation changed contract", key)
    for file, digest in initial["harness_files"].items():
        assert sha(file) == digest, ("original harness drift", file)
    assert sha(native.__file__) == a["native_sha256"]
    for file, digest in a["harness_files"].items():
        assert sha(file) == digest, ("harness drift", file)
    ledger = json.loads(native.source_identity_json())
    for item in ledger["source_files"]:
        assert sha(item["path"]) == item["sha256"], ("compiled source drift", item["path"])
    if (root/"inputs.json").exists():
        for item in read(root/"inputs.json")["items"]:
            assert sha(item["path"]) == item["sha256"]
            case = read(item["path"])
            assert sha(case["scenario_path"]) == case["scenario_sha256"]
            if "construction_path" in case:
                assert sha(case["construction_path"]) == case["construction_sha256"]
                generated = read(case["construction_path"])
                assert generated["admitted"] == case["constructed"]
                if case["constructed"]:
                    assert generated["request"] == case["program"]["arrival"]
    return a


def prepare(root):
    assert not (root/"allocation.json").exists()
    source = root/"harness-source"
    for area in ("braking-goals", "airborne-arrival", "arrival-planning"):
        for p in (REPO/"experiments"/area).glob("*.py"):
            target = source/area/p.name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as f:
                f.write(p.read_bytes())
    for name in ("braking_goal_plan.md",):
        target = source/name
        with target.open("xb") as f:
            f.write((REPO/"docs"/name).read_bytes())
    allocation = {"schema_version": 1, "deadline": 1794775821, "max_steps": 400_000_000,
        "max_captures": 192, "max_bytes": 3*1024**3, "min_free_bytes": 40*1024**3,
        "pilot_indices": list(PILOT), "native_path": str(NATIVE), "native_sha256": sha(NATIVE),
        "source_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO).decode().strip(),
        "harness_files": {str(p.resolve()): sha(p) for p in source.rglob("*") if p.is_file()},
        "choices": CHOICES, "optimizer_updates": 0, "sampling_seeds": {"train": 26111501, "validation": 26111502, "confirmation": 26111503}}
    write_new(root/"allocation.json", allocation)
    write_new(root/"runtime.json", {"native_path": str(NATIVE), "native_sha256": sha(NATIVE),
        "compiled_sources": json.loads(native.source_identity_json())})
    budget = Budget(root, 30_000_000)
    anchor = read(REPO/"fixtures/scenarios/flat_terminal_descent.json")
    items = []
    for s in scenarios(anchor):
        sp = root/"inputs"/(s["id"]+".json")
        write_new(sp, s)
        for choice in CHOICES:
            case = {"id": s["id"]+"-"+choice, "state_id": s["id"], "choice": choice,
                    "condition_index": int(s["metadata"]["condition_index"]),
                    "scenario_path": str(sp.resolve()), "scenario_sha256": sha(sp), "constructed": True,
                    "program": {"arrival": None, "land": True}}
            if choice != "direct":
                r = recipe(s, choice)
                budget.check(r["physics_ticks"])
                g = json.loads(native.generate_witness(encoded(s), encoded(r)))
                budget.event("construction", case["id"], {"native_steps": g["native_steps"]})
                gp = root/"construction"/(case["id"]+".json")
                write_new(gp, g)
                case.update(recipe=r, construction_path=str(gp.resolve()), construction_sha256=sha(gp), constructed=g["admitted"])
                if g["admitted"]:
                    case["program"]["arrival"] = g["request"]
            cp = root/"cases"/(case["id"]+".json")
            write_new(cp, case)
            items.append({"path": str(cp.resolve()), "sha256": sha(cp), "index": condition_index(case), "constructed": case["constructed"]})
    write_new(root/"inputs.json", {"items": items, "originals": 24, "directional_cases": 48, "grid_version": "paired_v2", "scheduled_choices": len(items),
        "constructed": sum(c["constructed"] for c in items), "construction_steps": budget.total(),
        "source_allocation_sha256": sha(root/"allocation.json")})
    print(encoded({"prepared": len(items), "construction_steps": budget.total()}))


def program_for(case, budget, regenerate):
    if regenerate and "recipe" in case:
        budget.check(case["recipe"]["physics_ticks"])
        g = json.loads(native.generate_witness(encoded(read(case["scenario_path"])), encoded(case["recipe"])))
        budget.event("goal_reconstruction", case["id"], {"native_steps": g["native_steps"]})
        assert g["admitted"] and g["request"] == case["program"]["arrival"]
    return case["program"]


def invoke(case, budget, captured=False, regenerate=True, category="summary"):
    budget.check(2_000_002)
    assert sha(case["scenario_path"]) == case["scenario_sha256"]
    program = program_for(case, budget, regenerate)
    descriptor = {"schema_version": 1, "implementation": "braking-goals-v1", "checkpoint_sha256": None,
        "configuration": {"choice": case["choice"], "program": program, "timing_selection": TIMING,
                          "actuation_profile": "native_pair_v2", "native_library_sha256": sha(native.__file__)}}
    inputs = [str(budget.root/"allocation.json"), case["scenario_path"], str(budget.root/"cases"/(case["id"]+".json")), str(NATIVE)]
    if (budget.root/"continuation-allocation.json").exists():
        inputs.append(str(budget.root/"continuation-allocation.json"))
    inputs += list(budget.a["harness_files"])
    episode = native.ArrivalEpisode(encoded(read(case["scenario_path"])), encoded(program), captured,
        encoded(descriptor), inputs if captured else [], actuation_profile="native_pair_v2", timing_selection=TIMING)
    started, cpu = time.perf_counter(), time.process_time()
    fault = True
    try:
        episode.execute(budget.remaining())
        fault = False
    finally:
        info = json.loads(episode.status_json())
        budget.event("episode", case["id"], {k: info[f] for k, f in FIELDS.items()},
                     captured=captured, category=category, fault=fault, fingerprint=info["fingerprint"])
    # finish_json consumes the native episode; captured runs must remain live
    # until save_capture performs the independent physical replay.
    result = {"info": info} if captured else json.loads(episode.finish_json())
    if not captured:
        assert_selection(result["info"])
    return episode, result, {"wall_seconds": time.perf_counter()-started, "cpu_seconds": time.process_time()-cpu}


def capture(case, budget, expected):
    folder = budget.root/"captures"/case["id"]
    if folder.exists():
        proof = read(folder/"proof.json")
        assert proof["fingerprint"] == expected["fingerprint"]
        return proof
    assert len(list((budget.root/"captures").glob("*/proof.json"))) < budget.a["max_captures"]
    work = sum(expected[f] for f in FIELDS.values())
    budget.check(3*work+3*expected["physics_steps"]+3*case.get("recipe", {}).get("physics_ticks", 0)+2_000_002)
    episode, result, _ = invoke(case, budget, True, category="captured")
    folder.parent.mkdir(exist_ok=True)
    budget.event("neutral_proof", case["id"], {"neutral_replay_steps": 3*expected["physics_steps"]})
    saved = json.loads(episode.save_capture(str(folder)))
    assert_selection(saved["info"])
    assert saved["info"] == expected
    for regen in (False, True):
        _, rebuilt, _ = invoke(case, budget, regenerate=regen, category="reconstruction")
        assert rebuilt["info"] == expected, "controller/goal reconstruction mismatch"
    proof = {"case": case["id"], "capture": str(folder.resolve()), "fingerprint": expected["fingerprint"],
        "physical_replay": True, "controller_reconstruction": True, "planner_reconstruction": True,
        "summary_equality": True, "verified_target_landing": saved["verified_target_landing"],
        "capture_sha256": sha(folder/"evaluation.json"), "decisions_sha256": sha(folder/"decisions.json")}
    write_new(folder/"proof.json", proof)
    return proof


def run(root, phase):
    validate(root)
    budget = Budget(root, 30_000_000 if phase == "pilot" else 140_000_000)
    if phase == "development":
        assert read(root/"pilot-audit.json")["passed"]
        write_new(root/"development-release.json", {"unix": time.time(), "pilot_audit_sha256": sha(root/"pilot-audit.json"),
            "reserved_steps": 140_000_000, "remaining_global_steps": budget.remaining(), "inputs_sha256": sha(root/"inputs.json")})
    items = [i for i in read(root/"inputs.json")["items"] if (i["index"] in PILOT) == (phase == "pilot")]
    phase_dir = root/phase
    if phase_dir.exists():
        assert phase == "pilot" and (root/"continuation-allocation.json").exists()
        assert not (phase_dir/"result.json").exists()
    else:
        phase_dir.mkdir()
    rows = []
    for item in items:
        assert sha(item["path"]) == item["sha256"]
        case = read(item["path"])
        if not case["constructed"]:
            result = {"success": False, "arrival_status": "construction_failed", "fuel_used_kg": None}
            row = {"case": case["id"], "state_id": case["state_id"], "choice": case["choice"], "result": result, "case_path": item["path"]}
        else:
            summary_path = phase_dir/"summaries"/(case["id"]+".json")
            if summary_path.exists():
                assert case["id"] in budget.a.get("reused_summary_cases", [])
                result, cost = read(summary_path), {"reused_after_software_fault": True}
            else:
                _, result, cost = invoke(case, budget)
                write_new(summary_path, result)
            row = {"case": case["id"], "state_id": case["state_id"], "choice": case["choice"],
                   "result": compact(result["info"]), "case_path": item["path"], "measured_cost": cost}
            if phase == "pilot" and case["choice"] in ("direct", "t4-b100"):
                row["capture"] = capture(case, budget, result["info"])["capture"]
        rows.append(row)
        print(encoded({"phase": phase, "case": case["id"], "status": row["result"]["arrival_status"],
                       "native_landing": row["result"]["success"], "charged_steps": budget.total()}), flush=True)
    write_new(phase_dir/"result.json", {"rows": rows, "charged_steps": budget.total(),
        "events_sha256": sha(budget.events), "events_prefix_bytes": budget.events.stat().st_size})


def all_rows(root):
    return [r for p in ("pilot", "development") for r in read(root/p/"result.json")["rows"]]


def load_cases(root):
    return {p.stem: read(p) for p in (root/"inputs").glob("*.json")}


def discover(root):
    validate(root)
    budget = Budget(root)
    a = analyze(all_rows(root), load_cases(root))
    write_new(root/"discovery.json", a)
    ids = sorted(set(case for arm in a["selected"].values() for case in arm.values()))
    expected_steps = 0
    rowmap = {r["case"]: r for r in all_rows(root)}
    for cid in ids:
        if (root/"captures"/cid/"proof.json").exists():
            continue
        r = rowmap[cid]
        info = read(root/case_phase(read(r["case_path"]))/"summaries"/(cid+".json"))["info"]
        expected_steps += 3*sum(info[f] for f in FIELDS.values())+3*info["physics_steps"]+3*read(r["case_path"]).get("recipe", {}).get("physics_ticks", 0)
    budget.check(expected_steps+2_000_002)
    write_new(root/"proof-release.json", {"unix": time.time(), "cases": ids, "reserved_steps": expected_steps+2_000_002,
        "discovery_sha256": sha(root/"discovery.json"), "roles": list(a["selected"])})
    for cid in ids:
        r = rowmap[cid]
        phase = case_phase(read(r["case_path"]))
        info = read(root/phase/"summaries"/(cid+".json"))["info"]
        proof = capture(read(r["case_path"]), budget, info)
        print(encoded({"proof": cid, "verified_landing": proof["verified_target_landing"], "steps": budget.total()}), flush=True)
    write_new(root/"comparison-proof.json", {"cases": ids, "roles": a["selected"], "charged_steps": budget.total()})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("prepare", "pilot", "development", "discover"))
    p.add_argument("root", type=Path)
    args = p.parse_args()
    root = args.root.resolve()
    try:
        if args.command == "prepare":
            prepare(root)
        elif args.command == "discover":
            discover(root)
        else:
            run(root, args.command)
    except BaseException as error:
        fault = root/(args.command+"-fault.json")
        if not fault.exists():
            write_new(fault, {"unix": time.time(), "error": repr(error), "traceback": traceback.format_exc(),
                              "event_sha256": sha(root/"events.jsonl") if (root/"events.jsonl").exists() else None})
        raise


if __name__ == "__main__":
    main()
