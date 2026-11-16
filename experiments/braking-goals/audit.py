"""Read-only independent saved-proof, arrival-predicate and accounting audit."""
import argparse
import collections
import hashlib
import json
from pathlib import Path
from study import COUNTERS, FIELDS, PILOT, TIMING, Budget, case_phase, compact, condition_index, read, sha, validate, write_new
from audit_actuation import observed_arrival
from audit_reference_study import selection, subset


def audit(root, pilot=False):
    a = validate(root)
    phases = ["pilot"] if pilot else ["pilot", "development"]
    rows = []
    events_raw = (root/"events.jsonl").read_bytes()
    for phase in phases:
        r = read(root/phase/"result.json")
        assert hashlib.sha256(events_raw[:r["events_prefix_bytes"]]).hexdigest() == r["events_sha256"]
        rows += r["rows"]
    expected = [i for i in read(root/"inputs.json")["items"] if not pilot or i["index"] in PILOT]
    assert {read(i["path"])["id"] for i in expected} == {r["case"] for r in rows}
    assert len(rows) == len(expected)
    rowmap = {r["case"]: r for r in rows}
    assert len(rowmap) == len(rows)
    contacts = []
    for row in rows:
        case = read(row["case_path"])
        if not case["constructed"]:
            assert row["result"]["arrival_status"] == "construction_failed" and not row["result"]["success"]
            continue
        phase = case_phase(case)
        info = read(root/phase/"summaries"/(case["id"]+".json"))["info"]
        assert compact(info) == row["result"]
        if info["landing_search"]["selector"]:
            selection(info, TIMING)
    proofs = list((root/"captures").glob("*/proof.json"))
    if pilot:
        assert len(proofs) == sum(r["choice"] in ("direct", "t4-b100") for r in rows)
    else:
        pilot_proofs = {r["case"] for r in rows if condition_index(read(r["case_path"])) in PILOT
                        and r["choice"] in ("direct", "t4-b100")}
        assert set(p.parent.name for p in proofs) == set(read(root/"comparison-proof.json")["cases"]) | pilot_proofs
    for pp in proofs:
        p = pp.parent
        proof, seal = read(pp), read(p/"seal.json")
        assert proof["case"] == p.name and p.name in rowmap
        row = rowmap[p.name]
        case = read(row["case_path"])
        info = read(p/"decisions.json")
        assert compact(info) == row["result"]
        assert sha(p/"evaluation.json") == proof["capture_sha256"] == seal["evaluation_sha256"]
        assert sha(p/"decisions.json") == proof["decisions_sha256"]
        e = read(p/"evaluation.json")
        assert all(proof[k] for k in ("physical_replay", "controller_reconstruction", "planner_reconstruction", "summary_equality"))
        assert e["integrity_passed"] and e["agent_descriptor_unchanged"]
        assert e["replay"]["physical_prefix_verified"] and e["replay"]["complete_episode_verified"]
        assert proof["verified_target_landing"] == info["native_success"] == e["verified_target_landing"]
        subset(read(case["scenario_path"]), e["scenario"])
        assert e["execution"]["descriptor"]["configuration"]["program"] == case["program"]
        for src in e["evidence_after"]["source_files"]+e["evidence_after"]["input_files"]:
            assert sha(src["path"]) == src["sha256"], ("capture dependency drift", src["path"])
        request = case["program"]["arrival"]
        status, tick = observed_arrival(e, request, False)
        if request:
            assert status == info["arrival"]["status"] and tick == info["arrival"]["resolution"]["physics_step"]
            if status != "native_end":
                assert info["landing_search"]["selection_observation"] == info["arrival"]["resolution"]
        contacts.append({"case": p.name, "contact": e["execution"]["episode"]["incoming_contact"]})
    events = [json.loads(line) for line in events_raw.splitlines()]
    abandoned = a.get("abandoned_episodes", [])
    for event in abandoned:
        assert event in events and event["kind"] == "episode" and event["captured"]
    counts = {k: sum(e["counts"].get(k, 0) for e in events) for k in COUNTERS}
    assert sum(counts.values()) <= a["max_steps"]
    assert all(e["unix"] < a["deadline"] for e in events)
    assert not any(e.get("fault") for e in events)
    bycase = collections.defaultdict(list)
    for event in events:
        bycase[event["case"]].append(event)
    for row in rows:
        case = read(row["case_path"])
        episodes = [e for e in bycase[case["id"]] if e["kind"] == "episode" and e not in abandoned]
        captured = (root/"captures"/case["id"]/"proof.json").exists()
        if not case["constructed"]:
            assert not episodes
            continue
        assert len(episodes) == (4 if captured else 1)
        assert sum(e["category"] == "summary" for e in episodes) == 1
        for event in episodes:
            assert event["fingerprint"] == row["result"]["fingerprint"]
            assert event["counts"] == {k: row["result"]["steps" if f == "physics_steps" else f] for k, f in FIELDS.items()}
        neutral = sum(e["counts"].get("neutral_replay_steps", 0) for e in bycase[case["id"]])
        assert neutral == (3*row["result"]["steps"] if captured else 0)
        goals = [e for e in bycase[case["id"]] if e["kind"] == "goal_reconstruction"]
        assert len(goals) == ((3 if captured else 1) if "recipe" in case else 0)
        if "recipe" in case:
            assert all(e["counts"]["native_steps"] == case["recipe"]["physics_ticks"] for e in goals)
    baseline = read(root/"workspace-baseline.json")
    for name, expected_sha in baseline["files"].items():
        path = root.parents[2]/name
        if sha(path) != expected_sha:
            # The dated record gets one owned append in the shared history.
            # Its pre-existing dirty contents must remain byte-identical.
            receipt = read(root/"history-append.json")
            assert name == receipt["path"] == "docs/history.md"
            suffix = receipt["suffix"].encode()
            content = path.read_bytes()
            assert content.endswith(suffix) and receipt["before_sha256"] == expected_sha
            assert hashlib.sha256(content[:-len(suffix)]).hexdigest() == expected_sha, ("foreign history changed", name)
    budget = Budget(root)
    assert budget.counts == counts
    originals = {read(read(r["case_path"])["scenario_path"]).get("metadata", {}).get("original_id", r["state_id"]) for r in rows}
    return {"passed": True, "rows": len(rows), "independent_originals": len(originals),
            "directional_executions": len({r["state_id"] for r in rows}),
            "complete_captures": len(proofs), "reconstructions": 2*len(proofs), "charged_steps": sum(counts.values()),
            "counts": counts, "bytes": budget.check(), "event_sha256": sha(root/"events.jsonl"),
            "allocation_sha256": sha(root/"allocation.json"), "foreign_files_preserved": len(baseline["files"]),
            "auditor_sha256": sha(__file__), "audit_native_transitions": 0,
            "abandoned_episodes_charged": len(abandoned), "rl_updates": 0, "contacts": contacts}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--pilot", action="store_true")
    args = p.parse_args()
    result = audit(args.root.resolve(), args.pilot)
    write_new(args.output, result)
    print(json.dumps({k: v for k, v in result.items() if k != "contacts"}))
