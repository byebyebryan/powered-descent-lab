"""Read back the recorded diagnostic against the frozen inputs and raw native tapes."""

import argparse
import gzip
import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean, median
from struct import pack


def read(path):
    return json.loads(
        gzip.decompress(path.read_bytes())
        if path.suffix == ".gz"
        else path.read_bytes()
    )


def episode(d):
    return d["evaluation"]["execution"]["episode"]


def command_hash(actions):
    h = sha256()
    for item in actions:
        command = item["command"]
        h.update(
            pack(
                "<Qdd",
                item["physics_step"],
                command["throttle_frac"],
                command["target_attitude_rad"],
            )
        )
    return h.hexdigest()


def planned(trace):
    eligible = []
    for row in trace:
        if row["tick"] < 60 or row["tick"] % 60:
            continue
        o = row["obs"]
        if (
            o["velocity_mps"]["y"] < 0
            and 12 <= o["touchdown_clearance_m"] <= 60
            and abs(o["target_dx_m"]) <= 60
        ):
            eligible.append(row)
    for stratum, low, high in (("pre_flare", 40, float("inf")), ("flare_only", 8, 40)):
        for row in eligible:
            if low < row["obs"]["height_above_target_m"] <= high:
                return stratum, row["tick"]
    return "neither", None


def capture(case, arm):
    path = case / arm / "capture.json"
    return read(path if path.is_file() else path.with_suffix(".json.gz"))


def qualify(document, arm, tick):
    e = episode(document)
    final = e["final_state"]
    ev = document["evaluation"]
    manifest = e["run"]["manifest"]
    assert document["proof"] == {
        "integrity": True,
        "complete_replay": True,
        "reconstruction": True,
        "neutral_replays": [True] * 3,
    }
    assert ev["integrity_passed"]
    assert ev["replay"]["complete_episode_verified"]
    assert e["failure"] is None and e["stop"] in (
        "mission_terminal",
        "scenario_horizon_reached",
    )
    assert final["physical_outcome"] == manifest["physical_outcome"]
    assert final["mission_outcome"] == manifest["mission_outcome"]
    assert final["end_reason"] == manifest["end_reason"]
    landed = (
        e["stop"] == "mission_terminal"
        and final["physical_outcome"] == "landed_on_target"
        and final["mission_outcome"] == "success"
        and final["end_reason"] == "touchdown_on_target"
    )
    assert ev["verified_target_landing"] == landed

    handoff = document["handoff"]
    assert handoff["spec"] == {"arm": arm, "branch_tick": tick}
    actions = e["run"]["actions"]
    updates = ev["execution"]["controller_updates"]
    assert document["command_sha256"] == command_hash(actions)
    for row, item, update in zip(document["trace"], actions, updates, strict=True):
        assert row["tick"] == item["physics_step"] == update["physics_step"]
        assert row["command"] == item["command"] == update["frame"]["command"]
        if arm == "terminal" and tick is not None and row["tick"] >= tick:
            assert row["owner"] == "terminal_pdg" and row["request"] is None
            assert update["frame"]["phase"] is not None
        else:
            assert row["owner"] == ("coast" if row["request"] is None else "tracker")

    if tick is None:
        assert handoff["boundary"] is None
        branch_state = None
    else:
        branch = handoff["boundary"]
        n = tick // 2
        assert branch["prefix_command_sha256"] == command_hash(actions[:n])
        assert branch["observation"] == document["trace"][n]["obs"]
        branch_state = branch["state"]
        assert branch_state["physics_step"] == tick
        assert branch_state["held_command"] == actions[n - 1]["command"]
        for field in (
            "position_m",
            "velocity_mps",
            "attitude_rad",
            "fuel_kg",
            "sim_time_s",
        ):
            assert branch_state[field] == branch["observation"][field]
    summary = manifest["summary"]
    assert (
        abs(
            (document["scenario"]["vehicle"]["initial_fuel_kg"] - final["fuel_kg"])
            - summary["fuel_used_kg"]
        )
        < 1e-8
    )
    return {
        "landing": landed,
        "physical": final["physical_outcome"],
        "mission": final["mission_outcome"],
        "time_s": final["sim_time_s"],
        "fuel_kg": summary["fuel_used_kg"],
        "post_time_s": final["sim_time_s"] - branch_state["sim_time_s"]
        if branch_state
        else None,
        "post_fuel_kg": branch_state["fuel_kg"] - final["fuel_kg"]
        if branch_state
        else None,
        "error_m": abs(summary["landing"]["touchdown_center_offset_m"])
        if landed
        else None,
    }


def aggregate(rows, alt):
    common = [
        r for r in rows if r["arms"]["learner"]["landing"] and r["arms"][alt]["landing"]
    ]
    result = {
        "scheduled": len(rows),
        "learner_landings": sum(r["arms"]["learner"]["landing"] for r in rows),
        "alternative_landings": sum(r["arms"][alt]["landing"] for r in rows),
        "gains": [
            r["key"]
            for r in rows
            if not r["arms"]["learner"]["landing"] and r["arms"][alt]["landing"]
        ],
        "losses": [
            r["key"]
            for r in rows
            if r["arms"]["learner"]["landing"] and not r["arms"][alt]["landing"]
        ],
        "shared_landings": len(common),
    }
    for key in ("post_time_s", "post_fuel_kg", "error_m"):
        delta = [row["arms"][alt][key] - row["arms"]["learner"][key] for row in common]
        result[key] = (
            {"mean_change": mean(delta), "median_change": median(delta)}
            if delta
            else None
        )
    return result


def audit(study, reference, output):
    rows = []
    seen = set()
    for case in sorted((study / "cases").iterdir()):
        learner = capture(case, "learner")
        ident = learner["scenario"]["id"]
        case_record = read(case / "case.json")
        model = re.search(r"(?<!\d)(419|773|947)(?!\d)", case.name)
        seed = int(model[1]) if model else case_record["seed"]
        key = f"{seed}/{ident.removeprefix('imitation-dev-')}"
        assert key not in seen
        seen.add(key)
        parent = read(
            reference / "scores" / f"original-{seed}" / ident / "capture.json.gz"
        )
        assert learner["scenario_sha256"] == parent["scenario_sha256"]
        assert learner["trace"] == parent["trace"], key
        assert learner["command_sha256"] == parent["command_sha256"], key
        assert episode(learner) == episode(parent), key
        stratum, tick = planned(parent["trace"])
        assessed = {"learner": qualify(learner, "learner", tick)}
        if tick is not None:
            for arm in ("script", "terminal"):
                alternative = capture(case, arm)
                assessed[arm] = qualify(alternative, arm, tick)
                assert alternative["scenario_sha256"] == parent["scenario_sha256"]
                assert episode(alternative)["limits"] == episode(learner)["limits"]
                assert (
                    alternative["handoff"]["boundary"] == learner["handoff"]["boundary"]
                )
                assert (
                    alternative["trace"][: tick // 2] == learner["trace"][: tick // 2]
                )
                assert (
                    episode(alternative)["run"]["actions"][: tick // 2]
                    == episode(learner)["run"]["actions"][: tick // 2]
                )
        else:
            assert not (case / "script").exists() and not (case / "terminal").exists()
        rows.append(
            {
                "key": key,
                "case": case.name,
                "stratum": stratum,
                "tick": tick,
                "arms": assessed,
            }
        )

    coverage = Counter(row["stratum"] for row in rows)
    assert coverage == {"pre_flare": 36, "flare_only": 23, "neither": 1}
    totals = {
        name: {
            alt: aggregate([r for r in rows if r["stratum"] in strata], alt)
            for alt in ("script", "terminal")
        }
        for name, strata in (
            ("pre_flare", ("pre_flare",)),
            ("flare_only", ("flare_only",)),
            ("paired", ("pre_flare", "flare_only")),
        )
    }
    result = {
        "coverage": coverage,
        "comparison": totals,
        "rows": rows,
        "raw_capture_count": sum(len(r["arms"]) for r in rows),
        "frozen_learners_equal": len(rows),
        "common_prefix_state_and_commands_verified": coverage["pre_flare"]
        + coverage["flare_only"],
    }
    with output.open("x") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
    print(json.dumps(totals, indent=2))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run the handoff audit with proof assertions enabled")
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("study", type=Path)
    args.add_argument("reference", type=Path)
    args.add_argument("output", type=Path)
    values = args.parse_args()
    audit(values.study, values.reference, values.output)
