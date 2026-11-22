"""Reconstruct and seal all distinct flights selected during calibration."""
from argparse import ArgumentParser
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

from executor import digest, features, read, write
from learner import ACTIONS
from study import bindings, observe, pool_executor, predictions


def seal(job):
    runtime, cell, row, calibration, files, out = job
    ex = pool_executor(runtime)
    path, state = observe(ex, cell)
    x = features(state)
    if x != row["features"]:
        raise ValueError("calibration inputs differ from the outcome matrix")
    selection = {}
    for candidate in calibration["candidates"]:
        threshold = candidate["threshold"]
        for strategy, action in predictions(calibration["models"], x, threshold).items():
            label = f"learned@{threshold:g}" if strategy == "learned" else strategy
            selection.setdefault(action, set()).add(label)
    direct = ex.direct(path)
    proofs = {}
    for action in ACTIONS:
        if action in selection:
            reconstruction = ex.resolve(path, action, state, direct)
            if reconstruction != row["outcomes"][action]:
                raise ValueError(f"calibration search did not reconstruct for {cell['origin']} {action}")
            dest = out / f"{cell['origin']}-{action}.tar.gz"
            proofs[action] = dict(ex.capture(path, action, reconstruction, files, dest),
                                  strategies=sorted(selection[action]),
                                  planner_reconstruction=True, executor_reconstruction=True)
    return dict(origin=cell["origin"], proofs=proofs)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    root = args.run.resolve(strict=True)
    runtime = args.runtime.resolve(strict=True)
    protocol, calibration, outcomes = (root / file for file in
                                      ("protocol.json", "calibration.json", "calibration-outcomes.json"))
    protocol_data, calibration_data, outcome_data = map(read, (protocol, calibration, outcomes))
    if (digest(protocol) != calibration_data["protocol_sha256"]
            or digest(outcomes) != calibration_data["calibration_sha256"]
            or digest(runtime) != protocol_data["inputs"][str(runtime)]):
        raise ValueError("calibration bindings disagree")
    source = Path(__file__).resolve().parent
    for name in ("executor.py", "learner.py", "study.py"):
        original = next(path for path in protocol_data["inputs"] if Path(path).name == name)
        if digest(source / name) != protocol_data["inputs"][original]:
            raise ValueError(f"calibration reconstruction uses a different {name}")
    cells = protocol_data["cohorts"]["calibration"]
    rows = outcome_data["rows"]
    if [c["origin"] for c in cells] != [r["origin"] for r in rows]:
        raise ValueError("calibration cohort differs from the frozen protocol")
    out = root / "calibration-captures"
    out.mkdir()
    files = [protocol, calibration, outcomes, Path(__file__), *(source / name for name in
             ("executor.py", "learner.py", "study.py"))]
    expected = bindings(files)
    jobs = ((runtime, cell, row, calibration_data, files, out)
            for cell, row in zip(cells, rows, strict=True))
    with ProcessPoolExecutor(max_workers=args.workers, mp_context=get_context("spawn")) as pool:
        proofs = list(pool.map(seal, jobs))
    if bindings(files) != expected:
        raise ValueError("calibration inputs changed during proof")
    count = sum(len(row["proofs"]) for row in proofs)
    write(root / "calibration-proofs.json", dict(count=count, maximum_paths=len(cells)*len(ACTIONS),
                                               rows=proofs, bindings=expected))
    print(f"Sealed {count} distinct calibration flights across {len(cells)} starts.")


if __name__ == "__main__":
    main()
