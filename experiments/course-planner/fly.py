"""Run one airborne scenario with a frozen opt-in course policy."""
from argparse import ArgumentParser
import json
from math import atan2, isclose
from pathlib import Path

from executor import Executor, digest, features, read, write
from learner import choose


def checked_state(ex, scenario, protocol):
    reference = protocol["cohorts"]["fit"][0]
    if digest(reference["path"]) != reference["sha256"]:
        raise ValueError("frozen reference scenario changed")
    flight, example = read(scenario), read(reference["path"])
    if any(flight[key] != example[key] for key in ("world", "vehicle", "mission", "sim")):
        raise ValueError("requires the frozen flat world, vehicle, mission and clocks")
    state = json.loads(ex.episode(scenario, False).physical_json())
    v = state["velocity_mps"]
    if v["y"] >= 0 or not isclose(state["attitude_rad"], atan2(-v["x"], -v["y"]), abs_tol=1e-8):
        raise ValueError("requires an airborne descending retrograde start")
    if state["touchdown_clearance_m"] <= 0 or state["angular_rate_radps"] != 0:
        raise ValueError("requires positive clearance and zero initial angular rate")
    return state


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("policy", "protocol", "runtime", "scenario", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    policy, protocol = read(args.policy), read(args.protocol)
    if digest(args.protocol) != policy["protocol_sha256"] or digest(args.runtime) != policy["runtime_sha256"]:
        raise ValueError("policy expects a different protocol or native build")
    source = Path(__file__).resolve().parent
    recorded = {Path(path).name: sha for path, sha in protocol["inputs"].items()}
    if any(digest(source / name) != recorded[name] for name in ("executor.py", "learner.py")):
        raise ValueError("policy expects a different executor or learner")
    ex = Executor(args.runtime)
    if ex.identity["source_files"] != protocol["source_files"]:
        raise ValueError("protocol expects a different native source")
    state = checked_state(ex, args.scenario, protocol)
    x = features(state)
    action = choose(policy["models"]["learned"], x, policy["threshold"])
    args.output.mkdir(parents=True, exist_ok=False)
    decision = args.output / "decision.json"
    direct = ex.direct(args.scenario)
    outcome = ex.resolve(args.scenario, action, state, direct)
    write(decision, dict(features=x, action=action, outcome=outcome))
    bindings = [args.policy, args.protocol, decision, Path(__file__),
                source / "executor.py", source / "learner.py"]
    proof = ex.capture(args.scenario, action, outcome, bindings, args.output / "flight.tar.gz")
    write(args.output / "proof.json", proof)
    print(json.dumps(dict(action=action, applied=outcome["applied"], proof=proof), indent=2))


if __name__ == "__main__":
    main()
