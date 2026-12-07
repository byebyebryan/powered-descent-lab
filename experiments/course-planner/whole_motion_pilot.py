"""Fly a single independent, half-second motion policy in the 2D lander game."""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path


def desired_motion(observation):
    """An inspectable development witness, shared by all starts and destinations."""
    dx = observation["target_dx_m"]
    clearance = observation["touchdown_clearance_m"]
    vx = observation["velocity_mps"]["x"]
    vy = observation["velocity_mps"]["y"]
    distance = abs(dx)
    # Leave room to translate; as the pad gets closer the desired clearance falls.
    reference_clearance = min(55.0, 0.18 * distance) - 4.0
    moving_toward_pad = (dx > 0 and vx > 6.0) or (dx < 0 and vx < -6.0)
    if distance > 30 and clearance > max(28.0, reference_clearance + 6.0):
        if moving_toward_pad and vy > -4.0:
            return None
    # On the source pad, first gain sufficient foot clearance to tilt.
    lateral_limit = min(31.0, max(0.0, 1.2 * (clearance - 3.0)))
    desired_x = max(-lateral_limit, min(lateral_limit, dx / 4.5))
    desired_y = max(-12.0, min(18.0, (reference_clearance - clearance) / 3.0))
    if distance < 8.0 and clearance < 12.0:
        desired_y = -min(2.0, 1.0 + 0.10 * max(0.0, clearance))
    # Leave the tracker time to arrest descent and level both feet near contact.
    desired_y = max(desired_y, -max(1.0, clearance / 6.0))
    return [desired_x, desired_y]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, allow_nan=False, indent=2)
        stream.write("\n")


def fly(binary, scenario, output, hold_from_tick=None, requests_from=None):
    if hold_from_tick is not None and (hold_from_tick <= 0 or hold_from_tick % 60):
        raise ValueError("hold tick must be a positive decision boundary")
    if requests_from is not None and hold_from_tick is None:
        raise ValueError("a saved prefix needs a hold tick")
    output.mkdir(parents=True, exist_ok=False)
    policy_path = Path(__file__)
    inputs = {"script": digest(policy_path), "binary": digest(binary), "scenario": digest(scenario)}
    prefix = None
    if requests_from is not None:
        inputs["parent_decisions"] = digest(requests_from)
        prefix = json.loads(requests_from.read_text())
        index = hold_from_tick // 60
        if len(prefix) <= index:
            raise ValueError("parent did not reach the requested branch decision")
    decisions = []
    hold_reached = False
    ended = False
    capture = output / "capture.json"
    with (output / "stderr.log").open("x") as log, subprocess.Popen(
        [str(binary), str(scenario), str(capture)], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=log, text=True, bufsize=1,
    ) as proc:
        try:
            for line in proc.stdout:
                message = json.loads(line)
                if ended:
                    raise RuntimeError("unexpected data after end event")
                if message["type"] == "end":
                    ended = True
                    continue
                if message["type"] != "observe":
                    raise ValueError("unexpected game event")
                obs = message["observation"]
                tick = obs["physics_step"]
                if tick != 60 * len(decisions):
                    raise ValueError(f"unexpected decision tick {tick}")
                if hold_from_tick is not None and tick >= hold_from_tick:
                    request = decisions[-1]["request"]
                    hold_reached = True
                elif prefix is not None:
                    parent = prefix[len(decisions)]
                    if parent["tick"] != tick:
                        raise ValueError("parent decision off cadence")
                    request = parent["request"]
                else:
                    request = desired_motion(obs)
                decisions.append({"tick": tick, "request": request})
                proc.stdin.write(json.dumps(request, allow_nan=False) + "\n")
                proc.stdin.flush()
            proc.stdin.close()
            code = proc.wait()
        except BaseException:
            proc.kill()
            raise
        finally:
            save(output / "decisions.json", decisions)
    if code or not ended or not capture.is_file() or not decisions:
        raise RuntimeError(f"incomplete native run, see {output}/stderr.log")
    if hold_from_tick is not None and not hold_reached:
        raise RuntimeError("flight ended before its registered branch")
    if inputs["script"] != digest(policy_path) or inputs["binary"] != digest(binary) or inputs["scenario"] != digest(scenario):
        raise RuntimeError("pilot, binary or scenario changed during flight")
    save(output / "flight.json", {
        "inputs_sha256": inputs, "decisions_sha256": digest(output / "decisions.json"),
        "capture_sha256": digest(capture), "decision_count": len(decisions),
        "hold_from_tick": hold_from_tick, "parent_decisions": str(requests_from) if requests_from else None,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("scenario", type=Path)
    parser.add_argument("new_output", type=Path)
    parser.add_argument("--hold-from-tick", type=int)
    parser.add_argument("--requests-from", type=Path)
    args = parser.parse_args()
    fly(args.binary.resolve(), args.scenario.resolve(), args.new_output,
        args.hold_from_tick, args.requests_from)


if __name__ == "__main__":
    main()
