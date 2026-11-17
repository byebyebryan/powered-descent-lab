"""Bounded, create-only Poly timing/horizontal-bias opportunity study."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import statistics
import time

REPO = Path(os.environ.get("PD_BRAKING_REPO", Path(__file__).resolve().parents[2]))
OLD = REPO / "outputs/poly-search-fix/20261116T204837Z"
INPUTS = REPO / "outputs/braking-direction-fix/20261116T190324Z"
BETAS = (0.0, 0.5, 1.0, 2.0)


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)


def candidate(coast, duration, vertical=None, beta=0.0):
    return dict(coast_ticks=coast, duration_ticks=duration,
                vertical_shape_mps2=vertical, horizontal_braking_bias=beta)


def bank(old, beta):
    """The declared finite bank; zero-bias incumbent is shared by every profile."""
    search = old["landing_search"]
    shape = search.get("chosen_vertical_shape_mps2")
    rows = []
    if not search["no_plan"]:
        rows.append(candidate(search["chosen_coast_ticks"], search["chosen_duration_ticks"], shape))
    pairs = {(int(c * 120), d * 120)
             for c in (0, .5, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10)
             for d in (6, 8, 10, 12, 14, 16, 18, 20, 24, 30, 36)}
    pairs |= {(int(c * 120), d * 120)
              for c in (.5, .75, 1, 1.5, 2, 3)
              for d in (6, 8, 10, 12, 14, 16, 18, 20, 24, 30, 36, 42, 48, 54, 60, 66, 72, 80, 89)}
    rows += [candidate(c, d, shape, beta) for c, d in sorted(pairs) if c + d + 4 <= 10800]
    result, seen = [], set()
    for row in rows:
        key = json.dumps(row, sort_keys=True)
        if key not in seen:
            result.append(row)
            seen.add(key)
    return result


def prior_capture(row):
    return Path(row["capture"]) if row["capture"] else INPUTS / "captures" / (row["id"] + "-direct")


def prepare(root):
    assert not (root / "declaration.json").exists()
    old = read(OLD / "validation/result.json")
    declarations = []
    for row in old["rows"]:
        previous = read(OLD / "validation/summaries" / (row["id"] + ".json"))
        profiles = {}
        for i, beta in enumerate(BETAS):
            program = bank(previous, beta)
            filename = root / "programs" / f"{row['id']}-b{i}.json"
            write(filename, program)
            profiles[str(i)] = {"path": str(filename), "sha256": sha(filename), "beta": beta,
                                "candidates": len(program)}
        declarations.append({**row, "prior_capture": str(prior_capture(row)),
                             "prior_summary_sha256": sha(OLD / "validation/summaries" / (row["id"] + ".json")),
                             "input_sha256": sha(row["scenario"]), "profiles": profiles})
    write(root / "declaration.json", {"schema_version": 1, "rows": declarations,
          "plan_sha256": sha(REPO / "docs/poly_braking_shape_plan.md"),
          "betas": BETAS, "old_root": str(OLD), "original_conditions": 24,
          "hard_original_conditions": 8, "fresh": False, "training": False})


class Study:
    def __init__(self, root, library):
        self.root, self.library = root, library
        freeze = read(root / "freeze.json")
        assert sha(library) == freeze["native_sha256"]
        assert str(Path(__file__).resolve()) == freeze["harness_path"]
        assert sha(__file__) == freeze["harness_sha256"]
        assert sha(root / "allocation.json") == freeze["allocation_sha256"]
        assert sha(root / "declaration.json") == freeze["declaration_sha256"]
        self.allocation = read(root / "allocation.json")
        self.declaration = read(root / "declaration.json")
        self.counters = dict(episodes=0, native_steps=0, forecast_steps=0,
                             model_steps=0, neutral_replay_steps=0, captures=0)
        events = root / "events.jsonl"
        pending = False
        if events.exists():
            for line in events.read_text().splitlines():
                event = json.loads(line)
                self.counters = event["counters"]
                if event.get("operation") == "episode_started":
                    pending = True
                elif event.get("operation") == "episode_finished":
                    pending = False
        assert not pending, "interrupted attempt retained; charge its reserved work before a corrective continuation"
        spec = importlib.util.spec_from_file_location("pd_coast_native", library)
        self.native = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.native)
        self.identity = json.loads(self.native.source_identity_json())
        self.assert_sources()
        self.check()

    def assert_sources(self):
        assert all(sha(f["path"]) == f["sha256"] for f in self.identity["source_files"]), "source epoch changed"

    def charged(self):
        return sum(v for k, v in self.counters.items() if k.endswith("steps"))

    def check(self, reserve=0):
        a = self.allocation
        assert time.time() < a["deadline_unix"], "allocation expired"
        assert self.charged() + reserve <= a["max_native_steps"], "step allocation exhausted"
        assert self.counters["episodes"] <= a["max_episodes"]
        assert self.counters["captures"] <= a["max_captures"]
        assert shutil.disk_usage(self.root).free >= a["min_free_bytes"]
        assert sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file() and not p.is_symlink()) <= a["max_output_bytes"]

    def event(self, **fields):
        with (self.root / "events.jsonl").open("a") as f:
            f.write(json.dumps({**fields, "counters": self.counters, "unix": time.time()}, sort_keys=True) + "\n")

    def invoke(self, row, program, mode, captured=False, capture=None):
        limit = self.allocation["per_episode_work_limit"]
        self.check(limit)
        assert self.counters["episodes"] < self.allocation["max_episodes"]
        if captured:
            assert self.counters["captures"] < self.allocation["max_captures"]
        self.assert_sources()
        assert sha(row["scenario"]) == row["input_sha256"]
        descriptor = {"schema_version": 1, "implementation": "poly-braking-opportunity-v3",
                      "checkpoint_sha256": None, "configuration": {"study": self.allocation["id"],
                      "native_sha256": sha(self.library)}}
        self.event(operation="episode_started", id=row["id"], mode=mode,
                   captured=captured, reserved_step_upper_bound=limit)
        episode = self.native.ArrivalEpisode(json.dumps(read(row["scenario"])),
            json.dumps({"arrival": None, "land": True}), captured, json.dumps(descriptor),
            [row["scenario"], str(self.root / "allocation.json"), str(self.root / "declaration.json"),
             str(self.library), str(Path(__file__).resolve())],
            actuation_profile="native_pair_v2", timing_selection=mode,
            candidate_grid_json=json.dumps(program), measure_timing=True)
        started = time.monotonic()
        try:
            episode.execute(limit)
        finally:
            status = json.loads(episode.status_json())
            self.counters["episodes"] += 1
            for name in ("native_steps", "forecast_steps", "model_steps"):
                self.counters[name] += status["physics_steps" if name == "native_steps" else name]
            self.event(operation="episode_finished", id=row["id"], mode=mode, captured=captured, elapsed_s=time.monotonic()-started,
                       forecast_steps=status["forecast_steps"], physics_steps=status["physics_steps"])
        measurements = json.loads(episode.measurements_json())
        if captured:
            self.check(3 * status["physics_steps"])
            self.counters["neutral_replay_steps"] += 3 * status["physics_steps"]
            self.counters["captures"] += 1
            self.event(id=row["id"], operation="capture_replay_reserved", path=str(capture))
            info = json.loads(episode.save_capture(str(capture)))["info"]
        else:
            info = json.loads(episode.finish_json())["info"]
        self.check()
        return info, measurements

    def summary(self, row, program, mode, stem):
        dest = self.root / "summaries" / (stem + ".json")
        if dest.exists():
            value = read(dest)
            assert value["program"] == program and value["mode"] == mode
            assert value["native_sha256"] == sha(self.library)
            return value["info"]
        info, timing = self.invoke(row, program, mode)
        write(dest, {"info": info, "measurements": timing, "program": program, "mode": mode,
                     "native_sha256": sha(self.library)})
        return info

    def qualify(self, row, program, mode, stem, summary):
        dest = self.root / "captures" / stem
        proof = dest / "proof.json"
        if proof.exists():
            self.verify_capture(dest, summary)
            return str(dest)
        assert not dest.exists(), "incomplete capture retained; use a distinct corrective epoch"
        dest.parent.mkdir(exist_ok=True)
        info, timing = self.invoke(row, program, mode, True, dest)
        assert info == summary, "finalized Captured/Summary mismatch"
        rebuilt, _ = self.invoke(row, program, mode)
        assert rebuilt == summary, "joint selector/controller reconstruction mismatch"
        e = read(dest / "evaluation.json")
        assert e["verified_target_landing"] == summary["native_success"]
        assert e["integrity_passed"] and e["agent_descriptor_unchanged"] and e["replay"]["complete_episode_verified"]
        write(proof, {"summary_equality": True, "controller_and_selection_reconstruction": True,
              "physical_replay": True, "verified_target_landing": e["verified_target_landing"],
              "evaluation_sha256": sha(dest / "evaluation.json"),
              "decisions_sha256": sha(dest / "decisions.json"), "measurements": timing})
        return str(dest)

    @staticmethod
    def verify_capture(dest, info):
        e, p, seal = [read(dest / n) for n in ("evaluation.json", "proof.json", "seal.json")]
        assert sha(dest / "evaluation.json") == p["evaluation_sha256"] == seal["evaluation_sha256"]
        assert sha(dest / "decisions.json") == p["decisions_sha256"]
        assert read(dest / "decisions.json") == info
        assert e["integrity_passed"] and e["agent_descriptor_unchanged"] and e["replay"]["complete_episode_verified"]


def fuel(row, info):
    return read(row["scenario"])["vehicle"]["initial_fuel_kg"] - info["observation"]["fuel_kg"]


def flight_parity(old, new):
    for key in ("fingerprint", "physics_steps", "observation", "native_success"):
        assert old[key] == new[key], ("original flight changed", key)
    for key in ("chosen_coast_ticks", "chosen_duration_ticks", "chosen_vertical_shape_mps2"):
        assert old["landing_search"].get(key) == new["landing_search"].get(key)


def mirror_trace(left, right):
    runs = [read(Path(p) / "evaluation.json")["execution"]["episode"]["run"] for p in (left, right)]
    assert len(runs[0]["samples"]) == len(runs[1]["samples"])
    assert len(runs[0]["actions"]) == len(runs[1]["actions"])
    for sa, sb in zip(runs[0]["samples"], runs[1]["samples"]):
        a, b = sa["observation"], sb["observation"]
        for key in ("position_m", "velocity_mps"):
            assert a[key]["x"] == -b[key]["x"] and a[key]["y"] == b[key]["y"]
        for key in ("attitude_rad", "angular_rate_radps", "target_dx_m"):
            assert a[key] == -b[key]
        for key in ("physics_step", "sim_time_s", "mass_kg", "fuel_kg", "min_hull_clearance_m"):
            assert a[key] == b[key]
    for a, b in zip(runs[0]["actions"], runs[1]["actions"]):
        assert a["physics_step"] == b["physics_step"]
        assert a["command"]["throttle_frac"] == b["command"]["throttle_frac"]
        assert a["command"]["target_attitude_rad"] == -b["command"]["target_attitude_rad"]


def witness(study):
    rows = [r for r in study.declaration["rows"] if r["id"] in ("braking-paired-008", "braking-paired-009")]
    evidence = []
    for row in rows:
        program = [candidate(90, 5760)]
        stem = row["id"] + "-witness"
        info = study.summary(row, program, "explicit_candidate_grid_v3", stem)
        capture = study.qualify(row, program, "explicit_candidate_grid_v3", stem, info)
        assert info["native_success"]
        evidence.append({"id": row["id"], "capture": capture, "fuel_used_kg": fuel(row, info),
                         "prior_fuel_used_kg": row["fuel_used_kg"]})
    mirror_trace(evidence[0]["capture"], evidence[1]["capture"])
    write(study.root / "witness.json", {"rows": evidence, "qualified": True, "mirror_trace_equal": True})


def matrix(study, pilot=False):
    assert read(study.root / "witness.json")["qualified"]
    if not pilot:
        assert read(study.root / "pilot.json")["complete"]
    for row in study.declaration["rows"]:
        if pilot and row["id"] != "braking-paired-008":
            continue
        for i in range(4):
            program = read(row["profiles"][str(i)]["path"])
            assert sha(row["profiles"][str(i)]["path"]) == row["profiles"][str(i)]["sha256"]
            stem = row["id"] + f"-b{i}"
            info = study.summary(row, program, "explicit_recovery_grid_v3", stem)
            if row["baseline_success"]:
                old = read(OLD / "validation/summaries" / (row["id"] + ".json"))
                flight_parity(old, info)
            elif not pilot:
                study.qualify(row, program, "explicit_recovery_grid_v3", stem, info)
            assert not row["success"] or info["native_success"], "retained recovery lost"
            if row["success"]:
                assert fuel(row, info) <= row["fuel_used_kg"] + 1e-8, "incumbent fuel worsened"
            print(json.dumps({"id": row["id"], "beta": BETAS[i], "success": info["native_success"],
                              "fuel_kg": fuel(row, info), "forecast_steps": info["forecast_steps"]}), flush=True)
    if pilot:
        write(study.root / "pilot.json", {"complete": True, "counters": study.counters,
              "charged_steps": study.charged(), "bank_unchanged": True})
    else:
        write(study.root / "matrix.json", {"complete": True, "profiles": 192, "counters": study.counters})


def ablation(study):
    assert read(study.root / "matrix.json")["complete"]
    for row in study.declaration["rows"]:
        if row["baseline_success"]:
            continue
        info = read(study.root / "summaries" / (row["id"] + "-b0.json"))["info"]
        search = info["landing_search"]
        if not info["native_success"]:
            continue
        for i, beta in enumerate(BETAS[1:], 1):
            program = [candidate(search["chosen_coast_ticks"], search["chosen_duration_ticks"],
                                 search.get("chosen_vertical_shape_mps2"), beta)]
            stem = row["id"] + f"-fixed-b{i}"
            fixed = study.summary(row, program, "explicit_candidate_grid_v3", stem)
            study.qualify(row, program, "explicit_candidate_grid_v3", stem, fixed)
    write(study.root / "ablation.json", {"complete": True, "counters": study.counters})


def audit(study):
    assert read(study.root / "matrix.json")["complete"]
    assert read(study.root / "ablation.json")["complete"]
    rows, fixed_time = [], []
    for row in study.declaration["rows"]:
        profiles = [read(study.root / "summaries" / (row["id"] + f"-b{i}.json"))["info"] for i in range(4)]
        choices = [i for i, info in enumerate(profiles) if info["native_success"]]
        best = min(choices, key=lambda i: (fuel(row, profiles[i]), i)) if choices else 0
        captures = []
        for i, info in enumerate(profiles):
            if row["baseline_success"]:
                flight_parity(read(OLD / "validation/summaries" / (row["id"] + ".json")), info)
                captures.append(row["prior_capture"])
            else:
                dest = study.root / "captures" / (row["id"] + f"-b{i}")
                study.verify_capture(dest, info)
                captures.append(str(dest))
        rows.append({"id": row["id"], "scenario": row["scenario"], "original_success": row["baseline_success"],
                     "current_success": row["success"], "current_fuel_kg": row["fuel_used_kg"],
                     "current_capture": row["prior_capture"], "best_profile": best,
                     "profiles": [{"beta": BETAS[i], "success": x["native_success"], "fuel_kg": fuel(row, x),
                         "capture": captures[i], "capture_reused": row["baseline_success"],
                         "chosen_bias": x["landing_search"].get("chosen_horizontal_braking_bias", 0),
                         "forecast_steps": x["forecast_steps"], "actuation_checks": x["landing_search"].get("actuation_checks")}
                         for i, x in enumerate(profiles)]})
        if not row["baseline_success"] and profiles[0]["native_success"]:
            search = profiles[0]["landing_search"]
            entry = {"id": row["id"], "coast_ticks": search["chosen_coast_ticks"],
                     "duration_ticks": search["chosen_duration_ticks"], "baseline_fuel_kg": fuel(row, profiles[0]), "profiles": []}
            for i in range(1, 4):
                stem = row["id"] + f"-fixed-b{i}"
                info = read(study.root / "summaries" / (stem + ".json"))["info"]
                dest = study.root / "captures" / stem
                study.verify_capture(dest, info)
                entry["profiles"].append({"beta": BETAS[i], "success": info["native_success"],
                    "fuel_kg": fuel(row, info) if info["native_success"] else None,
                    "capture": str(dest), "qualified": True})
            fixed_time.append(entry)
    for a, b in zip(rows[::2], rows[1::2]):
        assert a["best_profile"] == b["best_profile"]
        for pa, pb in zip(a["profiles"], b["profiles"]):
            for key in ("success", "fuel_kg", "chosen_bias", "forecast_steps"):
                assert pa[key] == pb[key], (a["id"], key)
            mirror_trace(pa["capture"], pb["capture"])
        if not a["original_success"] and a["profiles"][0]["success"]:
            for i in range(1, 4):
                ca, cb = [study.root / "captures" / (r["id"] + f"-fixed-b{i}") for r in (a, b)]
                mirror_trace(ca, cb)
    hard = [r for r in rows[::2] if not r["original_success"] and r["profiles"][0]["success"]]
    eligible_fixed = [i for i in range(4) if all(r["profiles"][i]["success"] for r in hard)]
    fixed = min(eligible_fixed, key=lambda i: (sum(r["profiles"][i]["fuel_kg"] for r in hard), i))
    timing_gain = [100 * (1-r["profiles"][r["best_profile"]]["fuel_kg"]/r["profiles"][0]["fuel_kg"]) for r in hard]
    selection_gain = [100 * (1-r["profiles"][r["best_profile"]]["fuel_kg"]/r["profiles"][fixed]["fuel_kg"]) for r in hard]
    winners = set()
    for r in hard:
        ordered = sorted((p["fuel_kg"], i) for i, p in enumerate(r["profiles"]) if p["success"])
        if len(ordered) >= 2 and 100 * (1 - ordered[0][0] / ordered[1][0]) > 1:
            winners.add(r["best_profile"])
    median_timing, median_selection = [statistics.median(x) if x else 0 for x in (timing_gain, selection_gain)]
    preserved = all(not r["current_success"] or all(p["success"] for p in r["profiles"]) for r in rows)
    gate = preserved and median_timing >= 5 and median_selection >= 5 and len(winners) >= 2
    protection = read(study.root / "preservation.json")
    assert all(sha(p) == digest for group in ("foreign", "old_evidence") for p, digest in protection[group].items())
    study.assert_sources()
    study.check()
    write(study.root / "result.json", {"rows": rows, "fixed_time_ablation": fixed_time, "counters": study.counters,
        "charged_steps": study.charged(), "hard_common_originals": len(hard), "best_fixed_profile": fixed,
        "median_shaping_gain_over_timing_percent": median_timing,
        "median_selection_gain_over_fixed_percent": median_selection,
        "non_tied_winning_profiles": sorted(winners), "retained_landings_preserved": preserved,
        "opportunity_gate_passed": gate, "rl_updates": 0, "fresh_confirmation": False,
        "exact_profile_trace_mirror_pairs": 96,
        "scope": "Exposed finite-bank opportunity screen; per-state best is hindsight, not learning"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "witness", "pilot", "matrix", "ablation", "audit"))
    parser.add_argument("root", type=Path)
    parser.add_argument("library", type=Path, nargs="?")
    args = parser.parse_args()
    root = args.root.resolve()
    if args.command == "prepare":
        prepare(root)
    else:
        s = Study(root, args.library.resolve())
        {"witness": witness, "pilot": lambda x: matrix(x, True), "matrix": matrix,
         "ablation": ablation, "audit": audit}[args.command](s)
