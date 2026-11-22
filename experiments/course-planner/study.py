"""Declare and run the opt-in flat-airborne course-planner pilot."""
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
import json
import math
from multiprocessing import get_context
from pathlib import Path
from random import Random
from statistics import mean

from executor import BANK, CALL_LIMIT, HORIZON, MAX_PREVIEWS, Executor, digest, features, read, write
from learner import ACTIONS, FEATURES, choose, fit, material, safe, utility

REGIMES = {
    "fast-steeper": ((455, 625), (135, 166), (26, 44), (.70, .86)),
    "steep-tighter": ((530, 600), (140, 160), (46, 54), (.67, .72)),
    "moderate-control": ((380, 560), (88, 118), (14, 30), (.85, 1.10)),
    "shifted-long-range": ((520, 650), (150, 170), (38, 46), (.90, .99)),
}
FAMILIES = tuple(REGIMES)
SPLITS = {
    "fit": (597_032, 24, FAMILIES[:3]),
    "calibration": (889_345, 8, FAMILIES[:3]),
    "heldout": (212_975, 12, FAMILIES),
}
THRESHOLDS = (0., .1, .2)
MIN_HEADROOM = .05
MIN_ADVANTAGE = .05
SHALLOW_MARGIN = .02
HARD_MINIMUM = 2
STRATEGIES = ("direct", "fixed", "shallow", "learned")


def bindings(paths):
    return {str(p.resolve(strict=True)): digest(p) for p in paths}


def freeze_inputs(out, template, *, splits=SPLITS, regimes=REGIMES, coast_lead_ticks=0):
    leads = (coast_lead_ticks,) if type(coast_lead_ticks) is int else tuple(coast_lead_ticks)
    if not leads or any(type(tick) is not int or tick < 0 for tick in leads):
        raise ValueError("coast leads must be nonnegative physics-step counts")
    prototype = read(template)
    prototype["sim"] = dict(physics_hz=120, controller_hz=60, sample_hz=120, max_time_s=90.)
    prototype["world"]["terrain"]["points_m"] = [{"x": x, "y": 0.} for x in (-4000., 4000.)]
    ground = prototype["world"]["landing_pads"]
    if len(ground) != 1 or ground[0]["surface_y_m"] != 0:
        raise ValueError("requires the reference one-pad flat scenario")
    (pad,) = ground
    gravity = prototype["world"]["gravity_mps2"]
    base = prototype["vehicle"]["geometry"]["touchdown_base_offset_m"]
    seen = set()
    inputs = out / "inputs"
    inputs.mkdir()
    cohorts = {}
    for name, (seed, count, families) in splits.items():
        rng = Random(seed)
        lead_rng = Random(seed ^ 728_431)
        cells = []
        for family in families:
            axes = []
            for low, high in regimes[family]:
                axis = [low + (high - low) * (i + rng.random()) / count for i in range(count)]
                rng.shuffle(axis)
                axes.append(axis)
            signs = [-1, 1] * (count // 2)
            rng.shuffle(signs)
            for i, (height, speed, sink, ratio, sign) in enumerate(zip(*axes, signs, strict=True), 1):
                time = 2 * (height - base) / (sink + math.sqrt(sink * sink + 2 * gravity * (height - base)))
                vx = sign * speed
                dx = -vx * time * ratio
                physical = (height, abs(dx), speed, sink)
                if physical in seen:
                    raise ValueError("duplicate or mirrored physical origin")
                seen.add(physical)
                origin = f"{name}-{family}-{i:02d}"
                path = inputs / f"{origin}.json"
                scenario = deepcopy(prototype)
                scenario.update(
                    id=origin, name=origin, seed=seed + len(cells),
                    description="Flat airborne course-planner pilot from a retrograde entry",
                    metadata=dict(family=family, cohort=name),
                    initial_state=dict(position_m=dict(x=pad["center_x_m"] + dx, y=height),
                                       velocity_mps=dict(x=vx, y=-sink), attitude_rad=math.atan2(-vx, sink),
                                       angular_rate_radps=0.),
                )
                n = lead_rng.choice(leads)
                lead_binding = {}
                if n:
                    # Invert the native semi-implicit coast integrator to put
                    # the start earlier on the same translational arc.
                    state = scenario["initial_state"]
                    lead_binding = dict(coast_lead_ticks=n, nominal_anchor=deepcopy(state))
                    dt = 1 / 120
                    lead = n * dt
                    vy = state["velocity_mps"]["y"] + gravity * lead
                    state["position_m"]["x"] -= vx * lead
                    state["position_m"]["y"] += -vy * lead + gravity * dt**2 * n * (n+1)/2
                    state["velocity_mps"]["y"] = vy
                    state["attitude_rad"] = math.atan2(-vx, -vy)
                    scenario["metadata"]["coast_lead_ticks"] = str(n)
                write(path, scenario)
                cells.append(dict(origin=origin, family=family, direction=sign, path=str(path),
                                  sha256=digest(path), **lead_binding))
        cohorts[name] = cells
    return cohorts


def declare(out, template, ex):
    source = Path(__file__).resolve().parent
    cohorts = freeze_inputs(out, template)
    n = sum(len(cells) for cells in cohorts.values())
    budget = dict(origins=n, direct_previews=n, catalogs=3*n, endpoint_previews=3*n*MAX_PREVIEWS,
                  native_work_per_call=CALL_LIMIT, hard_end_steps=HORIZON,
                  sealed_paths=4*len(cohorts["heldout"]), replay_passes_per_path=3)
    protocol = dict(
        schema="flat-airborne-course-planner-study-v1", source_files=ex.identity["source_files"],
        inputs=bindings([*(source / name for name in ("study.py", "executor.py", "learner.py")), template, ex.runtime]),
        actions=ACTIONS, features=FEATURES, bank=BANK, generator=SPLITS, families=REGIMES, cohorts=cohorts,
        budget=budget, max_depth=2, thresholds=THRESHOLDS,
        gates=dict(fit_oracle_gap=MIN_HEADROOM, mean_advantage_over_direct_and_fixed=MIN_ADVANTAGE,
                   shallow_noninferiority=SHALLOW_MARGIN, minimum_material_per_hard_family=HARD_MINIMUM,
                   hard_families=FAMILIES[:2], maximum_quality_losses=0),
        uncertainty=dict(method="paired within-family percentile bootstrap", draws=1000, seed=176891),
    )
    write(out / "protocol.json", protocol)
    return protocol


def observe(ex, cell):
    path = Path(cell["path"])
    if digest(path) != cell["sha256"]:
        raise ValueError(f"declared origin changed at {path}")
    return path, json.loads(ex.episode(path, False).physical_json())


def map_origin(job):
    runtime, cell = job
    ex = pool_executor(runtime)
    path, state = observe(ex, cell)
    direct = ex.direct(path)
    outcomes = {a: ex.resolve(path, a, state, direct) for a in ACTIONS}
    return dict(origin=cell["origin"], family=cell["family"], features=features(state), outcomes=outcomes)


_worker_runtime = None


def pool_executor(runtime):
    global _worker_runtime
    if _worker_runtime is None:
        _worker_runtime = Executor(runtime)
    if _worker_runtime.runtime != Path(runtime):
        raise ValueError("a worker cannot change native runtime identity")
    return _worker_runtime


def mapped_work(rows):
    corrections = [row["outcomes"][a] for row in rows for a in ACTIONS if a != "direct"]
    return dict(
        direct_previews=len(rows), catalogs=len(corrections),
        endpoint_previews=sum(a["preview_count"] for a in corrections),
        charged_work=sum(row["outcomes"]["direct"]["branch_work"] for row in rows)
        + sum(a["catalog_work"] + a["preview_work"] for a in corrections),
    )


def map_split(pool, runtime, out, name, cells):
    rows = list(pool.map(map_origin, ((runtime, cell) for cell in cells)))
    work = mapped_work(rows)
    if work["endpoint_previews"] > len(cells)*3*MAX_PREVIEWS:
        raise ValueError("preview budget exceeded")
    write(out / f"{name}-outcomes.json", dict(rows=rows, work=work))
    print(f"{name}: {len(rows)} origins, {work['endpoint_previews']} endpoint previews", flush=True)
    return rows


def predictions(models, x, threshold):
    return dict(direct="direct", fixed=choose(models["fixed"], x), shallow=choose(models["shallow"], x),
                learned=choose(models["learned"], x, threshold))


def summarize(rows, actions):
    pairs = list(zip(rows, actions, strict=True))
    trials = [row["outcomes"][action] for row, action in pairs]
    shared = [(row["outcomes"]["direct"], row["outcomes"][a]) for row, a in pairs
              if row["outcomes"]["direct"]["landed"] and row["outcomes"][a]["landed"]]
    deltas = {key: mean(d[key] - a[key] for d, a in shared) if shared else None
              for key in ("fuel_kg", "overshoot_edge_m", "reverse_travel_m")}
    return dict(origins=len(rows), landed=sum(a["landed"] for a in trials), shared_landings=len(shared),
                actions=dict(Counter(actions)), applied=sum(a["applied"] for a in trials),
                failed_requests=sum(a != "direct" and not row["outcomes"][a]["applied"] for row, a in pairs),
                material=sum(material(row, a) for row, a in pairs),
                quality_losses=sum(not safe(row, a) for row, a in pairs),
                lost_landings=sum(row["outcomes"]["direct"]["landed"] and not row["outcomes"][a]["landed"]
                                  for row, a in pairs),
                mean_utility=mean(utility(row, a) for row, a in pairs), mean_savings=deltas,
                mean_decision_and_flight_work=mean(a["work"] for a in trials))


def compare(rows, selected):
    groups = {"all": list(range(len(rows)))}
    for family in FAMILIES:
        indexes = [i for i, row in enumerate(rows) if row["family"] == family]
        if indexes:
            groups[family] = indexes
    return {family: {strategy: summarize([rows[i] for i in indexes], [selected[i][strategy] for i in indexes])
                     for strategy in STRATEGIES} for family, indexes in groups.items()}


def release_checks(comparison):
    whole = comparison["all"]
    learned = whole["learned"]
    return dict(
        no_quality_losses=learned["quality_losses"] == 0,
        advantage_over_direct=learned["mean_utility"] >= whole["direct"]["mean_utility"] + MIN_ADVANTAGE,
        advantage_over_fixed=learned["mean_utility"] >= whole["fixed"]["mean_utility"] + MIN_ADVANTAGE,
        noninferior_to_shallow=learned["mean_utility"] >= whole["shallow"]["mean_utility"] - SHALLOW_MARGIN,
        hard_family_benefits=all(comparison[f]["learned"]["material"] >= HARD_MINIMUM for f in FAMILIES[:2]),
    )


def headroom(rows):
    fixed_means = {a: mean(utility(row, a) for row in rows) for a in ACTIONS
                   if all(safe(row, a) for row in rows)}
    best = max(fixed_means, key=fixed_means.get)
    oracle = mean(max(utility(row, a) for a in ACTIONS if safe(row, a)) for row in rows)
    return dict(fixed_means=fixed_means, action=best, oracle_mean=oracle, gap=oracle - fixed_means[best])


def intervals(rows, selected):
    rng = Random(176891)
    groups = [[i for i, row in enumerate(rows) if row["family"] == f] for f in FAMILIES]
    contrasts = {s: [utility(row, keys["learned"]) - utility(row, keys[s])
                     for row, keys in zip(rows, selected, strict=True)] for s in STRATEGIES[:-1]}
    draws = {s: [] for s in contrasts}
    for _ in range(1000):
        indices = [i for group in groups for i in rng.choices(group, k=len(group))]
        for strategy, contrasts_for_strategy in contrasts.items():
            draws[strategy].append(mean(contrasts_for_strategy[i] for i in indices))
    return {s: [sorted(values)[i] for i in (24, 974)] for s, values in draws.items()}


def seal_origin(job):
    runtime, cell, row, frozen, files, out = job
    ex = pool_executor(runtime)
    path, state = observe(ex, cell)
    policy = read(files[1])
    x = features(state)
    selected = predictions(policy["models"], x, policy["threshold"])
    if row["features"] != x or frozen != selected:
        raise ValueError("held-out choice differed on reconstruction")
    proofs = {}
    for action in ACTIONS:
        strategies = [s for s in STRATEGIES if selected[s] == action]
        if strategies:
            outcome = row["outcomes"][action]
            archive = out / f"{cell['origin']}-{action}.tar.gz"
            proofs[action] = dict(ex.capture(path, action, outcome, files, archive), strategies=strategies,
                                  planner_reconstruction=True)
    return dict(origin=cell["origin"], proofs=proofs)


def run(out, runtime, template, workers):
    ex = Executor(runtime)
    protocol = declare(out, template, ex)
    cohorts = protocol["cohorts"]
    protocol_path = out / "protocol.json"
    protocol_hash = digest(protocol_path)
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        fit_rows = map_split(pool, runtime, out, "fit", cohorts["fit"])
        fit_headroom = headroom(fit_rows)
        if fit_headroom["gap"] < MIN_HEADROOM:
            return dict(status="fit-headroom-gate-failed", fit_headroom=fit_headroom, heldout_opened=False)
        models = {s: fit(fit_rows, depth) for s, depth in (("fixed", 0), ("shallow", 1), ("learned", 2))}
        cal_rows = map_split(pool, runtime, out, "calibration", cohorts["calibration"])
        calibrations = []
        for threshold in THRESHOLDS:
            selected = [predictions(models, r["features"], threshold) for r in cal_rows]
            comparison = compare(cal_rows, selected)
            calibrations.append(dict(threshold=threshold, comparison=comparison, checks=release_checks(comparison)))
        eligible = [c for c in calibrations if all(c["checks"].values())]
        file = out / "calibration.json"
        write(file, dict(models=models, candidates=calibrations, fit_headroom=fit_headroom,
                         fit_sha256=digest(out/"fit-outcomes.json"), calibration_sha256=digest(out/"calibration-outcomes.json"),
                         protocol_sha256=protocol_hash))
        if not eligible:
            return dict(status="calibration-gate-failed", fit_headroom=fit_headroom,
                        calibration=str(file), heldout_opened=False)
        chosen = max(eligible, key=lambda c: (c["comparison"]["all"]["learned"]["mean_utility"], c["threshold"]))
        policy = out / "policy.json"
        write(policy, dict(models=models, threshold=chosen["threshold"], protocol_sha256=protocol_hash,
                           calibration_sha256=digest(file), runtime_sha256=digest(runtime)))
        heldout = cohorts["heldout"]
        selected = [predictions(models, features(observe(ex, cell)[1]), chosen["threshold"]) for cell in heldout]
        lock = out / "heldout-choices.json"
        write(lock, dict(policy_sha256=digest(policy), protocol_sha256=protocol_hash,
                         choices={c["origin"]: keys for c, keys in zip(heldout, selected, strict=True)}))
        rows = map_split(pool, runtime, out, "heldout", heldout)
        captures = out / "captures"
        captures.mkdir()
        seal_files = [protocol_path, policy, lock, out / "heldout-outcomes.json"]
        expected = bindings(seal_files)
        jobs = ((runtime, cell, row, keys, seal_files, captures)
                for cell, row, keys in zip(heldout, rows, selected, strict=True))
        proofs = list(pool.map(seal_origin, jobs))
        if bindings(seal_files) != expected:
            raise ValueError("confirmation inputs changed")
        sealed = sum(len(row["proofs"]) for row in proofs)
        if sealed > protocol["budget"]["sealed_paths"]:
            raise ValueError("capture budget exceeded")
        write(out / "proofs.json", dict(count=sealed, rows=proofs, bindings=expected))
        comparison = compare(rows, selected)
        checks = release_checks(comparison)
        return dict(status="heldout-passed" if all(checks.values()) else "heldout-gate-failed",
                    heldout_opened=True, fit_headroom=fit_headroom, checks=checks,
                    comparison=comparison, heldout_headroom=headroom(rows), sealed_paths=sealed,
                    paired_utility_ci95=intervals(rows, selected))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new run directory or staged source/build directory")
    parser.add_argument("--runtime", type=Path, required=True, help="native pd_coast_native.abi3.so")
    parser.add_argument("--template", type=Path, required=True, help="flat_terminal_descent.json reference fixture")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    result = run(out, args.runtime.resolve(strict=True), args.template.resolve(strict=True), args.workers)
    write(out / "result.json", result)
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()
