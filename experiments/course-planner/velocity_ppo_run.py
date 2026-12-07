"""Fit and fly boost-velocity PPO policies on sealed native game scenarios."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

from landing_objective import FAILURE_REWARD, REWARD_SCALE_KG, TOUCHDOWN_TOLERANCE_M

ARMS = ("launch", "clock", "single", "repeated")
SEEDS = (419, 773, 947)
CONTROLS = ("ordinary", "early", "pilot_schedule", "pilot_observed")
WINDOWS = dict(zip((480, 840, 1080, 1320, 1560, 1800, 2040),
                   (600, 1080, 1320, 1560, 1800, 2040, 2160), strict=True))
PILOT_ACTIONS = {"early_only": None, "steady": [0, 0], "advance": [6, 0],
                 "climb": [0, 6], "ease": [-6, 6]}


def read(path):
    return json.loads(Path(path).read_bytes())


def encoded(value):
    return (json.dumps(value, allow_nan=False, separators=(",", ":"), sort_keys=True) + "\n").encode()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, value):
    """Publish complete JSON create-only, including when workers exit mid-write."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as temp:
        temp.write(encoded(value))
        temp.flush()
        os.link(temp.name, path)


def metrics(end):
    landed = end["physical"] == "landed_on_target" and end["mission"] == "success"
    fuel, duration, error = end["fuel"], end["time"], end["error"]
    if not (0 <= fuel <= 6300 and 0 < duration <= 90.0000001):
        raise ValueError("native fuel or time outside the scenario envelope")
    if landed:
        if error is None or not math.isfinite(error) or error < 0:
            raise ValueError("successful landing requires a finite absolute pad error")
        cost = fuel + 10 * duration + 20 * max(0.0, error - TOUCHDOWN_TOLERANCE_M)
        return cost, 1.0 - cost / REWARD_SCALE_KG
    if error is not None:
        raise ValueError("failed flight cannot have landing-only precision")
    return None, FAILURE_REWARD


class Script:
    def __init__(self, name, state, pilot):
        self.name = name
        self.pilot = pilot[f"{90 if state['elevation_m'] > 0 else 0}/{int(state['cargo_kg'])}"]

    def respond(self, tick, state):
        if self.name == "ordinary":
            return None
        if tick == 480:
            return [2, 2]
        if tick != 840 or self.name == "early":
            return None
        if self.name == "pilot_schedule":
            return PILOT_ACTIONS[self.pilot["common"]]
        vel = (state["along_velocity_mps"], state["vertical_velocity_mps"])
        index = min(range(2), key=lambda i: math.dist(self.pilot["release"][i], vel))
        return PILOT_ACTIONS[self.pilot["by_history"][index]]


def fly(binary, row, make_session):
    if sha(row["scenario"]) != row["scenario_sha256"]:
        raise ValueError(f"scenario changed for {row['id']}")
    argv = [str(binary), row["scenario"], json.dumps(row["cap"], allow_nan=False)]
    decisions = []
    launch = session = end = None
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, bufsize=1) as proc:
        try:
            for line in proc.stdout:
                event = json.loads(line)
                kind = event["type"]
                if kind == "launch" and launch is None:
                    if event["tick"] != 0:
                        raise ValueError("unexpected launch tick")
                    launch = event["state"]
                    session = make_session(launch)
                elif kind == "decision" and session is not None:
                    tick, state = event["tick"], event["state"]
                    if tick not in WINDOWS or (decisions and tick <= decisions[-1]["tick"]):
                        raise ValueError(f"invalid native decision clock {tick}")
                    action = session.respond(tick, state)
                    if action is not None and (len(action) != 2 or not all(-6 <= a <= 6 for a in action)):
                        raise ValueError(f"invalid velocity action {action}")
                    proc.stdin.write(json.dumps(action, allow_nan=False) + "\n")
                    proc.stdin.flush()
                    decisions.append(dict(tick=tick, state=state, action=action))
                elif kind == "end" and session is not None and end is None:
                    end = event
                else:
                    raise ValueError(f"unexpected native event {kind}")
            if proc.wait() != 0 or end is None:
                raise RuntimeError(f"incomplete native flight for {row['id']}")
        finally:
            if proc.poll() is None:
                proc.kill()
    cost, reward = metrics(end)
    return session, dict(case=row["id"], launch=launch, decisions=decisions, end=end, cost=cost, reward=reward)


def program_for(flight, cap):
    pulses = []
    for event in flight["decisions"]:
        if event["action"] is not None:
            along, up = event["action"]
            tick = event["tick"]
            pulses.append(dict(tick=tick, end_tick=WINDOWS[tick], delta_along_mps=float(along),
                               delta_up_mps=float(up)))
    return {"cap": cap, "pulses": pulses}


def train(root, seed, arm):
    from velocity_ppo_policy import Policy, Session

    frozen = read(root / "freeze.json")
    manifest = root / "roster/training" / f"{seed}.json"
    if sha(manifest) != frozen["training"][str(seed)]:
        raise ValueError("training manifest binding failed")
    rows = read(manifest)
    if len(rows) != 384:
        raise ValueError("a fit requires exactly 384 training flights")
    destination = root / "fits" / f"{arm}-{seed}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(destination)
    # Keep an interrupted fit for inspection and only expose completed checkpoints.
    output = Path(tempfile.mkdtemp(prefix=f".{arm}-{seed}-", dir=destination.parent))
    policy = Policy(seed)
    policy.save(output / "initial.json")
    batch, updates = [], []
    with (output / "flights.jsonl").open("xb") as journal:
        for i, row in enumerate(rows, 1):
            session, flight = fly(root / "velocity_train", row,
                                  lambda launch: Session(policy, arm, launch, training=True))
            batch.append({"steps": session.steps, "reward": flight["reward"]})
            flight["policy_steps"] = session.steps
            journal.write(encoded(flight))
            if i % 32 == 0:
                journal.flush()
                stats = policy.update(batch)
                updates.append(dict(completed=i, optimizer=stats,
                                    mean_reward=sum(f["reward"] for f in batch) / len(batch)))
                batch.clear()
    policy.save(output / "final.json")
    if len(updates) != 12 or sha(manifest) != frozen["training"][str(seed)]:
        raise RuntimeError("fit budget or manifest changed")
    digests = {name: sha(output / name) for name in ("initial.json", "final.json", "flights.jsonl")}
    save(output / "receipt.json", dict(arm=arm, seed=seed, flights=len(rows), updates=updates,
                                      files=digests, manifest_sha256=sha(manifest),
                                      freeze_sha256=sha(root / "freeze.json")))
    output.rename(destination)


def panel_group(root, name):
    from velocity_ppo_policy import Policy, Session

    seal = read(root / "checkpoints.json")
    manifest = root / "roster/panel.json"
    if sha(manifest) != read(root / "freeze.json")["panel"]:
        raise ValueError("held-out manifest binding failed")
    rows = read(manifest)
    pilot = read(root / "pilot-choices.json")["strata"]
    checkpoint_hash = None
    if name in CONTROLS:
        factory = lambda state: Script(name, state, pilot)
    else:
        arm, seed, mode = name.split("-")
        path = root / "fits" / f"{arm}-{seed}" / ("initial.json" if mode == "initial" else "final.json")
        checkpoint_hash = sha(path)
        if checkpoint_hash != seal[f"{arm}-{seed}"][path.name]:
            raise ValueError("checkpoint differs from all-fits seal")
        policy = Policy.load(path)
        factory = lambda state: Session(policy, arm, state, training=False,
                                        observations="stale" if mode == "stale" else "normal")
    flights = []
    for row in rows:
        _, flight = fly(root / "velocity_train", row, factory)
        flight["program"] = program_for(flight, row["cap"])
        flights.append(flight)
    save(root / "live" / f"{name}.json", dict(name=name, checkpoint_sha256=checkpoint_hash,
                                              panel_sha256=sha(manifest), flights=flights))


def main():
    import torch

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("operation", choices=("train", "panel"))
    parser.add_argument("group")
    args = parser.parse_args()
    torch.set_num_threads(1)
    frozen = read(args.root / "freeze.json")
    if sha(args.root / "velocity_train") != frozen["native_sha256"]:
        raise ValueError("frozen simulator differs")
    for source, digest in frozen["python_sources"].items():
        if sha(Path(__file__).parent / source) != digest:
            raise ValueError(f"frozen Python source differs: {source}")
    if args.operation == "train":
        arm, seed = args.group.split("-")
        if arm not in ARMS or int(seed) not in SEEDS:
            raise ValueError("unknown training fit")
        train(args.root, int(seed), arm)
    else:
        panel_group(args.root, args.group)


if __name__ == "__main__":
    main()
