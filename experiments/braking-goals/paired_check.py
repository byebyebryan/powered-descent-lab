"""Create-only direction-regression validation, not a new learning allocation."""
import argparse
import collections
import json
from pathlib import Path
import shutil
import subprocess
import time

import study
from study import Budget, COUNTERS, FIELDS, REPO, NATIVE, compact, encoded, native, read, sha, write_new
from audit_reference_study import subset, selection

OLD = REPO/"outputs/braking-goals/loop-20261115T175021Z"
OWNED = ("experiments/braking-goals/", "docs/braking_direction_fix.md", "docs/braking_goal_execution.md",
         "pd-report/src/mission_presentation.js", "examples/coast-ignite-policy/src/report.rs",
         "scripts/test-inline-mission-presentation.mjs", "experiments/report-study/pack_edition.py",
         "experiments/report-study/prepare_portable.py", "experiments/report-study/test_protocols.py")


def foreign_state():
    lines = subprocess.check_output(["git", "status", "--porcelain=v1", "-uall"], cwd=REPO).decode().splitlines()
    lines = [x for x in lines if not any(x[3:].startswith(p) for p in OWNED)]
    return {"status": lines, "files": {x[3:]: sha(REPO/x[3:]) for x in lines}}


def prepare(root):
    root.mkdir(parents=True)
    source = root/"harness-source"
    for area in ("braking-goals", "airborne-arrival", "arrival-planning"):
        for p in (REPO/"experiments"/area).glob("*.py"):
            target = source/area/p.name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as f:
                f.write(p.read_bytes())
    write_new(root/"preservation.json", {"foreign": foreign_state(),
        "old_evidence": {str(p): sha(p) for folder in (OLD/"captures", OLD/"inputs") for p in folder.rglob("*.json")},
        "old_closure_sha256": sha(OLD/"closure.json"), "old_stop_sha256": sha(OLD/"learning-stop.json")})
    a = {"schema_version": 1, "purpose": "paired-direction regression; no learning or gate release", "grid_version": "paired_v2",
         "source_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO).decode().strip(),
         "deadline": int(time.time())+3600, "max_steps": 60_000_000, "max_captures": 48,
         "max_bytes": 768*1024**2, "min_free_bytes": 40*1024**3, "native_path": str(NATIVE), "native_sha256": sha(NATIVE),
         "harness_files": {str(p): sha(p) for p in source.rglob("*.py")}, "optimizer_updates": 0}
    write_new(root/"allocation.json", a)
    write_new(root/"runtime.json", {"native_path": str(NATIVE), "native_sha256": sha(NATIVE),
        "compiled_sources": json.loads(native.source_identity_json())})
    inputs = []
    anchor = read(REPO/"fixtures/scenarios/flat_terminal_descent.json")
    for s in study.scenarios(anchor):
        sp = root/"inputs"/(s["id"]+".json")
        write_new(sp, s)
        c = {"id": s["id"]+"-direct", "state_id": s["id"], "choice": "direct", "condition_index": int(s["metadata"]["condition_index"]),
             "scenario_path": str(sp), "scenario_sha256": sha(sp), "constructed": True, "program": {"arrival": None, "land": True}}
        cp = root/"cases"/(c["id"]+".json")
        write_new(cp, c)
        inputs.append({"path": str(cp), "sha256": sha(cp)})
    assert len(inputs) == 48
    write_new(root/"inputs.json", {"items": inputs, "independent_conditions": 24, "directional_executions": 48})
    print(encoded({"prepared": len(inputs), "independent_conditions": 24, "deadline": a["deadline"]}))


def run(root):
    study.validate(root)
    b = Budget(root)
    rows = []
    for item in read(root/"inputs.json")["items"]:
        c = read(item["path"])
        _, result, _ = study.invoke(c, b)
        write_new(root/"summaries"/(c["id"]+".json"), result)
        proof = study.capture(c, b, result["info"])
        rows.append({"case": c["id"], "case_path": item["path"], "capture": proof["capture"], "result": compact(result["info"])})
        print(encoded({"case": c["id"], "native_landing": result["info"]["native_success"],
                       "no_plan": result["info"]["landing_search"]["no_plan"], "charged_steps": b.total()}), flush=True)
    write_new(root/"result.json", {"rows": rows, "charged_steps": b.total(), "events_sha256": sha(b.events)})


def check_mirror(a, b):
    """Compare every actual native sample and held command, not only outcomes."""
    ra, rb = [e["execution"]["episode"]["run"] for e in (a, b)]
    assert len(ra["samples"]) == len(rb["samples"])
    assert len(ra["actions"]) == len(rb["actions"])
    assert a["verified_target_landing"] == b["verified_target_landing"]
    for sa, sb in zip(ra["samples"], rb["samples"]):
        oa, ob = sa["observation"], sb["observation"]
        for field in ("position_m", "velocity_mps"):
            assert oa[field]["x"] == -ob[field]["x"] and oa[field]["y"] == ob[field]["y"]
        for field in ("attitude_rad", "angular_rate_radps", "target_dx_m"):
            assert oa[field] == -ob[field]
        for field in ("physics_step", "sim_time_s", "mass_kg", "fuel_kg", "min_hull_clearance_m"):
            assert oa[field] == ob[field]
    for ca, cb in zip(ra["actions"], rb["actions"]):
        assert ca["physics_step"] == cb["physics_step"]
        assert ca["command"]["throttle_frac"] == cb["command"]["throttle_frac"]
        assert ca["command"]["target_attitude_rad"] == -cb["command"]["target_attitude_rad"]


def audit(root, output):
    a = study.validate(root)
    r = read(root/"result.json")
    items = read(root/"inputs.json")["items"]
    assert len(items) == len(r["rows"]) == 48
    assert {read(i["path"])["id"] for i in items} == {row["case"] for row in r["rows"]}
    pairs = collections.defaultdict(list)
    counts = collections.defaultdict(lambda: {"runs": 0, "verified_landings": 0, "no_plan": 0})
    for row in r["rows"]:
        folder = Path(row["capture"])
        c, e, d = read(row["case_path"]), read(folder/"evaluation.json"), read(folder/"decisions.json")
        proof, seal = read(folder/"proof.json"), read(folder/"seal.json")
        assert sha(folder/"evaluation.json") == proof["capture_sha256"] == seal["evaluation_sha256"]
        assert sha(folder/"decisions.json") == proof["decisions_sha256"]
        assert all(proof[k] for k in ("physical_replay", "controller_reconstruction", "planner_reconstruction", "summary_equality"))
        assert e["integrity_passed"] and e["agent_descriptor_unchanged"] and e["replay"]["complete_episode_verified"]
        assert proof["verified_target_landing"] == e["verified_target_landing"] == d["native_success"]
        assert compact(d) == row["result"] and read(root/"summaries"/(c["id"]+".json"))["info"] == d
        subset(read(c["scenario_path"]), e["scenario"])
        selection(d, study.TIMING)
        for f in e["evidence_after"]["source_files"]+e["evidence_after"]["input_files"]:
            assert sha(f["path"]) == f["sha256"]
        if d["landing_search"]["no_plan"]:
            assert d["landing_search"]["activation"] is None
            assert all(action["command"]["throttle_frac"] == 0 for action in e["execution"]["episode"]["run"]["actions"])
        meta = e["scenario"]["metadata"]
        pairs[meta["original_id"]].append((e, d))
        cell = counts[meta["distance_m"]+"m / "+("right" if meta["reflection"] == "1" else "left")]
        cell["runs"] += 1
        cell["verified_landings"] += e["verified_target_landing"]
        cell["no_plan"] += d["landing_search"]["no_plan"]
    assert len(pairs) == 24 and all(len(p) == 2 for p in pairs.values())
    for p in pairs.values():
        check_mirror(p[0][0], p[1][0])
        sa, sb = [d["landing_search"] for _, d in p]
        for field in ("no_plan", "chosen_coast_ticks", "chosen_duration_ticks", "forecast_steps"):
            assert sa[field] == sb[field]
    events = [json.loads(line) for line in (root/"events.jsonl").read_text().splitlines()]
    assert sha(root/"events.jsonl") == r["events_sha256"]
    assert all(not e.get("fault") and e["unix"] < a["deadline"] for e in events)
    for row in r["rows"]:
        es = [e for e in events if e["case"] == row["case"]]
        episodes = [e for e in es if e["kind"] == "episode"]
        assert len(episodes) == 4
        for event in episodes:
            assert event["fingerprint"] == row["result"]["fingerprint"]
            assert event["counts"] == {k: row["result"]["steps" if f == "physics_steps" else f] for k, f in FIELDS.items()}
        assert sum(e["counts"].get("neutral_replay_steps", 0) for e in es) == 3*row["result"]["steps"]
    total = sum(sum(e["counts"].values()) for e in events)
    assert total == r["charged_steps"] <= a["max_steps"]
    old = read(root/"preservation.json")
    assert foreign_state() == old["foreign"]
    for path, digest in old["old_evidence"].items():
        assert sha(path) == digest
    assert sha(OLD/"closure.json") == old["old_closure_sha256"] and sha(OLD/"learning-stop.json") == old["old_stop_sha256"]
    write_new(output, {"passed": True, "independent_conditions": 24, "directional_executions": 48,
        "complete_captures": 48, "reconstructions": 96, "exact_trace_mirror_pairs": 24, "cells": dict(counts),
        "charged_steps": total, "bytes": Budget(root).check(), "rl_updates": 0, "audit_native_transitions": 0,
        "preserved_old_evidence_files": len(old["old_evidence"]), "auditor_sha256": sha(__file__)})
    print(encoded(read(output)))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("prepare", "run", "audit"))
    p.add_argument("root", type=Path)
    p.add_argument("--receipt", type=Path)
    args = p.parse_args()
    root = args.root.resolve()
    if args.command == "prepare":
        prepare(root)
    elif args.command == "run":
        run(root)
    else:
        audit(root, args.receipt or root/"evidence-audit.json")
