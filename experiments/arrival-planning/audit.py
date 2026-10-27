"""Independent read-only inventory, predicates, source and accounting checks."""
import argparse
import json
from functools import lru_cache
from pathlib import Path

from arrival import compact, encoded, read, sha, write_new
from audit_actuation import observed_arrival
from audit_reference_study import subset, selection
from composition_study import check_prefix

TIMING = "minimum_fuel_extended_grid_v1"
COUNTERS = ["native_steps", "model_steps", "forecast_steps", "neutral_replay_steps"]


@lru_cache(maxsize=None)
def digest(path):
    return sha(path)


def audit_phase(root, phase):
    a, result = read(root/(phase+"-allocation.json")), read(root/phase/"result.json")
    runtime = read(root/phase/"runtime.json")
    assert runtime["allocation_sha256"] == digest(root/(phase+"-allocation.json"))
    assert runtime["native_sha256"] == a["native_sha256"] == digest(runtime["native_path"])
    for source in runtime["compiled_sources"]["source_files"]:
        assert digest(source["path"]) == source["sha256"]
    for path, expected in a["harness_files"].items():
        assert digest(path) == expected
    inputs = {read(i["path"])["id"]: i for i in a["cases"]}
    assert len(inputs) == len(a["cases"]) == len(result["rows"])
    assert set(inputs) == {r["case"] for r in result["rows"]}
    proofs = {c["case"]: c for c in result["captures"]}
    assert len(proofs) == len(result["captures"])
    contacts, prefixes = [], 0
    for row in result["rows"]:
        item = inputs[row["case"]]
        assert digest(item["path"]) == item["sha256"]
        case = read(item["path"])
        assert digest(case["scenario_path"]) == case["scenario_sha256"]
        info = read(root/phase/"summaries"/(case["id"]+".json"))["info"]
        assert compact(info) == row["result"]
        if info["landing_search"]["selector"]:
            selection(info, TIMING)
        else:
            assert info["arrival"]["status"] == "native_end"
            assert info["landing_search"]["selection_observation"] is None
        assert bool(item["capture"]) == (case["id"] in proofs)
        if case["id"] not in proofs:
            continue
        folder = Path(proofs[case["id"]]["capture"])
        proof, seal = read(folder/"proof.json"), read(folder/"seal.json")
        assert digest(folder/"evaluation.json") == proof["capture_sha256"] == seal["evaluation_sha256"]
        assert digest(folder/"decisions.json") == proof["decisions_sha256"]
        assert read(folder/"decisions.json") == info
        assert all(proof[k] for k in ["physical_replay", "controller_reconstruction",
                                     "planner_reconstruction", "summary_equality"])
        e = read(folder/"evaluation.json")
        assert e["integrity_passed"] and e["agent_descriptor_unchanged"]
        assert e["replay"]["physical_prefix_verified"] and e["replay"]["complete_episode_verified"]
        assert e["verified_target_landing"] == proof["verified_target_landing"] == info["native_success"]
        subset(read(case["scenario_path"]), e["scenario"])
        assert e["execution"]["descriptor"]["configuration"]["timing_selection"] == TIMING
        for source in e["evidence_after"]["source_files"]+e["evidence_after"]["input_files"]:
            assert digest(source["path"]) == source["sha256"]
        request = info["arrival"]["request"] if info["arrival"] else None
        status, tick = observed_arrival(e, request, False)
        if status:
            assert status == info["arrival"]["status"], (phase, case["id"], status, info["arrival"]["status"])
            assert tick == info["arrival"]["resolution"]["physics_step"]
            if status != "native_end":
                assert info["landing_search"]["selection_observation"] == info["arrival"]["resolution"]
        if item.get("retained_capture"):
            assert check_prefix(folder, item["retained_capture"]) == read(folder/"prefix-proof.json")
            prefixes += 1
        contact = e["execution"]["episode"]["incoming_contact"]
        contacts.append({"case": case["id"], "contact": contact})
    events = [json.loads(line) for line in (root/phase/"events.jsonl").read_text().splitlines()]
    assert digest(root/phase/"events.jsonl") == result["resources"]["event_sha256"]
    totals = {k: sum(event["counts"].get(k, 0) for event in events) for k in COUNTERS}
    goal = sum(event["counts"].get("goal_generation_steps", 0) for event in events)
    assert goal == result["resources"]["counts"]["goal_generation_steps"]
    for row in result["rows"]:
        case_id = row["case"]
        info = read(root/phase/"summaries"/(case_id+".json"))["info"]
        episodes = [ev for ev in events if ev["case"] == case_id and ev["kind"] == "episode"]
        assert len(episodes) == (4 if case_id in proofs else 1)
        for event in episodes:
            assert not event["fault"] and event["fingerprint"] == info["fingerprint"]
            assert event["counts"] == {"native_steps": info["physics_steps"],
                "model_steps": info["model_steps"], "forecast_steps": info["forecast_steps"]}
        neutral = [ev for ev in events if ev["case"] == case_id and ev["kind"] == "neutral_proof_reservation"]
        assert sum(ev["counts"]["neutral_replay_steps"] for ev in neutral) == (3*info["physics_steps"] if case_id in proofs else 0)
        goals = [ev for ev in events if ev["case"] == case_id and ev["kind"] == "goal"]
        case = read(inputs[case_id]["path"])
        assert len(goals) == ((3 if case_id in proofs else 1) if "recipe" in case else 0)
        if "recipe" in case:
            # Every admitted construction completes its bounded recipe.
            assert all(ev["counts"]["native_steps"] == case["recipe"]["physics_ticks"] for ev in goals)
    assert all(totals[k] == result["resources"]["counts"][k] for k in COUNTERS)
    assert sum(totals.values()) == result["resources"]["total_steps"] <= a["max_steps"]
    assert result["resources"]["counts"]["originals"] == len(result["rows"])+len(proofs)
    assert result["resources"]["counts"]["reconstructions"] == 2*len(proofs)
    assert result["resources"]["optimizer_steps"] == 0
    return {"phase": phase, "rows": len(result["rows"]), "captures": len(proofs),
            "prefixes": prefixes, "steps": sum(totals.values()), "contacts": contacts}


def audit(root):
    phases = [audit_phase(root, name) for name in ["pilot", "comparison", "broad"]]
    inputs = read(root/"broad-inputs/result.json")
    assert len(inputs["inventory"]) == 108
    assert len({r["state_id"] for r in inputs["inventory"]}) == 36
    assert len(inputs["cases"]) == sum(r["constructed"] for r in inputs["inventory"])
    steps = 0
    for item in inputs["inventory"]:
        if item["choice"] == "direct":
            continue
        generated = read(item["construction_path"])
        assert digest(item["construction_path"]) == item["construction_sha256"]
        assert bool(generated["admitted"]) == item["constructed"]
        steps += generated["native_steps"]
    assert steps == inputs["native_steps"]
    reused = read(root/"comparison-inputs/result.json")["reused_directs"]
    assert len(reused) == 60
    for record in reused.values():
        folder = Path(record["capture"])
        for name in ["evaluation", "decisions", "proof"]:
            assert digest(folder/(name+".json")) == record[name+"_sha256"]
        e = read(folder/"evaluation.json")
        assert e["verified_target_landing"] and e["integrity_passed"] and e["replay"]["complete_episode_verified"]
    total = steps+sum(p["steps"] for p in phases)
    assert total <= 600_000_000
    return {"passed": True, "phases": phases, "construction_steps": steps,
            "total_steps": total, "reused_direct_captures": 60,
            "new_captures": sum(p["captures"] for p in phases),
            "rl_updates": 0, "scope": "read-only saved-source, predicate, schedule, native-proof and accounting audit"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = audit(args.root)
    write_new(args.output, result)
    print(json.dumps({k: v for k, v in result.items() if k != "phases"}))
