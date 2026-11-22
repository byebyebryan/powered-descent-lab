"""Train and evaluate a one-decision RL course planner on independent arrivals."""
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
from pathlib import Path
from random import Random
from statistics import mean
import sys

from executor import BANK, CALL_LIMIT, HORIZON, MAX_PREVIEWS, Executor, digest, features, read, write
from learner import ACTIONS, FEATURES, choose, utility
from rl_analysis import MARGINS, analyze
from study import bindings, freeze_inputs, observe, pool_executor

TRAIN_FAMILIES = {
    "fast-shallow": ((430, 650), (132, 174), (18, 34), (.68, .91)),
    "fast-steep": ((460, 665), (132, 173), (36, 56), (.68, .88)),
    "moderate": ((410, 650), (85, 127), (16, 38), (.78, 1.13)),
    "near-target-steep": ((475, 675), (108, 154), (35, 55), (.90, 1.13)),
}
SHIFT_FAMILIES = {
    "higher-energy-shallow": ((665, 790), (175, 199), (13, 28), (.74, .95)),
    "far-undershoot": ((490, 680), (134, 169), (25, 50), (1.18, 1.38)),
    "lower-clearance-steep": ((330, 430), (132, 174), (44, 60), (.76, .99)),
}
SPLITS = {
    "train": (763_561, 96, tuple(TRAIN_FAMILIES)),
    "independent": (743_971, 8, tuple(TRAIN_FAMILIES)),
    "transfer": (882_299, 24, tuple(SHIFT_FAMILIES)),
}
SEEDS = (101, 211, 307)
BATCH = 16
ORDER_SEED = 816_714
BASELINES = ("direct", "always-combined", "pilot-tree")
PRIMARY = f"rl-{SEEDS[0]}"
OBSERVED_METRICS = ("landed", "fuel_kg", "overshoot_edge_m", "reverse_travel_m", "applied", "preview_count",
                    "work", "commands_sha256", "branch_work", "catalog_work", "preview_work", "stop")


def observe_split(ex, cells):
    return [features(observe(ex, cell)[1]) for cell in cells]


def declare(out, template, ex, prior):
    import torch
    from rl_policy import SETTINGS
    for shift_name, shift in SHIFT_FAMILIES.items():
        if any(all(max(a[0], b[0]) < min(a[1], b[1]) for a, b in zip(shift, family, strict=True))
               for family in TRAIN_FAMILIES.values()):
            raise ValueError(f"transfer range overlaps the training envelope for {shift_name}")
    source = Path(__file__).resolve().parent
    cohorts = freeze_inputs(out, template, splits=SPLITS, regimes=TRAIN_FAMILIES | SHIFT_FAMILIES)
    fit = len(cohorts["train"])
    test = len(cohorts["independent"]) + len(cohorts["transfer"])
    write(out/"protocol.json", dict(
        schema="flat-airborne-course-ppo-v1",
        hypothesis="A frozen policy trained from sampled flight rewards retains landing quality and efficiency "
                   "of immediate Poly, always combined and the prior one-split tree across three arrival shifts.",
        recipe="one-step clipped actor-critic PPO with categorical rollouts and greedy frozen inference",
        reward="existing paired course utility applied to only the requested action and immediate Poly reference",
        authority="one tick-zero macro request above the deterministic course executor and recovery-enabled Poly",
        features=FEATURES, actions=ACTIONS, bank=BANK, settings=SETTINGS,
        python=sys.version.split()[0], torch=torch.__version__, torch_threads=torch.get_num_threads(),
        sources=bindings([*(source/n for n in ("rl_study.py", "rl_policy.py", "rl_analysis.py", "study.py",
                                                "learner.py", "executor.py")), template, prior, ex.runtime]),
        native_sources=ex.identity["source_files"],
        family_ranges=TRAIN_FAMILIES | SHIFT_FAMILIES, splits=SPLITS, cohorts=cohorts,
        axes=["height_m", "lateral_speed_mps", "sink_mps", "initial_range_relative_to_ballistic_range"],
        order_seed=ORDER_SEED, batch_size=BATCH, policy_seeds=SEEDS, primary=PRIMARY, baselines=BASELINES,
        acceptance=MARGINS,
        budget=dict(training_rollouts=fit*len(SEEDS), training_updates_per_seed=fit//BATCH,
                    independent_origins=test, maximum_sealed_paths=test*len(ACTIONS),
                    direct_previews_at_most=fit*len(SEEDS)+test,
                    catalogs_at_most_including_reconstruction=fit*len(SEEDS)+12*test,
                    endpoint_previews_at_most=(fit*len(SEEDS)+6*test)*MAX_PREVIEWS,
                    endpoint_previews_per_request=MAX_PREVIEWS, executor_work_per_native_call=CALL_LIMIT,
                    hard_end_steps=HORIZON, neutral_replay_passes_per_capture=3),
    ))
    print(f"Frozen {fit} train and {test} independent/transfer starts", flush=True)
    return cohorts


def work(outcome):
    return sum(outcome[k] for k in ("catalog_work", "preview_work"))


def sample_flight(job):
    runtime, cell, action = job
    ex = pool_executor(runtime)
    path, state = observe(ex, cell)
    direct = ex.direct(path)
    outcome = ex.resolve(path, action, state, direct)
    row = {"outcomes": {"direct": direct, action: outcome}}
    return dict(origin=cell["origin"], action=action, reward=utility(row,action), direct_landed=direct["landed"],
                sampled_landed=outcome["landed"], applied=outcome["applied"],
                preview_count=outcome["preview_count"], observed_native_work=direct["branch_work"]+work(outcome))


def train(out, ex, pool, cells):
    from rl_policy import PolicyGradient
    order = list(cells)
    Random(ORDER_SEED).shuffle(order)
    xs = observe_split(ex, order)
    agents = {seed: PolicyGradient(seed, xs) for seed in SEEDS}
    if len(order) % BATCH:
        raise ValueError("declared training size must align with rollout batches")
    history = out/"training-rollouts.jsonl"
    progress = Counter()
    with history.open("x") as stream:
        for start in range(0, len(order), BATCH):
            batch, states = order[start:start+BATCH], xs[start:start+BATCH]
            samples = {seed: model.sample(states) for seed, model in agents.items()}
            jobs = [(ex.runtime, cell, ACTIONS[action]) for seed in SEEDS
                    for cell, action in zip(batch, samples[seed][1].tolist(), strict=True)]
            rollouts = iter(pool.map(sample_flight, jobs))
            for seed, agent in agents.items():
                returned = [next(rollouts) for _ in batch]
                expected = [(cell["origin"], ACTIONS[i]) for cell, i in zip(batch, samples[seed][1].tolist(), strict=True)]
                if [(row["origin"], row["action"]) for row in returned] != expected:
                    raise ValueError("flight reward did not match the sampled observation and action")
                rewards = [r["reward"] for r in returned]
                loss = agent.update(samples[seed], rewards)
                for row in returned:
                    progress[(seed,row["action"])] += 1
                record = dict(seed=seed, batch=start//BATCH, mean_reward=mean(rewards), final_loss=loss, rollouts=returned)
                stream.write(json.dumps(record,allow_nan=False)+"\n")
                stream.flush()
            if (start//BATCH+1) % 4 == 0:
                print(f"Completed {(start//BATCH+1)*BATCH} sampled requests per training seed", flush=True)
    policies = {f"rl-{seed}": model.policy.export() for seed,model in agents.items()}
    ckpt = out/"policies.json"
    write(ckpt, dict(schema="flat-airborne-course-ppo-weights-v1", actions=ACTIONS, features=FEATURES,
                     protocol_sha256=digest(out/"protocol.json"), training_sha256=digest(history),
                     policies=policies, seed_action_counts={str(seed):{a:progress[(seed,a)] for a in ACTIONS}
                                                          for seed in SEEDS}))
    return ckpt


def choice_table(policies, tree, xs):
    from rl_policy import Policy
    scheduled = {key: Policy.restore(weights).decide(xs) for key, weights in policies.items()}
    return [dict(direct="direct", **{"always-combined":"combined", "pilot-tree":choose(tree,x)},
                 **{seed: decisions[i] for seed, decisions in scheduled.items()}) for i,x in enumerate(xs)]


def summarize_proof(ex, case, outcome, action, strategies, files, directory):
    archive = directory/f"{case['origin']}-{action}.tar.gz"
    proof = ex.capture(Path(case["path"]), action, outcome, files, archive)
    return dict(proof, executor_reconstruction=True, strategies=strategies)


def evaluate_origin(job):
    runtime, cell, files, directory = job
    ex = pool_executor(runtime)
    path, state = observe(ex, cell)
    choice = read(files[2])["choices"][cell["origin"]]
    if choice["features"] != features(state):
        raise ValueError("native state changed after the choice lock")
    selected = choice["strategies"]
    direct = ex.direct(path)
    actions = sorted(set(selected.values()))
    outcomes = {a: ex.resolve(path,a,state,direct) for a in actions}
    proofs = {}
    for a, outcome in outcomes.items():
        strategies = [s for s,value in selected.items() if value==a]
        # Repeat deterministic endpoint choice before sealing the recorded flight.
        if ex.resolve(path,a,state,direct) != outcome:
            raise ValueError(f"executor search did not reconstruct for {cell['origin']} {a}")
        proofs[a] = summarize_proof(ex,cell,outcome,a,strategies,files,directory)
    recorded = {a:{k:o[k] for k in OBSERVED_METRICS} for a,o in outcomes.items()}
    return dict(origin=cell["origin"], family=cell["family"], features=choice["features"],
                selected=selected, outcomes=recorded, proofs=proofs)


def evaluate(out, ex, pool, cohorts, checkpoint, prior):
    if digest(out/"protocol.json") != read(checkpoint)["protocol_sha256"]:
        raise ValueError("trained checkpoint belongs to a different protocol")
    weights = read(checkpoint)
    tree = read(prior)["models"]["shallow"]
    cells = cohorts["independent"] + cohorts["transfer"]
    xs = observe_split(ex,cells)
    choices = choice_table(weights["policies"],tree,xs)
    lock = out/"evaluation-choices.json"
    write(lock, dict(checkpoint_sha256=digest(checkpoint), protocol_sha256=digest(out/"protocol.json"),
                     choices={cell["origin"]:dict(features=x,strategies=selected)
                              for cell,x,selected in zip(cells,xs,choices,strict=True)}))
    if choices != choice_table(read(checkpoint)["policies"],tree,observe_split(ex,cells)):
        raise ValueError("frozen policy choices failed reconstruction")
    files = [out/"protocol.json",checkpoint,lock,prior]
    receipt = bindings(files)
    captures = out/"captures"
    captures.mkdir()
    reports = {}
    for split in ("independent", "transfer"):
        rows = list(pool.map(evaluate_origin, ((ex.runtime,cell,files,captures) for cell in cohorts[split])))
        if bindings(files) != receipt:
            raise ValueError("frozen evaluation inputs changed during the run")
        captures_total = sum(len(r["proofs"]) for r in rows)
        if captures_total > len(rows)*len(ACTIONS):
            raise ValueError("sealed path budget exceeded")
        if not all(proof["physical_replay"] and proof["integrity_passed"] and proof["controller_reconstruction"]
                   and row["outcomes"][action]["landed"] == proof["verified_target_landing"]
                   for row in rows for action,proof in row["proofs"].items()):
            raise ValueError("pair replay and recorded outcome disagree")
        # Checkpoint inference was reconstructed before this cohort was flown.
        for row in rows:
            for proof in row["proofs"].values():
                proof["planner_reconstruction"] = True
        path = out/f"{split}-outcomes.json"
        write(path, dict(rows=rows, verified_paths=captures_total, bindings=receipt))
        reports[split] = analyze(rows,primary=PRIMARY,baselines=BASELINES,
                                 shifted_families=tuple(SHIFT_FAMILIES) if split=="transfer" else ())
        reports[split].update(origins=len(rows), sealed_paths=captures_total, outcomes_sha256=digest(path))
        print(f"Evaluated {split}: {len(rows)} origins and {captures_total} sealed paths",flush=True)
    return reports


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("output", "runtime", "template", "pilot-calibration"):
        parser.add_argument(f"--{name}",required=True,type=Path)
    parser.add_argument("--workers",type=int,default=8)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("native executor integrity assertions must be enabled")
    import torch
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    out = args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    ex = Executor(args.runtime.resolve(strict=True))
    template = args.template.resolve(strict=True)
    prior = args.pilot_calibration.resolve(strict=True)
    cohorts = declare(out,template,ex,prior)
    source_hashes = read(out/"protocol.json")["sources"]
    source_paths = [Path(p) for p in source_hashes]
    def verify_sources():
        if bindings(source_paths) != source_hashes:
            raise ValueError("frozen study source changed")
    with ProcessPoolExecutor(max_workers=args.workers,mp_context=get_context("spawn")) as pool:
        checkpoint = train(out,ex,pool,cohorts["train"])
        verify_sources()
        print("Training complete; weights frozen before evaluation",flush=True)
        results = evaluate(out,ex,pool,cohorts,checkpoint,prior)
    verify_sources()
    write(out/"result.json",dict(primary=PRIMARY,baseline_order=BASELINES,training_starts=len(cohorts["train"]),
                             policy_seeds=SEEDS,checkpoint_sha256=digest(checkpoint),evaluations=results))


if __name__ == "__main__":
    main()
