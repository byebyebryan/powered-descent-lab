"""Run bound whole-motion continuations and retain the native captures."""

import argparse
import json
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Timer

from terminal_handoff_audit import episode, planned, qualify, read


def write(path, value):
    with path.open("x") as f:
        json.dump(value, f, indent=2, allow_nan=False)


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def flight(binary, row, arm, out, parent, actor, scripted):
    out.mkdir()
    tick = row["tick"]
    spec = out / "handoff.json"
    write(spec, {"branch_tick": tick, "arm": arm})
    path = out / "capture.json"
    historical = parent["trace"][::30]
    calls = []
    with (
        (out / "stderr.log").open("x") as log,
        subprocess.Popen(
            [binary, row["scenario"], path, spec],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
            bufsize=1,
        ) as process,
    ):
        watchdog = Timer(120, process.kill)
        watchdog.daemon = True
        watchdog.start()
        try:
            ended = False
            for line in process.stdout:
                event = json.loads(line)
                assert not ended
                if event["type"] == "end":
                    ended = True
                    continue
                obs = event["observation"]
                b = obs["physics_step"]
                assert event["type"] == "observe" and b == 60 * len(calls)
                if arm == "script" and b >= tick:
                    request = scripted(obs)
                else:
                    assert arm != "terminal" or b < tick
                    assert obs == historical[len(calls)]["obs"]
                    request = actor.act(obs)
                    assert request == historical[len(calls)]["request"]
                calls.append({"observation": obs, "request": request})
                process.stdin.write(json.dumps(request, allow_nan=False) + "\n")
                process.stdin.flush()
            process.stdin.close()
            assert process.wait(timeout=15) == 0 and ended, out
        finally:
            watchdog.cancel()
            if process.poll() is None:
                process.kill()
                process.wait()
    if arm == "terminal":
        assert len(calls) == tick // 60
    capture = read(path)
    assert capture["scenario_sha256"] == row["scenario_sha256"]
    assert (
        capture["evaluation"]["evidence_before"]["executable_sha256"]
        == row["binary_sha256"]
    )
    result = qualify(capture, arm, tick)
    with (out / "protocol.jsonl").open("x") as log:
        for call in calls:
            log.write(json.dumps(call, allow_nan=False) + "\n")
    write(out / "arm.json", {"capture_sha256": digest(path), "metrics": result})
    return capture, result


def fly_seed(args):
    binary, course, output, rows = args
    import torch

    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    sys.path.insert(0, str(course / "whole-motion-imitation.S1r32khy"))
    from option import load
    from teacher import desired_motion

    results = []
    for row in rows:
        case = output / "cases" / row["stem"]
        case.mkdir()
        assert all(
            digest(row[name]) == row[f"{name}_sha256"]
            for name in ("scenario", "parent", "model")
        )
        actor = load(row["model"]).session(True)
        parent = read(Path(row["parent"]))
        assert (row["stratum"], row["tick"]) == planned(parent["trace"])
        baseline, result = flight(
            binary, row, "learner", case / "learner", parent, actor, desired_motion
        )
        assert (
            episode(baseline) == episode(parent)
            and baseline["trace"] == parent["trace"]
        )
        arms = {"learner": result}
        if row["tick"] is not None:
            for arm in ("script", "terminal"):
                continuation, score = flight(
                    binary, row, arm, case / arm, parent, actor, desired_motion
                )
                n = row["tick"] // 2
                assert (
                    baseline["handoff"]["boundary"]
                    == continuation["handoff"]["boundary"]
                )
                assert baseline["trace"][:n] == continuation["trace"][:n]
                assert (
                    episode(baseline)["run"]["actions"][:n]
                    == episode(continuation)["run"]["actions"][:n]
                )
                arms[arm] = score
        receipt = {**row, "arms": arms}
        write(case / "case.json", receipt)
        results.append(receipt)
        print(
            row["stem"],
            row["stratum"],
            [(k, v["physical"]) for k, v in arms.items()],
            flush=True,
        )
    return results


def main():
    if not __debug__:
        raise RuntimeError("Run the handoff study with proof assertions enabled")
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("mode", choices=["smoke", "full"])
    for name in ("binary", "course", "output"):
        args.add_argument(name, type=lambda text: Path(text).resolve())
    opts = args.parse_args()
    reflection = opts.course / "whole-motion-reflection.PVdcYk3k"
    prior = opts.course / "whole-motion-ppo.PKEhnc5z"
    origins = opts.course / "whole-motion-imitation.S1r32khy"
    seal = read(reflection / "learned-seal.json")["models"]
    groups = []
    binary_hash = digest(opts.binary)
    anchors = {"pad-000", "rising-002", "descending-000", "contact-002"}
    dependencies = {
        str(p): digest(p)
        for p in [
            prior / "frozen/teacher.py",
            prior / "frozen/src/mixed_motion_policy.py",
            origins / "option.py",
            origins / "game.py",
            reflection / "learned-seal.json",
            Path(__file__).resolve(),
            Path(__file__).with_name("terminal_handoff_audit.py").resolve(),
            opts.binary,
        ]
    }
    for seed in (419, 773, 947):
        model = reflection / "fit" / f"original-{seed}.pt"
        assert digest(model) == seal[f"original-{seed}"]
        group = []
        index = read(reflection / "scores" / f"original-{seed}" / "scores.json")
        for item in index:
            ident = item["id"]
            if opts.mode == "smoke" and (
                seed != 419 or ident.removeprefix("imitation-dev-") not in anchors
            ):
                continue
            parent = (
                reflection / "scores" / f"original-{seed}" / ident / "capture.json.gz"
            )
            scenario = origins / "dev/cases" / f"{ident}.json"
            data = read(parent)
            assert data["scenario_sha256"] == digest(scenario)
            assert digest(parent) == item["capture_sha256"]
            stratum, tick = planned(data["trace"])
            group.append(
                {
                    "stem": f"original-{seed}__{ident}",
                    "seed": seed,
                    "id": ident,
                    "family": item["family"],
                    "stratum": stratum,
                    "tick": tick,
                    "binary_sha256": binary_hash,
                    "scenario": str(scenario),
                    "scenario_sha256": digest(scenario),
                    "parent": str(parent),
                    "parent_sha256": digest(parent),
                    "model": str(model),
                    "model_sha256": seal[f"original-{seed}"],
                }
            )
        if group:
            groups.append(group)
    assert sum(map(len, groups)) == (4 if opts.mode == "smoke" else 60)
    opts.output.mkdir()
    (opts.output / "cases").mkdir()
    write(
        opts.output / "input-seal.json",
        {"mode": opts.mode, "dependencies": dependencies, "cases": groups},
    )
    with ProcessPoolExecutor(len(groups)) as pool:
        results = [
            row
            for group in pool.map(
                fly_seed,
                [(opts.binary, opts.course, opts.output, group) for group in groups],
            )
            for row in group
        ]
    assert all(digest(path) == sha for path, sha in dependencies.items())
    write(opts.output / "results.json", results)


if __name__ == "__main__":
    main()
