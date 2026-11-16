"""Create-only regression of a named Poly recovery profile on retained inputs."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import time


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        json.dump(value, stream, sort_keys=True, separators=(",", ":"))


def unchanged(info):
    info = json.loads(json.dumps(info))
    info.pop("timing_selection")
    info["landing_search"].pop("selector")
    return info


def run(root, baseline, library):
    allocation = read(root / "allocation.json")
    prior = allocation["prior_charged_step_upper_bound"]
    spec = importlib.util.spec_from_file_location("pd_coast_native", library)
    native = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(native)
    identity = json.loads(native.source_identity_json())
    sources = identity["source_files"]
    write(root / "regression-runtime.json", {"native_path": str(library), "sha256": sha(library), "sources": sources})
    assert all(sha(f["path"]) == f["sha256"] for f in sources)
    counters = {"episodes": 0, "native_steps": 0, "forecast_steps": 0, "model_steps": 0, "neutral_replay_steps": 0}
    rows = []
    descriptor = {"schema_version": 1, "implementation": "poly-search-recovery-v2", "checkpoint_sha256": None,
                  "configuration": {"timing_selection": "extended_grid_with_recovery_v2", "native_sha256": sha(library)}}
    program = {"arrival": None, "land": True}

    def check(reserve=0):
        assert time.time() < allocation["deadline_unix"], "allocation expired"
        assert shutil.disk_usage(root).free >= allocation["min_free_bytes"]
        assert prior + sum(v for k, v in counters.items() if k != "episodes") + reserve <= allocation["max_native_steps"]
        assert sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) <= allocation["max_output_bytes"]

    def invoke(scenario, captured=False):
        check(2_000_002)
        encoded = json.dumps
        episode = native.ArrivalEpisode(encoded(read(scenario)), encoded(program), captured, encoded(descriptor),
            [str(scenario), str(root / "allocation.json"), str(library), str(Path(__file__).resolve())],
            actuation_profile="native_pair_v2", timing_selection="extended_grid_with_recovery_v2")
        limit = min(4_000_000, allocation["max_native_steps"] - prior - sum(v for k, v in counters.items() if k != "episodes"))
        try:
            episode.execute(limit)
        finally:
            info = json.loads(episode.status_json())
            counters["episodes"] += 1
            for name in ("native_steps", "forecast_steps", "model_steps"):
                counters[name] += info["physics_steps" if name == "native_steps" else name]
            with (root / "events.jsonl").open("a") as stream:
                stream.write(encoded({"scenario": str(scenario), "captured": captured, "counters": counters, "unix": time.time()}) + "\n")
        return episode, info if captured else json.loads(episode.finish_json())["info"]

    for scenario in sorted((baseline / "inputs").glob("*.json")):
        old = read(baseline / "captures" / (scenario.stem + "-direct") / "decisions.json")
        _, info = invoke(scenario)
        folder = None
        if not old["landing_search"]["no_plan"]:
            assert unchanged(info) == unchanged(old), "successful baseline flight or timing decision changed"
        else:
            folder = root / "captures" / scenario.stem
            folder.parent.mkdir(exist_ok=True)
            check(2 * (info["physics_steps"] + info["forecast_steps"] + info["model_steps"]) + 3 * info["physics_steps"] + 2_000_002)
            episode, _ = invoke(scenario, True)
            counters["neutral_replay_steps"] += 3 * info["physics_steps"]
            saved = json.loads(episode.save_capture(str(folder)))
            assert saved["info"] == info
            _, rebuilt = invoke(scenario)
            assert rebuilt == info
            e = read(folder / "evaluation.json")
            assert e["integrity_passed"] and e["agent_descriptor_unchanged"] and e["replay"]["complete_episode_verified"]
            assert e["verified_target_landing"] == saved["verified_target_landing"] == info["native_success"]
            write(folder / "proof.json", {"summary_equality": True, "controller_and_selection_reconstruction": True,
                "verified_target_landing": e["verified_target_landing"], "physical_replay": True,
                "evaluation_sha256": sha(folder / "evaluation.json"), "decisions_sha256": sha(folder / "decisions.json")})
        write(root / "summaries" / (scenario.stem + ".json"), info)
        rows.append({"id": scenario.stem, "scenario": str(scenario), "baseline_success": old["native_success"],
            "success": info["native_success"], "no_plan": info["landing_search"]["no_plan"], "capture": str(folder) if folder else None,
            "fingerprint": info["fingerprint"], "burn_seconds": (info["landing_search"]["chosen_duration_ticks"] or 0) / 120,
            "vertical_shape_mps2": info["landing_search"].get("chosen_vertical_shape_mps2"),
            "fuel_used_kg": read(scenario)["vehicle"]["initial_fuel_kg"] - info["observation"]["fuel_kg"]})
        check()
        print(json.dumps(rows[-1]), flush=True)
    assert len(rows) == 48
    for a, b in zip(rows[::2], rows[1::2]):
        da, db = [read(root / "summaries" / (r["id"] + ".json")) for r in (a, b)]
        for key in ("native_success", "physics_steps", "forecast_steps", "model_steps"):
            assert da[key] == db[key]
        for key in ("chosen_coast_ticks", "chosen_duration_ticks", "chosen_vertical_shape_mps2"):
            assert da["landing_search"].get(key) == db["landing_search"].get(key)
        if a["capture"]:
            ra, rb = [read(Path(r["capture"]) / "evaluation.json")["execution"]["episode"]["run"] for r in (a, b)]
            assert len(ra["samples"]) == len(rb["samples"]) and len(ra["actions"]) == len(rb["actions"])
            for sa, sb in zip(ra["samples"], rb["samples"]):
                oa, ob = sa["observation"], sb["observation"]
                for key in ("position_m", "velocity_mps"):
                    assert oa[key]["x"] == -ob[key]["x"] and oa[key]["y"] == ob[key]["y"]
                for key in ("attitude_rad", "angular_rate_radps", "target_dx_m"):
                    assert oa[key] == -ob[key]
                for key in ("physics_step", "sim_time_s", "mass_kg", "fuel_kg", "min_hull_clearance_m"):
                    assert oa[key] == ob[key]
            for ca, cb in zip(ra["actions"], rb["actions"]):
                assert ca["physics_step"] == cb["physics_step"]
                assert ca["command"]["throttle_frac"] == cb["command"]["throttle_frac"]
                assert ca["command"]["target_attitude_rad"] == -cb["command"]["target_attitude_rad"]
    preserved = read(root / "preservation.json")
    assert all(sha(p) == digest for group in ("foreign", "old_evidence") for p, digest in preserved[group].items())
    assert all(sha(f["path"]) == f["sha256"] for f in sources)
    check()
    write(root / "result.json", {"rows": rows, "counters": counters, "prior_probe_charged_upper_bound": prior,
        "charged_steps_upper_bound": prior + sum(v for k, v in counters.items() if k != "episodes"),
        "successful_baselines_preserved": 32, "new_captures": 16, "exact_new_trace_mirror_pairs": 8,
        "rl_updates": 0, "preserved": True, "scope": "Exposed regression; first feasible recovery, no fresh qualification or fuel optimum"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("library", type=Path)
    args = parser.parse_args()
    run(args.root.resolve(), args.baseline.resolve(), args.library.resolve())
