"""Prospectively declared inputs; native construction failures remain inventory."""
import argparse
import copy
import json
import os
from pathlib import Path

from study import CHOICES, TIMING, native, read, recipe, sha, write_new

REPO = Path(os.environ.get("PD_ARRIVAL_REPO", Path(__file__).resolve().parents[2])).resolve()
COMPOSITION = REPO/"outputs/arrival-composition/loop-20261024T051904Z"
REFERENCE = REPO/"outputs/timing-reference/loop-20261024T185303Z"
ORIGINAL = REPO/"outputs/airborne-arrival/loop-20261023T222023Z"
TIMING_STUDY = REPO/"outputs/arrival-timing-selection/loop-20261024T171406Z"


def old_cases():
    allocation = read(TIMING_STUDY/"comparison-allocation.json")
    cases = {}
    for item in allocation["cases"]:
        assert sha(item["path"]) == item["sha256"]
        case = read(item["path"])
        case["choice"] = case.get("goal_choice", case.get("choice"))
        case["population"] = "exposed · "+case["population"].removeprefix("confirmation_")
        cases[case["id"]] = case
    assert len(cases) == 180
    return cases


def reuse_directs():
    captures = {}
    for phase, filename in [("development", "fault.json"), ("development-completion", "result.json")]:
        for capture in read(REFERENCE/phase/filename)["captures"]:
            assert capture["mode"] == TIMING
            folder = Path(capture["capture"])
            e, proof = read(folder/"evaluation.json"), read(folder/"proof.json")
            assert sha(folder/"evaluation.json") == proof["capture_sha256"]
            assert sha(folder/"decisions.json") == proof["decisions_sha256"]
            assert e["verified_target_landing"] and e["integrity_passed"] and e["replay"]["complete_episode_verified"]
            assert capture["case"] not in captures
            captures[capture["case"]] = {"capture": str(folder),
                "evaluation_sha256": sha(folder/"evaluation.json"),
                "decisions_sha256": sha(folder/"decisions.json"),
                "proof_sha256": sha(folder/"proof.json")}
    assert len(captures) == 60
    return captures


def retained_arrivals():
    captures = {c["case"]: c["capture"] for phase in ["comparison", "proof-completion"]
                for c in read(TIMING_STUDY/phase/"result.json")["captures"]}
    assert len(captures) == 180
    return captures


def old_phase(output, pilot):
    output.mkdir()
    old, retained = old_cases(), retained_arrivals()
    selected = []
    fixed = {"composition-confirmation-000-support_short", "composition-confirmation-015-brake_long",
             "composition-confirmation-030-support_short", "composition-confirmation-045-brake_long"}
    for key, case in old.items():
        if case["choice"] == "direct":
            continue
        if pilot and int(case["state_id"].rsplit("-", 1)[1]) not in [0, 15, 30, 45]:
            continue
        path = output/"cases"/(key+".json")
        write_new(path, case)
        selected.append({"path": str(path), "sha256": sha(path),
                         "capture": not pilot or key in fixed, "retained_capture": retained[key]})
    write_new(output/"result.json", {"cases": selected, "reused_directs": reuse_directs(),
                                    "native_steps": 0, "new_originals": 0})
    return selected


def broad_phase(output, step_cap):
    output.mkdir()
    entries, inventory = [], []
    construction_steps = 0
    allocation = read(ORIGINAL/"full-allocation.json")
    core = [item for item in allocation["cases"] if item["population"] == "core"]
    assert len(core) == 36
    for item in core:
        assert sha(item["path"]) == item["sha256"]
        scenario = read(item["path"])
        for choice in CHOICES:
            case = {"id": scenario["id"]+"-"+choice, "state_id": scenario["id"],
                    "choice": choice, "scenario_path": item["path"], "scenario_sha256": item["sha256"],
                    "population": ("core" if int(scenario["metadata"]["angle_deg"]) <= 30 else "stress")+
                                  " · "+scenario["metadata"]["angle_deg"]+" degrees · "+scenario["metadata"]["energy"]}
            constructed = True
            if choice != "direct":
                r = recipe(scenario, choice)
                if construction_steps+r["physics_ticks"] > step_cap:
                    raise RuntimeError("construction reservation exhausted")
                generated = json.loads(native.generate_witness(json.dumps(scenario), json.dumps(r)))
                construction_steps += generated["native_steps"]
                gpath = output/"construction"/(case["id"]+".json")
                write_new(gpath, generated)
                case.update(recipe=r, construction_path=str(gpath), construction_sha256=sha(gpath))
                constructed = generated["admitted"]
                if constructed:
                    case["program"] = {"arrival": generated["request"], "land": True}
            record = {**case, "constructed": constructed}
            if constructed:
                path = output/"cases"/(case["id"]+".json")
                write_new(path, case)
                entries.append({"path": str(path), "sha256": sha(path), "capture": True})
                record["case_path"] = str(path)
            inventory.append(record)
    write_new(output/"result.json", {"cases": entries, "inventory": inventory,
        "native_steps": construction_steps, "scheduled_originals": 36,
        "scheduled_choices": 108, "failed_construction": sum(not r["constructed"] for r in inventory),
        "generator_sha256": sha(__file__), "native_sha256": sha(native.__file__)})
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=["pilot", "comparison", "broad"])
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    entries = broad_phase(args.output.resolve(), 1_000_000) if args.kind == "broad" else old_phase(
        args.output.resolve(), args.kind == "pilot")
    print(json.dumps({"kind": args.kind, "cases": len(entries)}))


if __name__ == "__main__":
    main()
