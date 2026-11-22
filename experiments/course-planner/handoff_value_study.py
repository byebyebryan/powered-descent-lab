"""Train and evaluate PPO using final physical flight outcomes over fixed Poly."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
from pathlib import Path
from random import Random
from statistics import mean
import sys

import torch

from executor import Executor, HORIZON, digest, read, write
from landing_objective import GATE_MARGINS, METRICS, REWARD_SPEC, comparison, cost_kg, material_win, reward
from seq_env import LIMIT, PLANNER_TICKS, drive, seal
from seq_metrics import first_instruction
from seq_policy import SEQUENTIAL_ACTIONS as ACTIONS, SEQUENTIAL_FEATURES, SETTINGS, SequentialPPO, SequentialPolicy
from seq_study import init_worker, parity_check, scheduled
from study import bindings, freeze_inputs, observe, pool_executor

FAMILIES = {
    "clean-moderate": ((410, 625), (90, 125), (20, 42), (.93, 1.16)),
    "lateral-preparation": ((435, 625), (140, 172), (23, 40), (.69, .87)),
    "short-steep": ((330, 455), (135, 168), (39, 56), (.70, .93)),
    "high-lateral": ((460, 640), (172, 193), (30, 48), (.68, .89)),
}
SHIFTED = {
    "lower-clearance": ((275, 327), (135, 171), (40, 55), (.72, .92)),
    "faster-steep": ((460, 630), (194, 205), (32, 48), (.72, .90)),
    "far-undershoot": ((440, 650), (110, 162), (23, 48), (1.18, 1.38)),
}
COHORTS = {
    "development": (8_103_057, 6, tuple(FAMILIES)),
    "train": (8_814_251, 48, tuple(FAMILIES)),
    "independent": (8_517_613, 4, tuple(FAMILIES)),
    "transfer": (8_639_737, 6, tuple(SHIFTED)),
}
LEADS = (240, 360, 480)
PHASES = {"early": -240, "near": -60, "late": 60}
SEEDS = (419, 773, 947)
MODES = ("sequential", "single")
BATCH = 16
PRIMARY = f"sequential-{SEEDS[0]}"
LEARNED = tuple(f"{mode}-{seed}" for mode in MODES for seed in SEEDS)
BASELINES = ("direct", "fixed")
# Start-of-flight schedules are development probes and a comparison baseline.
SCHEDULES = tuple((action, ticks, 0) for ticks in (0, 2, 4) for action in ACTIONS[1:]) + (
    ("lateral", 0, 2), ("combined", 0, 2),
)


def check_distribution():
    for name, shift in SHIFTED.items():
        if any(all(max(a[0], b[0]) < min(a[1], b[1]) for a,b in zip(shift,span,strict=True))
               for span in FAMILIES.values()):
            raise ValueError(f"{name} is inside the training range")


def declare(out, ex, template, parity):
    check_distribution()
    source = Path(__file__).resolve().parent
    modules = ("handoff_value_study.py", "landing_objective.py", "seq_env.py", "seq_policy.py", "seq_metrics.py",
               "seq_study.py", "study.py", "executor.py", "learner.py", "rl_policy.py", "rl_study.py", "rl_analysis.py")
    cells = freeze_inputs(out, template, splits=COHORTS, regimes=FAMILIES | SHIFTED, coast_lead_ticks=LEADS)
    n_train = 2 * len(cells["train"])
    n_eval = len(PHASES) * (len(cells["independent"]) + len(cells["transfer"]))
    protocol = dict(
        schema="poly-handoff-value-ppo-v1",
        hypothesis="Sequential PPO can learn favorable handoff states from safe touchdown and absolute physical cost.",
        sources=bindings([*(source/name for name in modules), ex.runtime, template, parity]),
        native_sources=ex.identity["source_files"], python=sys.version.split()[0], torch=torch.__version__,
        reward=REWARD_SPEC, rollout_settings=SETTINGS, actions=ACTIONS, features=SEQUENTIAL_FEATURES,
        base_clock_hz=120, planner_interval_ticks=PLANNER_TICKS, max_applied_corrections=1,
        coast_lead_ticks=LEADS, phase_ticks_relative_to_nominal_anchor=PHASES, family_ranges=FAMILIES | SHIFTED,
        cohorts=cells, splits=COHORTS, seeds=SEEDS, primary=PRIMARY, fixed_schedules=SCHEDULES,
        training="same physical arcs, two balanced offsets per arc per seed in both modes, identical PPO architecture "
                 "and episode/update budget; single masks wait and commits immediately after one resolved request",
        ranking="highest mean development terminal reward over the common arc/phase set, ties in declaration order",
        screening=dict(minimum_arcs_with_useful_request=6, minimum_request_families=2,
                       minimum_arcs_with_useful_timing=3, minimum_timing_families=2,
                       minimum_arcs_with_near_best_direct=3,
                       unit="unique development arc grouped across offset variants"),
        margins=GATE_MARGINS,
        evaluation="paired at matched original and exposure; grouped by arc, family, phase; untouched shifted families",
        verdict="no losses and physical margins against each baseline in each shifted family; learned timing evidence "
                "reported separately",
        budget=dict(native_work_per_session=LIMIT, physical_horizon_ticks=HORIZON,
                    dev_flights=len(cells["development"])*len(PHASES)*len(SCHEDULES),
                    train_flights_per_seed_and_mode=n_train, training_flights=n_train*len(LEARNED),
                    optimization_batches_per_seed_and_mode=n_train//BATCH,
                    sealed_test_flights=n_eval*(len(LEARNED)+len(BASELINES)), neutral_replays_per_seal=3),
    )
    write(out/"protocol.json",protocol)
    return protocol


def offset_for(cell, phase):
    tick = cell["coast_lead_ticks"] + PHASES[phase]
    if tick < 0 or tick % PLANNER_TICKS:
        raise ValueError("unaligned planner exposure")
    return tick


def physical_anchor(ex, cell):
    path, initial = observe(ex, cell)
    ep = ex.episode(path, False)
    at = json.loads(ep.sequential_start(cell["coast_lead_ticks"], LIMIT))["observation"]
    for key in ("position_m","velocity_mps"):
        for axis in ("x","y"):
            if abs(at[key][axis] - cell["nominal_anchor"][key][axis]) > 1e-8:
                raise ValueError(f"native coast missed the nominal anchor for {cell['origin']}")
    if initial["attitude_rad"] != at["attitude_rad"] or initial["fuel_kg"] != at["fuel_kg"]:
        raise ValueError("attitude or fuel changed during the unpowered lead-in")


def screen_worker(job):
    runtime,cell = job
    ex = pool_executor(runtime)
    physical_anchor(ex,cell)
    phases = {}
    for phase in PHASES:
        offset = offset_for(cell,phase)
        flights = []
        for recipe in SCHEDULES:
            outcome,steps = drive(ex,cell,offset,scheduled(*recipe))
            flights.append(dict(outcome=outcome,steps=steps))
        phases[phase] = flights
    return dict(origin=cell["origin"],family=cell["family"],phases=phases)


def screen(out, ex, pool, protocol, parity):
    old = parity_check(ex,parity)
    print(f"{len(old)} retained first-decision parity comparisons passed",flush=True)
    cells = protocol["cohorts"]["development"]
    rows = list(pool.map(screen_worker, ((ex.runtime,cell) for cell in cells)))
    useful_request, useful_timing, clean = {}, {}, set()
    evaluations = [[] for recipe in SCHEDULES]
    for row in rows:
        ident, family = row["origin"], row["family"]
        for phase,flights in row["phases"].items():
            outcomes = [f["outcome"] for f in flights]
            direct = outcomes[0]
            best_now = max(outcomes[:4],key=reward)
            for scores,terminal in zip(evaluations,outcomes,strict=True):
                scores.append(reward(terminal))
            for recipe,terminal in zip(SCHEDULES,outcomes,strict=True):
                if terminal["applied"] and material_win(terminal,direct):
                    useful_request[ident] = family
                if (recipe[1] or recipe[2]) and material_win(terminal,best_now):
                    useful_timing[ident] = family
            if (direct["landed"] and direct["overshoot_edge_m"] <= 25.
                    and not any(material_win(candidate,direct) for candidate in outcomes)):
                clean.add(ident)
    means = [mean(x) for x in evaluations]
    fixed = max(range(len(means)),key=means.__getitem__)
    counts = dict(useful_request_arcs=len(useful_request),request_families=sorted(set(useful_request.values())),
                  useful_timing_arcs=len(useful_timing),timing_families=sorted(set(useful_timing.values())),
                  near_best_direct_arcs=len(clean))
    released = counts["useful_request_arcs"] >= 6 and len(counts["request_families"]) >= 2 and (
        counts["useful_timing_arcs"] >= 3 and len(counts["timing_families"]) >= 2 and len(clean) >= 3
    )
    details = dict(released=released, counts=counts, fixed_schedule_index=fixed, fixed_schedule=SCHEDULES[fixed],
                   mean_schedule_rewards=means, request_origins=useful_request, timing_origins=useful_timing,
                   direct_origins=sorted(clean), retained_parity=old, development_rows=rows)
    path = out/"capability.json"
    write(path,details)
    print(f"Development screen {'passed' if released else 'held'}: {counts}; fixed baseline {SCHEDULES[fixed]}",flush=True)
    return dict(released=released,counts=counts,fixed_schedule=SCHEDULES[fixed],sha256=digest(path)), fixed


def choose(mode, weights, rng=None):
    actor = SequentialPolicy.restored(weights)
    first = True

    def decision(_state, features, mask):
        nonlocal first
        if mode == "single" and not first:
            return ACTIONS.index("direct"),0.,0.
        first = False
        return actor.act(features,mask,rng)

    return decision


def sample(job):
    runtime,cell,phase,mode,weights,seed = job
    ex = pool_executor(runtime)
    offset = offset_for(cell,phase)
    policy = choose(mode,weights,torch.Generator().manual_seed(seed))
    outcome,steps = drive(ex,cell,offset,policy,single_decision_baseline=mode=="single")
    if mode == "single" and (steps[0]["eligible"][0] or
            (len(steps) > 1 and (len(steps) != 2 or not steps[0]["applied"] or steps[1]["action"] != "direct"))):
        raise ValueError("one-decision arm took an extra learned decision")
    # After an accepted request, the one-decision comparator's final commit is forced.
    learned = steps[:1] if mode=="single" else steps
    return dict(origin=cell["origin"],phase=phase,offset=offset,outcome=outcome,
                reward=reward(outcome),steps=learned,complete_trace=steps)


def train(out,ex,pool,cells):
    agents = {(mode,seed):SequentialPPO(seed) for mode in MODES for seed in SEEDS}
    groups = defaultdict(list)
    for cell in cells:
        groups[cell["family"]].append(cell)
    shuffle = Random(8_667_247)
    for members in groups.values():
        shuffle.shuffle(members)
    shuffled = [cell for layer in zip(*groups.values(),strict=True) for cell in layer]
    phases = list(PHASES)
    slots = [(cell,phases[(k+i)%len(phases)]) for k in (0,1) for i,cell in enumerate(shuffled)]
    n = len(slots)
    assert n % BATCH == 0
    trace_dir = out/"rollouts"
    trace_dir.mkdir()
    histories = defaultdict(list)
    for start in range(0,n,BATCH):
        batch = slots[start:start+BATCH]
        jobs = []
        for (mode,seed),agent in agents.items():
            weights = agent.model.weights()
            jobs.extend((ex.runtime,cell,phase,mode,weights,seed*1_000_003+start+j)
                        for j,(cell,phase) in enumerate(batch))
        result = iter(pool.map(sample,jobs))
        for (mode,seed),agent in agents.items():
            flights = [next(result) for _ in batch]
            expected = [(c["origin"], p) for c,p in batch]
            if [(f["origin"],f["phase"]) for f in flights] != expected:
                raise ValueError("rollout result differs from the assigned training slot")
            update = agent.update(flights)
            name = f"{mode}-{seed}"
            histories[name].append(dict(batch=start//BATCH,update=update,reward=mean(f["reward"] for f in flights)))
            write(trace_dir/f"{name}-batch-{start//BATCH:03d}.json",flights)
        if (start+BATCH)%64 == 0:
            print(f"Trained {start+BATCH}/{n} episodes per seed and planning mode",flush=True)
    path = out/"policies.json"
    write(path,dict(protocol_sha256=digest(out/"protocol.json"),capability_sha256=digest(out/"capability.json"),
                    weights={f"{m}-{s}":agent.model.weights() for (m,s),agent in agents.items()},
                    histories=histories,rollouts=bindings(sorted(trace_dir.glob("*.json")))))
    return path


def eval_worker(job):
    runtime,cell,phase,checkpoint,files,destination,fixed = job
    ex = pool_executor(runtime)
    weights = read(checkpoint)["weights"]
    offset = offset_for(cell,phase)
    results = {}
    for strategy in (*BASELINES,*LEARNED):
        single = strategy.startswith("single-")

        def decision():
            if strategy == "direct":
                return scheduled("direct")
            if strategy == "fixed":
                return scheduled(*SCHEDULES[fixed])
            return choose("single" if single else "sequential",weights[strategy])

        outcome,steps = drive(ex,cell,offset,decision(),single_decision_baseline=single)
        archive = destination/f"{cell['origin']}-{phase}-{strategy}.tar.gz"
        proof = seal(ex,cell,offset,decision(),(outcome,steps),files,archive,single_decision_baseline=single)
        results[strategy] = dict(outcome=outcome,steps=steps,proof=proof)
    return dict(origin=cell["origin"],family=cell["family"],phase=phase,offset=offset,strategies=results)


def describe(rows,strategy):
    flights = [r["strategies"][strategy] for r in rows]
    outcomes = [f["outcome"] for f in flights]
    successes = [o for o in outcomes if o["landed"]]
    choices = [first_instruction(f) for f in flights]
    return dict(n=len(rows),arcs=len({r["origin"] for r in rows}),landed=len(successes),
                metrics={k:mean(o[k] for o in successes) if successes else None for k in METRICS},
                mean_cost_kg=mean(cost_kg(o) for o in successes) if successes else None,
                mean_work=mean(o["work"] for o in outcomes),
                first_instruction=Counter(x["action"] if x else "none" for x in choices),
                start_actions=Counter(f["steps"][0]["action"] for f in flights),
                waits=sum(s["action"]=="wait" for f in flights for s in f["steps"]),
                waited_flights=sum(any(s["action"]=="wait" for s in f["steps"]) for f in flights),
                applied_corrections=sum(bool(o["applied"]) for o in outcomes),
                identical_direct_flights=sum(o["commands_sha256"]==r["strategies"]["direct"]["outcome"]["commands_sha256"]
                                             for r,o in zip(rows,outcomes,strict=True)))


def timing_overlap(rows,strategy):
    by_arc = defaultdict(list)
    waits_with_benefit, delayed_corrections_with_benefit = set(), set()
    for row in rows:
        flight = row["strategies"][strategy]
        instruction = first_instruction(flight)
        by_arc[row["origin"]].append((row["offset"],instruction))
        if material_win(flight["outcome"],row["strategies"]["direct"]["outcome"]):
            if instruction and instruction["tick"] > row["offset"]:
                waits_with_benefit.add(row["origin"])
            if any(step["applied"] and step["tick"] > row["offset"] for step in flight["steps"]):
                delayed_corrections_with_benefit.add(row["origin"])
    overlaps, matches = set(), set()
    for ident, starts in by_arc.items():
        starts.sort(key=lambda pair:pair[0])
        for i,(_,early) in enumerate(starts):
            if early is None:
                continue
            for late_tick,late in starts[i+1:]:
                if early["tick"] >= late_tick:
                    overlaps.add(ident)
                    if late and (early["tick"],early["action"]) == (late["tick"],late["action"]):
                        matches.add(ident)
    return dict(arcs_with_shared_observation_window=len(overlaps),arcs_with_matching_instruction=len(matches),
                arcs_with_material_benefit_after_wait=len(waits_with_benefit),
                arcs_with_material_benefit_after_delayed_correction=len(delayed_corrections_with_benefit))


def evaluate(out,ex,pool,protocol,checkpoint,fixed):
    locked = read(checkpoint)
    if (locked["protocol_sha256"] != digest(out/"protocol.json")
            or locked["capability_sha256"] != digest(out/"capability.json")):
        raise ValueError("checkpoint does not bind the frozen protocol and capability decision")
    files = [out/"protocol.json",out/"capability.json",checkpoint]
    hashes = bindings(files)
    keys = (*BASELINES,*LEARNED)
    all_results = {}
    for name in ("independent","transfer"):
        cells = protocol["cohorts"][name]
        destination = out/f"{name}-captures"
        destination.mkdir()
        rows = list(pool.map(eval_worker,((ex.runtime,c,p,checkpoint,files,destination,fixed) for c in cells for p in PHASES)))
        if bindings(files) != hashes:
            raise ValueError("frozen comparison inputs drifted")
        source = out/f"{name}-outcomes.json"
        write(source,dict(rows=rows,bindings=hashes))
        groups = {"all": rows}
        for group,field in (("family","family"),("phase","phase")):
            for key in dict.fromkeys(r[field] for r in rows):
                groups[f"{group}:{key}"] = [r for r in rows if r[field]==key]
        comparisons = {}
        for group,entries in groups.items():
            comparisons[group] = dict(strategies={k:describe(entries,k) for k in keys}, paired={
                f"sequential-{seed}":{b:comparison(entries,f"sequential-{seed}",b)
                                      for b in (*BASELINES,f"single-{seed}")}
                for seed in SEEDS
            })
        all_results[name] = dict(arcs=len(cells),offsets=len(rows),capture_count=len(rows)*len(keys),
                                 table_sha256=digest(source),groups=comparisons,
                                 timing={s:timing_overlap(rows,s) for s in LEARNED if s.startswith("sequential-")})
        print(f"Completed {name}: {len(cells)} arcs, {len(rows)} live observation starts",flush=True)
    return all_results


def transfer_verdict(evaluation):
    groups = evaluation["groups"]
    failed = {}
    for seed in SEEDS:
        mode = f"sequential-{seed}"
        failed[mode] = [(family,baseline) for family in SHIFTED
                        for baseline,pair in groups[f"family:{family}"]["paired"][mode].items()
                        if not pair["within_margins"]]
    return dict(primary=PRIMARY, primary_within_margins=not failed[PRIMARY],
                comparable_seeds=[mode for mode,failures in failed.items() if not failures],
                failed_family_baselines=failed)


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("output","runtime","template","parity"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    parser.add_argument("--workers",type=int,default=8)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("flight replay assertions must be enabled")
    init_worker()
    out = args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    ex = Executor(args.runtime)
    template,parity = (p.resolve(strict=True) for p in (args.template,args.parity))
    protocol = declare(out,ex,template,parity)
    with ProcessPoolExecutor(max_workers=args.workers,mp_context=get_context("spawn"),initializer=init_worker) as pool:
        gate,fixed = screen(out,ex,pool,protocol,parity)
        result = dict(gate=gate,heldout_opened=False,status="development-screen-held")
        if gate["released"]:
            checkpoint = train(out,ex,pool,protocol["cohorts"]["train"])
            if bindings(map(Path,protocol["sources"])) != protocol["sources"]:
                raise ValueError("frozen source changed while training")
            print("Both PPO modes frozen before independent or shifted evaluation",flush=True)
            evaluations = evaluate(out,ex,pool,protocol,checkpoint,fixed)
            result.update(heldout_opened=True,status="evaluated",primary=PRIMARY,
                          checkpoint_sha256=digest(checkpoint),evaluations=evaluations,
                          transfer_verdict=transfer_verdict(evaluations["transfer"]))
    if bindings(map(Path,protocol["sources"])) != protocol["sources"]:
        raise ValueError("frozen source changed during the study")
    write(out/"result.json",result)


if __name__ == "__main__":
    main()
