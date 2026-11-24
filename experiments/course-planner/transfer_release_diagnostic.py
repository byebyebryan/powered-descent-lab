"""Complete the three-by-two continuation table on each development anchor."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import mean

from executor import digest, native_module, read, write
from landing_objective import cost_kg
from transfer_evidence import seal
from transfer_update_study import (
    ANCHORS,
    Guidance,
    MENU,
    inputs,
    measure,
    scenario_path,
)


def fly_choice(job):
    root, distance, preparation, choice = job
    dest = root / "release-diagnostic"
    declaration = read(dest / "declaration.json")
    tick = declaration["release_ticks"][str(distance)]
    model = Guidance(
        "fixed", distance, fixed=choice, prepare=preparation, release_tick=tick
    )
    trial = dest / f"{distance}-{preparation}-{choice}.json"
    write(
        trial,
        dict(distance=distance, initial=preparation, release=tick, remainder=choice),
    )
    files = [
        *inputs(root, distance, False, "intact"),
        str(trial),
        str(dest / "declaration.json"),
        str(root / "qualification.json"),
        str(Path(__file__).resolve()),
    ]
    runtime = native_module(root / "pd_coast_native.so")
    archive = dest / (trial.stem + ".tar.gz")
    sealed = seal(
        runtime,
        read(scenario_path(root, distance)),
        model,
        archive,
        intact=declaration["intact"],
        input_files=files,
    )
    out = measure(sealed["outcome"], model.trace)
    return dict(
        distance=distance,
        preparation=preparation,
        choice=choice,
        physical=out["physical"],
        mission=out["mission"],
        cost=cost_kg(out),
        archive=archive.name,
        commands_sha256=out["commands_sha256"],
        archive_sha256=digest(archive),
        neutral_replays=sealed["proof"]["neutral_replay_passes"],
    )


def main(root):
    dest = root / "release-diagnostic"
    dest.mkdir()
    q = read(root / "qualification.json")
    release = {d: q["preparations"][str(d)]["tick"] for d in ANCHORS}
    write(
        dest / "declaration.json",
        dict(
            scope="exploratory development only after the main comparison",
            objective="compare best per-history fixed continuation with best common fixed continuation per distance, equal weights on low and high preparations, shared costs on complete landings",
            distances=ANCHORS,
            release_ticks=release,
            preparations=[0.75, 1.25],
            choices=MENU,
            intact=q["use_intact"],
            qualification=digest(root / "qualification.json"),
            main_result=digest(root / "summary.json"),
            script=digest(Path(__file__)),
        ),
    )
    with ProcessPoolExecutor(6) as pool:
        rows = list(
            pool.map(
                fly_choice,
                [
                    (root, d, p, c)
                    for d in ANCHORS
                    if release[d] is not None
                    for p in (0.75, 1.25)
                    for c in MENU
                ],
            )
        )
    results = {}
    for d in ANCHORS:
        cells = {
            (r["preparation"], r["choice"]): r["cost"]
            for r in rows
            if r["distance"] == d
        }
        if not cells or None in cells.values():
            results[d] = dict(complete_cost_table=False)
            continue
        by_history = {p: min(MENU, key=lambda c: cells[p, c]) for p in (0.75, 1.25)}
        common = min(MENU, key=lambda c: mean(cells[p, c] for p in by_history))
        value = mean(cells[p, common] - cells[p, c] for p, c in by_history.items())
        results[d] = dict(
            common_choice=common,
            history_choices=by_history,
            advantage_kg_equivalent=value,
        )
    write(dest / "result.json", dict(rows=rows, results=results))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    main(parser.parse_args().root.resolve())
