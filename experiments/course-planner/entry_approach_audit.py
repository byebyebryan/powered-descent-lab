"""Recompute the sealed selector, flown requests and comparisons from retained evidence."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

import entry_approach_policy as policy
from entry_approach_study import (
    FINAL, FROZEN_SEED, adaptive_summary, check_host, compare, file_receipt, object_digest,
)
from live_handoff_study import PROOF, load_actors
from terminal_handoff_audit import read
from terminal_handoff_study import write

ACTOR = None
NATIVE_IDENTITY = None


def actor_init(inputs):
    global ACTOR, NATIVE_IDENTITY
    ACTOR = load_actors(inputs, {FROZEN_SEED})[FROZEN_SEED]
    NATIVE_IDENTITY = inputs["binary_sha256"], inputs["native_sources"]


def verify_file(receipt):
    path = Path(receipt["path"])
    assert file_receipt(path) == receipt
    return path


def request_readback(session, calls, speed):
    """Derive the allowed override from wire inputs and replay the frozen actor."""
    exit_tick = None
    eligible = 0
    changed = []
    for call in calls:
        obs = call["observation"]
        tick = obs["physics_step"]
        falling = obs["velocity_mps"]["y"] < 0
        if exit_tick is None and falling and obs["touchdown_clearance_m"] <= 60:
            exit_tick = tick
        original = session.act(obs)
        expected = original
        active = exit_tick is None and falling and original is not None and original[1] < 0
        if active:
            eligible += 1
            if speed != "identity":
                expected = [original[0], -float(speed)]
        assert call["request"] == expected, (tick, speed, call["request"], expected)
        if expected != original:
            changed.append({"tick": tick, "raw": original, "emitted": expected})
    return eligible, exit_tick, changed


def audit_parent(job):
    record, registration, assignments = job
    assert all(record[key] == registration[key] for key in ("id", "family", "shift", "split"))
    assert set(record["arms"]) == set(assignments)
    all_calls = {}
    compared = Counter()
    for arm, logged in record["arms"].items():
        capture = verify_file(logged["capture"])
        document = read(capture)
        assert document["scenario_sha256"] == registration["sha256"]
        assert document["proof"] == PROOF
        evaluation = document["evaluation"]
        snapshot = evaluation["evidence_before"]
        assert snapshot == evaluation["evidence_after"]
        assert (snapshot["executable_sha256"], snapshot["source_files"]) == NATIVE_IDENTITY
        spec = document["handoff"]["spec"]
        assert check_host(document, spec) == {
            key: value for key, value in logged.items()
            if key not in ("capture", "protocol", "selection", "action", "eligible_requests", "changed_requests", "disarmed_tick")
        }
        assert read(capture.parent / "receipt.json") == {
            "capture_sha256": logged["capture"]["sha256"], "native_start_tick": logged["native_tick"],
        }
        trace = document["trace"]
        obs = trace[0]["obs"]
        digest = object_digest(obs)
        assert digest == record["initial_observation_sha256"]
        initial = policy.features(obs)
        assert initial == record["initial_features"]
        path = verify_file(logged["protocol"])
        calls = [json.loads(line) for line in path.read_text().splitlines()]
        start = logged["native_tick"]
        pre_native = trace if start is None else trace[:start // 2]
        assert calls == [{"observation": row["obs"], "request": row["request"]} for row in pre_native[::30]]
        selector = assignments[arm]
        if selector is None:
            assert not calls and start == 0 and not spec.get("live")
            assert bool(spec.get("settled_centering_live")) == (arm == "common_stock")
            continue
        assert spec.get("live") and spec.get("settled_centering_live") and calls
        speed = policy.choose(selector, initial)
        n, exit_tick, changes = request_readback(ACTOR.session(True), calls, speed)
        selection = read(verify_file(logged["selection"]))
        assert selection == {
            "initial_observation_sha256": digest, "features": initial, "selector": selector,
            "action": speed, "changes": changes, "disarmed_tick": exit_tick, "eligible_requests": n,
        }
        assert (logged["action"], logged["eligible_requests"], logged["changed_requests"], logged["disarmed_tick"]) == (
            speed, n, len(changes), exit_tick,
        )
        all_calls[arm] = calls
        compared.update({"actor_requests": len(calls), "eligible_requests": n, "changed_requests": len(changes)})

    if "selected" in all_calls:
        selected, fixed = (record["arms"][arm] for arm in ("selected", "fixed"))
        if selected["entry_prefix_sha256"] != fixed["entry_prefix_sha256"]:
            first = next((pair for pair in zip(all_calls["selected"], all_calls["fixed"]) if pair[0] != pair[1]), None)
            assert first is not None and first[0]["observation"] == first[1]["observation"]
            compared["changed_selected_fixed_prefix"] += 1
    return dict(compared)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    for name in ("development", "fresh", "output"):
        args.add_argument(name, type=Path)
    args.add_argument("--workers", type=int, default=8)
    args = args.parse_args()
    decision = read(args.development / "decision.json")
    seal = read(verify_file(decision["seal"]))
    development = read(verify_file(decision["development"]))["results"]
    fresh_summary_path = args.fresh / "summary.json"
    fresh = read(fresh_summary_path)
    final_seal = read(verify_file(fresh["fresh_seal"]))
    assert verify_file(final_seal["decision"]) == args.development / "decision.json"
    for role in ("roster", "qualification"):
        verify_file(seal[role])
    for source in seal["inputs"]["native_sources"]:
        verify_file(source)
    for path, sha256 in seal["inputs"]["sources"].items():
        verify_file({"path": path, "sha256": sha256})
    rows = {row["id"]: row for row in seal["parents"]}
    for row in rows.values():
        verify_file({"path": row["scenario_path"], "sha256": row["sha256"]})
    dev_ids = {row["id"] for row in development}
    fresh_ids = {row["id"] for row in fresh["results"]}
    assert not dev_ids.intersection(fresh_ids)
    assert len(development) == len(dev_ids) == 48
    assert len(fresh["results"]) == len(fresh_ids) == 36
    assert dev_ids.union(fresh_ids) == set(rows)
    fit = [row for row in development if row["split"] == "fit"]
    validation = [row for row in development if row["split"] == "validation"]
    assert [row["id"] for row in fit] == decision["fit_parents"]
    assert [row["id"] for row in validation] == decision["validation_parents"]
    assert len(fit) == 32 and len(validation) == 16
    refit = json.loads(json.dumps(policy.fit(fit)))
    assert all(decision[key] == value for key, value in refit.items())
    for key in ("fixed", "selector"):
        assert decision["validation"][key] == json.loads(json.dumps(policy.split_score(validation, decision[key])))
    dev_choices = {name: {"action": name} for name in policy.MENU}
    fresh_choices = {
        "selected": decision["selector"], "fixed": decision["fixed"], "raw": {"action": "identity"},
        "ordinary": None, "common_stock": None,
    }
    if decision["selector"] is None:
        del fresh_choices["selected"]
    assert final_seal["assignments"] == fresh_choices
    assert set(fresh_choices).issubset(FINAL)
    assert fresh["adaptive"] == (adaptive_summary(fresh["results"]) if "selected" in fresh_choices else None)
    assert fresh["captures"] == len(fresh_ids) * len(fresh_choices)
    for group, checks in fresh["comparisons"].items():
        parents = [
            row for row in fresh["results"]
            if group == "overall" or group == f"{row['family']}/{row['shift']}"
        ]
        for key, reported in checks.items():
            candidate, baseline = key.split("_vs_")
            assert reported == compare(parents, candidate, baseline)
    jobs = [(row, rows[row["id"]], dev_choices) for row in development]
    jobs += [(row, rows[row["id"]], fresh_choices) for row in fresh["results"]]
    tally = Counter()
    with ProcessPoolExecutor(max_workers=args.workers, initializer=actor_init, initargs=(seal["inputs"],)) as pool:
        for counts in pool.map(audit_parent, jobs):
            tally.update(counts)
    write(args.output, {
        "audit_source": file_receipt(Path(__file__).resolve()),
        "decision": final_seal["decision"], "summary": file_receipt(fresh_summary_path),
        "dev_parents": len(dev_ids), "fresh_parents": len(fresh_ids),
        "captures": len(dev_ids) * len(dev_choices) + fresh["captures"],
        "fit_recomputed": True, "comparisons_recomputed": True, "request_readback": tally,
    })


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with proof assertions enabled")
    main()
