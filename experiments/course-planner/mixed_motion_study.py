"""Train and score whole-flight mixed-start policies using a frozen game host."""

import argparse
import math
import time
from itertools import pairwise
from pathlib import Path

from mixed_motion_flight import fly
from mixed_motion_policy import Policy
from velocity_ppo_run import read, save, sha


def potential(o):
    return (
        -0.40 * math.tanh(abs(o["target_dx_m"]) / 150.0)
        - 0.25 * math.tanh(max(0.0, o["touchdown_clearance_m"]) / 110.0)
        - 0.08 * math.tanh(abs(o["velocity_mps"]["y"]) / 20.0)
    )


def terminal_score(m, initial):
    if m["verified"]:
        return (
            2.0
            - 0.30 * min(1.0, m["fuel"] / max(1e-9, initial["fuel_kg"]))
            - 0.12 * m["time"] / 90.0
            - 0.08 * min(1.0, m["error"] / initial["target_pad_half_width_m"])
        )
    if m["physical"] == "timed_out":
        return -2.0
    return (
        -1.0
        - 0.35 * math.tanh(abs(m["end_dx"]) / 35.0)
        - 0.25 * math.tanh(abs(m["end_vy"]) / 8.0)
        - 0.16 * math.tanh(abs(m["end_vx"]) / 6.0)
        - 0.12 * math.tanh(abs(m["end_angle"]) / 0.16)
        - 0.12 * math.tanh(max(0.0, m["high_foot"]) / 0.5)
    )


def rewards(flight):
    obs = flight["observations"]
    potentials = [potential(o) for o in obs] + [0.0]
    result = [b - a for a, b in pairwise(potentials)]
    score = terminal_score(flight["metrics"], obs[0])
    result[-1] += score
    if not math.isclose(sum(result), score - potentials[0], abs_tol=1e-10):
        raise ValueError("finite game return failed its telescoping identity")
    return result


def runtime(root):
    import importlib.util

    protocol = read(root / "protocol.json")
    for name, key in [("whole_motion", "binary"), ("teacher.py", "teacher")]:
        if sha(root / "frozen" / name) != protocol[key + "_sha256"]:
            raise ValueError("frozen game input changed: " + name)
    spec = importlib.util.spec_from_file_location(
        "frozen_teacher", root / "frozen/teacher.py"
    )
    teacher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(teacher)
    return root / "frozen/whole_motion", teacher.desired_motion, protocol


def make_demos(root):
    binary, teacher, protocol = runtime(root)
    rows = read(root / "inputs/train.json")
    demos, summary = [], []
    for row in rows:
        f = fly(binary, root / row["path"], teacher)
        demos.append(list(zip(f["observations"], f["requests"], strict=True)))
        summary.append(
            {
                "id": row["id"],
                "metrics": f["metrics"],
                "steps": len(f["requests"]),
                "commands": f["command_sha256"],
            }
        )
    if len(demos) != protocol["demos"]:
        raise ValueError("wrong number of demonstrations")
    save(root / "demonstrations.json", demos)
    save(root / "demonstration-summary.json", summary)


def fit(root, arm, start, seed):
    binary, _, cfg = runtime(root)
    rows = read(root / "inputs/train.json")
    run = root / "fits" / f"{arm}-{start}-{seed}"
    run.mkdir(parents=True)
    p = Policy(seed, arm)
    p.save(run / "random.pt")
    if start == "demo":
        imitation = p.imitate(
            read(root / "demonstrations.json"), epochs=cfg["imitation_epochs"]
        )
        save(run / "imitation.json", imitation)
        p.save(run / "cloned.pt")
    before = time.monotonic()
    if len(rows) != cfg["training_games"] or len(rows) % cfg["batch"]:
        raise ValueError("incorrect fit budget")
    batch, history = [], []
    for i, row in enumerate(rows):
        session = p.session(False)
        tick = cfg["training_dropouts"].get(str(i))
        f = fly(
            binary,
            root / row["path"],
            session.act,
            override={} if tick is None else {tick: None},
        )
        r = rewards(f)
        batch.append((session, r))
        history.append(
            {
                "id": row["id"],
                "family": row["family"],
                "verified": f["metrics"]["verified"],
                "physical": f["metrics"]["physical"],
                "steps": len(r),
                "time": f["metrics"]["time"],
                "reward": sum(r),
                "terminal": terminal_score(f["metrics"], f["observations"][0]),
                "scheduled_tick": tick,
                "command_sha256": f["command_sha256"],
            }
        )
        if len(batch) == cfg["batch"]:
            update = p.update(batch)
            step = (i + 1) // cfg["batch"]
            save(run / f"update-{step:02}.json", {"update": update, "flights": history})
            print(
                f"{run.name} {step}/{cfg['updates']} landings {sum(x['verified'] for x in history)}/{len(history)}",
                flush=True,
            )
            batch, history = [], []
    p.save(run / "final.pt")
    save(
        run / "completed.json",
        {
            "games": len(rows),
            "updates": cfg["updates"],
            "ppo_elapsed_s": time.monotonic() - before,
            "final_sha256": sha(run / "final.pt"),
            "training_manifest_sha256": sha(root / "inputs/train.json"),
        },
    )


def qualified_panel(root):
    seal = read(root / "checkpoints.json")
    for rel, digest in seal["checkpoints"].items():
        if sha(root / rel) != digest:
            raise ValueError(f"checkpoint seal mismatch: {rel}")
    for name, digest in seal["manifests"].items():
        if sha(root / "inputs" / (name + ".json")) != digest:
            raise ValueError(f"roster seal mismatch: {name}")
    return seal


def make_choice(policy, teacher, parent):
    if parent is None:
        return teacher if policy is None else policy.session(True).act

    def recorded(observation):
        index = min(observation["physics_step"] // 60, len(parent) - 1)
        return parent[index]

    return recorded


def score(root, name, mode):
    binary, teacher, _ = runtime(root)
    seal = qualified_panel(root)
    rel = seal["groups"].get(name)
    policy = Policy.load(root / rel) if rel is not None else None
    if policy is None and name != "script":
        raise ValueError("unknown scored group")
    rows = read(root / "inputs/panel.json")
    panel_ids = {row["id"] for row in rows}
    if mode == "clean":
        if name == "script" or name.endswith("-final"):
            rows = rows + read(root / "inputs/legacy.json")
    elif mode not in ("perturbed", "tape"):
        raise ValueError("unknown scoring mode")
    else:
        eligible = set(seal["feedback"])
        rows = [r for r in rows if r["id"] in eligible]
    group = root / "scores" / (name + "_" + mode)
    group.mkdir(parents=True)
    scored = []
    for row in rows:
        case = row["id"]
        directory = group / case
        tick = seal["feedback"].get(case)
        override = {} if mode == "clean" else {tick: None, tick + 60: None}
        parent = None
        if mode == "tape":
            parent = read(
                root / "scores" / (name + "_clean") / case / "intentions.json"
            )
        f = fly(
            binary,
            root / row["path"],
            make_choice(policy, teacher, parent),
            keep=directory,
            override=override,
        )
        obs = f["observations"]
        reconstruct = make_choice(policy, teacher, parent)
        if [reconstruct(o) for o in obs] != f["intended"]:
            raise ValueError(f"planner reconstruction failed on {case}")
        commands = f["command_sha256"]
        save(directory / "intentions.json", f["intended"])
        track = [
            [
                o["sim_time_s"],
                o["position_m"]["x"],
                o["position_m"]["y"],
                o["velocity_mps"]["x"],
                o["velocity_mps"]["y"],
            ]
            for o in obs
        ]
        m = f["metrics"]
        stats = {
            "id": case,
            "family": row["family"],
            "origin": row["group"],
            "group": name,
            "mode": mode,
            "set": "panel" if case in panel_ids else "legacy",
            "metrics": m,
            "commands": commands,
            "decisions": len(obs),
            "checkpoint": rel,
            "scheduled_tick": tick if override else None,
            "reached_override": any(o["physics_step"] in override for o in obs),
            "changed_high_level_request": any(
                o["physics_step"] in override and req is not None
                for o, req in zip(obs, f["intended"], strict=True)
            ),
            "actions_reconstructed": True,
            "intention_sha256": sha(directory / "intentions.json"),
            "capture_sha256": sha(directory / "capture.json.gz"),
            "scenario_sha256": sha(root / row["path"]),
        }
        save(directory / "path.json", track)
        scored.append(stats)
    save(group / "scores.json", scored)
    print(
        name,
        mode,
        len(scored),
        sum(r["metrics"]["verified"] for r in scored),
        flush=True,
    )


def main():
    import torch

    torch.set_num_threads(1)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    subs = parser.add_subparsers(dest="operation", required=True)
    subs.add_parser("demos")
    t = subs.add_parser("fit")
    t.add_argument("arm", choices=["live", "clock"])
    t.add_argument("start", choices=["scratch", "demo"])
    t.add_argument("seed", type=int)
    e = subs.add_parser("score")
    e.add_argument("group")
    e.add_argument("mode", choices=["clean", "perturbed", "tape"])
    args = parser.parse_args()
    if args.operation == "demos":
        make_demos(args.root)
    elif args.operation == "fit":
        fit(args.root, args.arm, args.start, args.seed)
    else:
        score(args.root, args.group, args.mode)


if __name__ == "__main__":
    main()
