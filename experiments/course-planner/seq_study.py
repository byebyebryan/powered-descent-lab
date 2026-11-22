"""Freeze, qualify, train, and test the live sequential PPO experiment."""
from argparse import ArgumentParser
from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
from pathlib import Path
from random import Random
from statistics import mean
import sys

import torch

from executor import Executor, HORIZON, digest, read, write
from rl_policy import Policy as OneDecisionPolicy
from rl_study import TRAIN_FAMILIES
from seq_env import LIMIT, PLANNER_TICKS, drive, legacy_features, seal
from seq_metrics import FUEL_MARGIN, GEOMETRY_MARGIN_M, comparable, material, summarize, timing
from seq_policy import SEQUENTIAL_ACTIONS as ACTIONS, SEQUENTIAL_FEATURES, SETTINGS, SequentialPPO, SequentialPolicy
from study import bindings, freeze_inputs, observe, pool_executor

SHIFT_FAMILIES = {
    "low-steep-longitudinal-error": ((360, 420), (136, 170), (43, 56), (.68, .91)),
    "fast-lateral-steep": ((480, 650), (177, 194), (31, 48), (.66, .80)),
    "far-undershoot": ((480, 680), (126, 169), (24, 52), (1.17, 1.40)),
}
FAMILIES = TRAIN_FAMILIES | SHIFT_FAMILIES
SPLITS = {
    "development": (7_704_237, 8, tuple(TRAIN_FAMILIES)),
    "train": (2_906_719, 80, tuple(TRAIN_FAMILIES)),
    "independent": (5_721_017, 4, tuple(TRAIN_FAMILIES)),
    "transfer": (9_417_832, 10, tuple(SHIFT_FAMILIES)),
}
SEEDS = (401, 733, 907)
STRATEGIES = tuple(f"ppo-{seed}" for seed in SEEDS)
BASELINES = ("direct", "one-decision-ppo", "fixed-schedule")
COAST_LEADS = (360, 480, 600)
DEV_DELAYS = (0, 2, 4, 6, 8, 10)
DEV_MODES = tuple(f"{action}-after-{waits}" if waits else action
                  for waits in DEV_DELAYS for action in ACTIONS[1:])
OFFSETS = (0, 240)
BATCH = 16
MIN_COMPETITIVE = 4
MIN_COMPETITIVE_FAMILIES = 2
MIN_HARMED = 4


def action_index(action):
    return ACTIONS.index(action)


def scheduled(action, waits=0, post_correction_waits=0):
    calls = 0

    def decide(_state, _x, mask):
        nonlocal calls
        n, calls = calls, calls + 1
        chosen = "direct"
        if n < waits or (action != "direct" and waits < n <= waits+post_correction_waits):
            chosen = "wait"
        elif n == waits and mask[action_index(action)]:
            chosen = action
        return action_index(chosen), 0., 0.

    return decide


def schedule_from_name(name, post_correction_waits=0):
    action, _, delay = name.partition("-after-")
    return scheduled(action,int(delay or 0),post_correction_waits)


def choose_flight(strategy, weights=None, prior=None, generator=None, fixed=None):
    if strategy == "direct":
        return scheduled("direct")
    if strategy == "fixed-schedule":
        return schedule_from_name(fixed)
    if strategy == "one-decision-ppo":
        model = OneDecisionPolicy.restore(prior)
        issued = False

        def old_policy(state, _x, mask):
            nonlocal issued
            old = legacy_features(state)
            action = model.decide([old])[0] if not issued and old is not None else "direct"
            issued = True
            a = action_index(action)
            return a if mask[a] else action_index("direct"), 0., 0.

        return old_policy
    model = SequentialPolicy.restored(weights)
    return lambda _state, x, mask: model.act(x,mask,generator)


def declare(out, ex, template, prior, parity):
    for name, shift in SHIFT_FAMILIES.items():
        if any(all(max(a[0], b[0]) < min(a[1], b[1]) for a,b in zip(shift,span,strict=True))
               for span in TRAIN_FAMILIES.values()):
            raise ValueError(f"shift {name} overlaps a familiar family")
    source = Path(__file__).resolve().parent
    cohorts = freeze_inputs(out,template,splits=SPLITS,regimes=FAMILIES,coast_lead_ticks=COAST_LEADS)
    train = len(cohorts["train"])*len(SEEDS)
    test = len(OFFSETS)*(len(cohorts["independent"])+len(cohorts["transfer"]))
    files = ("seq_policy.py", "seq_env.py", "seq_metrics.py", "seq_study.py", "executor.py", "learner.py",
             "rl_study.py", "rl_analysis.py", "rl_policy.py", "study.py")
    protocol = dict(
        schema="flat-airborne-sequential-ppo-upstream-v2",
        hypothesis="A policy trained on actual live decision sequences can choose when to intervene and "
                   "when to give Poly authority, with comparable shifted landing quality across initial offsets.",
        sources=bindings([*(source/name for name in files), ex.runtime, template, prior, parity]),
        native_sources=ex.identity["source_files"], python=sys.version.split()[0], torch=torch.__version__,
        settings=SETTINGS, actions=ACTIONS, features=SEQUENTIAL_FEATURES,
        planner_interval_ticks=PLANNER_TICKS, correction_cap=1, offsets=OFFSETS,
        family_ranges=FAMILIES, splits=SPLITS, cohorts=cohorts, development_schedules=DEV_MODES,
        initial_population=dict(ranges_at_nominal_anchor=True, native_coast_lead_ticks=COAST_LEADS,
                                anchor_verification="exact upstream coast within 1e-8 of translational anchor",
                                apex_entries="retained and tagged in receipts"),
        capability_gate=dict(min_competitive_physically_distinct_delayed_arcs=MIN_COMPETITIVE,
                             min_families_with_competitive_delayed_choices=MIN_COMPETITIVE_FAMILIES,
                             min_arcs_harmed_by_a_compared_delay=MIN_HARMED,
                             reference="best immediate action by native landing outcome and shared reward",
                             retained_positive_timing_gain="material improvement vs best immediate, diagnostic"),
        reward=dict(discount=1., missed_landing=-3., gained_landing=2., fuel_weight=.6,
                    overshoot_weight=.4, correction_request_cost=.04, correction_work_per_million=.02),
        seed_order=SEEDS, primary=STRATEGIES[0], baselines=BASELINES,
        fixed_selection="highest developmental mean reward among the declared schedules, ties in declared order",
        prior_one_decision_seed="rl-101",
        margins=dict(max_lost=0, max_mean_fuel_addition_fraction=FUEL_MARGIN,
                     max_mean_added_overshoot_or_reverse_m=GEOMETRY_MARGIN_M),
        budget=dict(native_work_per_session=LIMIT, physics_ticks_per_flight=HORIZON,
                    ppo_flights=train, direct_reward_references=train,
                    capability_flights=len(cohorts["development"])*len(DEV_MODES),
                    evaluation_offsets=test, sealed_evaluation_flights=test*(len(STRATEGIES)+len(BASELINES)),
                    neutral_replays_per_capture=3),
    )
    write(out/"protocol.json",protocol)
    return protocol


def parity_check(ex, archive):
    record = read(archive)
    checks = []
    for group in record["cases"]:
        cell = group["case"]
        path,state = observe(ex,dict(cell,origin=cell["id"]))
        direct = ex.direct(path)
        modes = {"direct":group["direct"]}
        modes.update((arm["arm"],arm["row"]) for arm in group["actions"] if arm["arm"] in ACTIONS[2:])
        for action, prior in modes.items():
            one = ex.resolve(path,action,state,direct)
            flight,_ = drive(ex,cell,0,scheduled(action),single_decision_baseline=True)
            for current in (one,flight):
                if current["commands_sha256"] != prior["commands_sha256"] or current["handoff"] != prior["handoff"]:
                    raise ValueError(f"sealed tick-zero command or handoff regression for {cell['id']} {action}")
                for key in ("fuel_kg","overshoot_edge_m","reverse_travel_m"):
                    if abs(current[key]-prior[key]) > 1e-8:
                        raise ValueError(f"sealed tick-zero geometry regression for {cell['id']} {action}")
            checks.append(dict(origin=cell["id"], request=action, command_sha256=flight["commands_sha256"]))
    return checks


def run_development(job):
    runtime, cell = job
    ex = pool_executor(runtime)
    cases = {}
    path, initial = observe(ex,cell)
    ep = ex.episode(path,False)
    at_anchor = json.loads(ep.sequential_start(cell["coast_lead_ticks"],LIMIT))["observation"]
    for key in ("position_m","velocity_mps"):
        for axis in ("x","y"):
            if abs(at_anchor[key][axis] - cell["nominal_anchor"][key][axis]) > 1e-8:
                raise ValueError(f"native forward coast does not reach the nominal anchor for {cell['origin']}")
    if initial["attitude_rad"] != at_anchor["attitude_rad"] or initial["fuel_kg"] != at_anchor["fuel_kg"]:
        raise ValueError("original attitude or fuel changed during unpowered lead-in")
    for name in DEV_MODES:
        outcome,steps = drive(ex,cell,0,schedule_from_name(name))
        cases[name] = dict(outcome=outcome,steps=steps)
    return dict(origin=cell["origin"], family=cell["family"], cases=cases,
                coast_lead_ticks=cell["coast_lead_ticks"],
                upstream_phase="ascending" if initial["velocity_mps"]["y"]>0 else "descending")


def qualification(out, ex, pool, protocol, parity):
    checks = parity_check(ex,parity)
    print(f"{len(checks)} retained tick-zero command/handoff comparisons passed",flush=True)
    cells = protocol["cohorts"]["development"]
    rows = list(pool.map(run_development, ((ex.runtime,cell) for cell in cells)))
    competitive, timing_gain, harmful = set(), set(), set()
    competitive_families = set()
    support = {name:dict(competitive=0,material_gain=0,harmed=0) for name in DEV_MODES if "-after-" in name}
    for row in rows:
        outcomes = {key:case["outcome"] for key,case in row["cases"].items()}
        best_name = max(ACTIONS[1:],key=lambda action: (outcomes[action]["landed"],reward(outcomes[action],outcomes["direct"])))
        best = outcomes[best_name]
        row["best_immediate"] = best_name
        for name, count in support.items():
            candidate = outcomes[name]
            if comparable([(best,candidate)])["within_margins"] and candidate["commands_sha256"] != best["commands_sha256"]:
                competitive.add(row["origin"])
                competitive_families.add(row["family"])
                count["competitive"] += 1
                if material(best,candidate):
                    timing_gain.add(row["origin"])
                    count["material_gain"] += 1
            if best["landed"] and not comparable([(best,candidate)])["within_margins"]:
                harmful.add(row["origin"])
                count["harmed"] += 1
    means = {name:mean(reward(row["cases"][name]["outcome"],row["cases"]["direct"]["outcome"])
                       for row in rows) for name in DEV_MODES}
    fixed_schedule = max(DEV_MODES,key=means.get)
    capture_dir = out/"qualification-captures"
    capture_dir.mkdir()
    witnesses = {}
    for predicate, label in ((lambda o:o["applied"] > 0, "correction-then-wait"),
                             (lambda o:o["rejected"] > 0, "rejected-then-wait")):
        match = next(((cell, name) for cell,row in zip(cells,rows,strict=True)
                      for name in DEV_MODES if name.split("-")[0] == "combined" and "-after-" in name
                      and predicate(row["cases"][name]["outcome"])),None)
        if match:
            cell,name = match

            def chooser():
                return schedule_from_name(name,post_correction_waits=1)

            expected = drive(ex,cell,0,chooser())
            witnesses[label] = seal(ex,cell,0,chooser(),expected,[out/"protocol.json"],capture_dir/f"{label}.tar.gz")
    direct = drive(ex,cells[0],OFFSETS[1],scheduled("direct",waits=1))
    witnesses["offset-then-wait-and-commit"] = seal(ex,cells[0],OFFSETS[1],scheduled("direct",waits=1),
                                                    direct,[out/"protocol.json"],capture_dir/"late-direct.tar.gz")
    gate = (len(competitive) >= MIN_COMPETITIVE and len(competitive_families) >= MIN_COMPETITIVE_FAMILIES
            and len(harmful) >= MIN_HARMED and len(witnesses) == 3)
    summary = dict(released=gate, competitive_delayed_arcs=sorted(competitive),
                   competitive_families=sorted(competitive_families), timing_gain_arcs=sorted(timing_gain),
                   harmed_arcs=sorted(harmful), delay_support=support, fixed_schedule=fixed_schedule,
                   fixed_score_by_schedule=means, tick_zero_parity=checks, nonzero_sealed_witnesses=witnesses)
    write(out/"capability.json",dict(summary,development_rows=rows))
    print(f"Capability gate {'passed' if gate else 'failed'} with {len(competitive)} competitive delayed arcs "
          f"in {len(competitive_families)} families, {len(timing_gain)} material timing gains, "
          f"and {len(harmful)} arcs adversely affected by a delay",flush=True)
    return summary


def reward(outcome,direct):
    if not outcome["landed"]:
        performance = -3.
    elif not direct["landed"]:
        performance = 2.
    else:
        fuel = (direct["fuel_kg"]-outcome["fuel_kg"])/max(.10*direct["fuel_kg"],25.)
        overshoot = (direct["overshoot_edge_m"]-outcome["overshoot_edge_m"])/max(.25*direct["overshoot_edge_m"],100.)
        performance = .6*max(-1.,min(1.,fuel)) + .4*max(-1.,min(1.,overshoot))
    return performance - .04*outcome["requests"] - .02*outcome["attempt_charge"]/1e6


def rollout_worker(job):
    runtime,cell,offset,weights,sample_seed = job
    ex = pool_executor(runtime)
    direct,_ = drive(ex,cell,offset,scheduled("direct"))
    chooser = choose_flight("ppo",weights,generator=torch.Generator().manual_seed(sample_seed))
    outcome,steps = drive(ex,cell,offset,chooser)
    return dict(origin=cell["origin"],offset=offset,reward=reward(outcome,direct),
                outcome=outcome,direct=direct,steps=steps)


def train(out, ex, pool, cells):
    agents = {seed:SequentialPPO(seed) for seed in SEEDS}
    order = list(cells)
    Random(45_123).shuffle(order)
    histories = {seed:[] for seed in SEEDS}
    if len(order) % BATCH:
        raise ValueError("training origins must align with rollout batches")
    for i in range(0,len(order),BATCH):
        batch = order[i:i+BATCH]
        jobs = []
        for k,seed in enumerate(SEEDS):
            weights = agents[seed].model.weights()
            jobs.extend((ex.runtime,cell,OFFSETS[(i+k+j)%len(OFFSETS)],weights,seed*1_000_003+i+j)
                        for j,cell in enumerate(batch))
        returned = iter(pool.map(rollout_worker,jobs))
        for seed,agent in agents.items():
            flights = [next(returned) for _ in batch]
            if [f["origin"] for f in flights] != [c["origin"] for c in batch]:
                raise ValueError("rollout result does not bind the training slot")
            update = agent.update(flights)
            histories[seed].append(dict(batch=i//BATCH,update=update,reward=mean(f["reward"] for f in flights)))
            write(out/"rollouts"/f"seed-{seed}-batch-{i//BATCH:03d}.json",flights)
        if (i+BATCH)%64 == 0:
            print(f"Completed {i+BATCH} live training episodes per seed",flush=True)
    checkpoint = out/"policies.json"
    write(checkpoint,dict(weights={f"ppo-{seed}":agent.model.weights() for seed,agent in agents.items()},
                          protocol_sha256=digest(out/"protocol.json"), histories=histories,
                          rollouts=bindings(sorted((out/"rollouts").glob("*.json")))))
    return checkpoint


def evaluate_worker(job):
    runtime,cell,offset,checkpoint,prior,files,directory = job
    ex = pool_executor(runtime)
    weights = read(checkpoint)["weights"]
    baseline = read(prior)["policies"]["rl-101"]
    fixed = read(files[1])["fixed_schedule"]
    flights = {}
    for strategy in (*BASELINES,*STRATEGIES):
        model = weights.get(strategy)
        one_decision = strategy == "one-decision-ppo"
        outcome,steps = drive(ex,cell,offset,choose_flight(strategy,model,baseline,fixed=fixed),
                              single_decision_baseline=one_decision)
        archive = directory/f"{cell['origin']}-{offset}-{strategy}.tar.gz"
        proof = seal(ex,cell,offset,choose_flight(strategy,model,baseline,fixed=fixed),(outcome,steps),files,archive,
                     single_decision_baseline=one_decision)
        flights[strategy] = dict(outcome=outcome,steps=steps,proof=proof)
    return dict(origin=cell["origin"],family=cell["family"],offset=offset,strategies=flights)


def evaluate(out,ex,pool,cohorts,checkpoint,prior):
    if read(checkpoint)["protocol_sha256"] != digest(out/"protocol.json"):
        raise ValueError("weights do not match the declared origin protocol")
    files = [out/"protocol.json",out/"capability.json",checkpoint,prior]
    hashes = bindings(files)
    closeout = {}
    for cohort in ("independent","transfer"):
        destination = out/f"{cohort}-captures"
        destination.mkdir()
        jobs = ((ex.runtime,cell,offset,checkpoint,prior,files,destination)
                for cell in cohorts[cohort] for offset in OFFSETS)
        rows = list(pool.map(evaluate_worker,jobs))
        if bindings(files) != hashes:
            raise ValueError("frozen test inputs changed during evaluation")
        groups = summarize(rows,(*BASELINES,*STRATEGIES),BASELINES,STRATEGIES)
        path = out/f"{cohort}-outcomes.json"
        write(path,dict(rows=rows,bindings=hashes))
        by_offset = {str(n):summarize([row for row in rows if row["offset"]==n],
                                    (*BASELINES,*STRATEGIES),BASELINES,STRATEGIES) for n in OFFSETS}
        closeout[cohort] = dict(groups=groups, by_offset=by_offset, timing={s:timing(rows,s) for s in STRATEGIES},
                                arcs=len(cohorts[cohort]), offsets=len(rows),
                                captures=sum(len(row["strategies"]) for row in rows),table_sha256=digest(path))
        print(f"Evaluated {cohort}: {len(cohorts[cohort])} arcs, {len(rows)} start offsets",flush=True)
    groups = closeout["transfer"]["groups"]
    pass_seeds = [s for s in STRATEGIES if all(contrast["within_margins"] for name in SHIFT_FAMILIES
                 for contrast in groups[name]["paired"][s].values())]
    primary = STRATEGIES[0]
    print(f"Comparable transfer margins met by {', '.join(pass_seeds) or 'no seeds'}",flush=True)
    return dict(evaluations=closeout, comparable_shift_seeds=pass_seeds, primary=primary,
                status="transfer-comparable" if primary in pass_seeds else "primary-missed-transfer-margins")


def init_worker():
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("output","runtime","template","prior-policy","parity"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    parser.add_argument("--workers",type=int,default=8)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("flight replay assertions must be enabled")
    init_worker()
    out = args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    ex = Executor(args.runtime)
    template,prior,parity = (p.resolve(strict=True) for p in (args.template,args.prior_policy,args.parity))
    protocol = declare(out,ex,template,prior,parity)
    sources = [Path(p) for p in protocol["sources"]]
    with ProcessPoolExecutor(max_workers=args.workers,mp_context=get_context("spawn"),initializer=init_worker) as pool:
        gate = qualification(out,ex,pool,protocol,parity)
        result = dict(capability=gate,heldout_opened=False,status="capability-gate-failed")
        if gate["released"]:
            (out/"rollouts").mkdir()
            checkpoint = train(out,ex,pool,protocol["cohorts"]["train"])
            if bindings(sources) != protocol["sources"]:
                raise ValueError("training source drift")
            print("Policy weights frozen before independent flight evaluation",flush=True)
            result.update(evaluate(out,ex,pool,protocol["cohorts"],checkpoint,prior),heldout_opened=True)
    if bindings(sources) != protocol["sources"]:
        raise ValueError("study source drift")
    write(out/"result.json",result)


if __name__ == "__main__":
    main()
