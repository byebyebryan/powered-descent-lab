"""Matched PPO experiment for changing the same flat-transfer guidance request."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import math
from pathlib import Path
import random
import struct
from statistics import mean

import torch

from executor import digest, native_module, read, write
from landing_objective import cost_kg, reward, REWARD_SPEC
from seq_policy import SequentialPPO, SequentialPolicy, SETTINGS
from transfer_evidence import fly, scenario_for, seal
from transfer_qualification import _read_transfer_archive, mirror_commands


MODES = ("launch", "scheduled", "live")
SEEDS = (419, 773, 947)
MENU = (1.0, 0.75, 1.25)
ANCHORS = (400, 800, 1200)
INTERIOR = (575, 607, 641, 677, 950, 981, 1013, 1047)
OUTER = (1350, 1390, 1430, 1470)
CONFIRM_INTERIOR = (583, 603, 653, 669, 957, 989, 1007, 1039)
CONFIRM_OUTER = (1335, 1375, 1415, 1455)
BANDS = ((360, 540), (720, 900), (1090, 1230))
BATCHES, BATCH_SIZE = 12, 16
FEATURES = (
    "launch_distance",
    "clock",
    "own_previous_request",
    "remaining_distance",
    "height",
    "along_velocity",
    "vertical_velocity",
    "sin_attitude",
    "cos_attitude",
    "angular_rate",
    "fuel_fraction",
)
ELIGIBLE = [True] * len(MENU)
HERE = Path(__file__).resolve().parent


class TransferPolicy(SequentialPolicy):
    def __init__(self):
        super().__init__(
            inputs=len(FEATURES), actions=len(MENU), initial_first_logit=0.0
        )


class Guidance:
    """The externally applied preparation is invisible to the schedule's own memory."""

    def __init__(
        self,
        mode,
        distance,
        *,
        model=None,
        fixed=1.0,
        seed=None,
        prepare=None,
        release_tick=480,
        override_tick=None,
        continuation=None,
    ):
        self.mode, self.distance, self.model = mode, distance, model
        self.fixed, self.prepare = fixed, prepare
        self.release_tick = release_tick
        self.override_tick, self.continuation = override_tick, continuation
        self.generator = None if seed is None else torch.Generator().manual_seed(seed)

    def __call__(self, status):
        tick = status["tick"]
        obs = status["observation"]
        if tick == 0:
            self.previous, self.steps, self.trace = 1.0, [], []
            self.direction = math.copysign(1, obs["target_dx_m"])
        old = self.previous
        chosen = self.fixed
        if self.mode == "launch" and tick > 0:
            chosen = old
        elif self.mode in MODES:
            dynamic = [0.0] * 8
            if self.mode == "live" and tick > 0:
                sign = self.direction
                theta = sign * obs["attitude_rad"]
                dynamic = [
                    sign * obs["target_dx_m"] / 1200,
                    obs["height_above_target_m"] / 400,
                    sign * obs["velocity_mps"]["x"] / 80,
                    obs["velocity_mps"]["y"] / 80,
                    math.sin(theta),
                    math.cos(theta),
                    sign * obs["angular_rate_radps"] / 2,
                    obs["fuel_kg"] / 6300,
                ]
            features = [self.distance / 1200, tick / 10800, (old - 1) * 4, *dynamic]
            index, logp, value = self.model.act(features, ELIGIBLE, self.generator)
            chosen = MENU[index]
            if self.generator is not None:
                self.steps.append(
                    dict(
                        features=features,
                        eligible=ELIGIBLE,
                        action_index=index,
                        logp=logp,
                        value=value,
                    )
                )
        self.previous = chosen
        applied = (
            self.prepare
            if self.prepare is not None and tick < self.release_tick
            else chosen
        )
        if self.continuation is not None:
            last_tick = max(self.continuation)
            applied = self.continuation[min(tick, last_tick)]
        if tick == self.override_tick:
            applied = old
        self.trace.append(
            dict(tick=tick, phase=status["phase"], request=chosen, applied=applied)
        )
        return applied


def train_draws(seed):
    rng = random.Random(seed)
    return [
        [rng.randint(*BANDS[(i + batch) % len(BANDS)]) for i in range(BATCH_SIZE)]
        for batch in range(BATCHES)
    ]


def protocol(root, native_reference=None):
    code = [
        "transfer_update_study.py",
        "transfer_update_analysis.py",
        "transfer_evidence.py",
        "transfer_qualification.py",
        "seq_policy.py",
        "executor.py",
        "landing_objective.py",
        "learner.py",
    ]
    settings = dict(
        version=1,
        seeds=SEEDS,
        modes=MODES,
        settings=SETTINGS,
        features=FEATURES,
        menu=MENU,
        anchors=ANCHORS,
        training_bands=BANDS,
        interior=INTERIOR,
        outer=OUTER,
        train_draws={s: train_draws(s) for s in SEEDS},
        batches=BATCHES,
        batch_size=BATCH_SIZE,
        objective=REWARD_SPEC,
        opportunity_hz=2,
        first_tick_features="same in every arm",
        source={n: digest(HERE / n) for n in code},
        native=digest(root / "pd_coast_native.so"),
        scenarios={
            p.name: digest(p) for p in sorted((root / "scenarios").glob("*.json"))
        },
        torch=torch.__version__,
        primary_seed=SEEDS[0],
        baseline_selection="maximum development landings then lowest mean landed cost then menu order",
        decision="live retains both launch and schedule landings and saves >=10 kg-equivalent per shared landing against both for primary seed; direction confirmed by >=2 of 3 total seeds",
        secondary="forced low/high at development anchors, primary seed, until the first common 2 Hz tick at 4-12 seconds with >=1 metre position or >=1 m/s velocity separation; single first post-launch boost revision held for one interval with original continuation",
        hybrid_gate="nominal 400/800/1200 full target landings, matching intact prefix and handoff, reflected prefix at 800 m, repeated-hold tape equivalence. Report any post-handoff handedness and limit claims to the tested direction.",
        fallback="if terminal hybrid fails, preserve its receipts and separately qualify the intact terminal chain before comparing timing under that chain",
    )

    if native_reference is not None:
        settings.update(
            version=2,
            terminal_backend="native",
            ordinary_reference=ordinary_reference(native_reference),
            confirmation=dict(interior=CONFIRM_INTERIOR, outer=CONFIRM_OUTER),
            fixed_gate="On each panel the primary live seed must retain the selected fixed control's landings and save >=10 kg-equivalent; >=2/3 seeds must save cost. Also report nominal.",
            decision_scope="Require the timing decision independently on the historical geometry panel and the new confirmation panel.",
        )
        del settings["hybrid_gate"], settings["fallback"]
    return settings


def ordinary_reference(suite):
    reference = {}
    for distance, label in zip(ANCHORS, ("short", "nominal", "long")):
        name = f"transfer_guidance_route_angle_radii_empty_r00_{label}_seed_00_current"
        run = suite.resolve() / "runs" / name
        manifest = read(run / "manifest.json")
        commands = hashlib.sha256()
        for action in read(run / "actions.json"):
            command = action["command"]
            commands.update(
                struct.pack(
                    "<Qdd",
                    action["physics_step"],
                    command["throttle_frac"],
                    command["target_attitude_rad"],
                )
            )
        reference[distance] = dict(
            run=str(run),
            actions_file_sha256=digest(run / "actions.json"),
            manifest_sha256=digest(run / "manifest.json"),
            commands_sha256=commands.hexdigest(),
            physical=manifest["physical_outcome"],
            mission=manifest["mission_outcome"],
            flight_time_s=manifest["sim_time_s"],
            fuel_kg=manifest["summary"]["fuel_used_kg"],
        )
    return reference


def decision(
    root, arm, distance, *, prepare=None, override_tick=None, continuation=None
):
    if arm.startswith("fixed-") or arm == "intact":
        return Guidance(
            "fixed",
            distance,
            fixed=1.0 if arm == "intact" else float(arm.split("-")[1]),
        )
    mode, seed = arm.split("-")
    model = TransferPolicy.restored(read(root / f"{arm}.json")["weights"])
    return Guidance(
        mode,
        distance,
        model=model,
        prepare=prepare,
        release_tick=read(root / "qualification.json")["preparations"][str(distance)][
            "tick"
        ]
        if prepare is not None
        else 480,
        override_tick=override_tick,
        continuation=continuation,
    )


def inputs(root, distance, mirror, arm):
    files = [HERE / name for name in read(root / "protocol.json")["source"]]
    files += [
        root / "protocol.json",
        root / "pd_coast_native.so",
        scenario_path(root, distance, mirror),
    ]
    if arm.split("-")[0] in MODES:
        files += [root / f"{arm}.json", root / "frozen.json"]
    return [str(path) for path in files]


def scenario_path(root, distance, mirror=False):
    return root / "scenarios" / f"{distance}{'-mirror' if mirror else ''}.json"


def record(path, value):
    if path.exists():
        if read(path) != value:
            raise ValueError(f"retained record differs on retry: {path}")
    else:
        write(path, value)


def measure(outcome, trace):
    # Applied counts refer to multiplier changes, including choosing a nonnominal launch.
    if len(trace) != len(outcome["decisions"]):
        raise ValueError("native decision count differs from policy exposures")
    old, changes = 1.0, 0
    for request, native_decision in zip(trace, outcome["decisions"]):
        if (
            request["tick"] != native_decision["tick"]
            or request["applied"] != native_decision["applied_multiplier"]
        ):
            raise ValueError("decision trace differs from applied transfer control")
        changes += request["applied"] != old
        old = request["applied"]
    result = dict(outcome, requests=len(trace), applied=changes)
    result["work"] = (
        outcome["physical_steps"]
        + outcome["boost_projection_steps"]
        + outcome["poly_work"]
    )
    return result


def init_worker(root):
    global NATIVE
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    NATIVE = native_module(root / "pd_coast_native.so")


def verified_receipt(root, path):
    row = read(path)
    manifest = root / "trials" / path.name
    trial = read(manifest)
    archive = root / "evidence" / row["archive"]
    if row["manifest_sha256"] != digest(manifest) or row["archive_sha256"] != digest(
        archive
    ):
        raise ValueError(f"changed archive or trial declaration for {path.name}")
    if any(
        row[k] != trial[k] for k in ("stage", "arm", "distance", "mirror", "intact")
    ) or (row["prepare"] != trial["preparation"]):
        raise ValueError(f"receipt does not describe its declared flight: {path.name}")

    captured = _read_transfer_archive(archive)
    proof = captured["proof.json"]
    if row["manifest_sha256"] not in {
        item["sha256"] for item in proof["input_files"]
    } or any(row["proof"].get(key) != value for key, value in proof.items()):
        raise ValueError(f"receipt differs from sealed flight proof: {path.name}")
    outcome = measure(captured["outcome.json"], row["trace"])
    if row["outcome"] != outcome or row["cost"] != cost_kg(outcome):
        raise ValueError(f"receipt metrics differ from sealed flight: {path.name}")
    return row


def sealed_job(args):
    root, stage, arm, distance, mirror, intact, prepare, override_tick, continuation = (
        args
    )
    cb = decision(
        root,
        arm,
        distance,
        prepare=prepare,
        override_tick=override_tick,
        continuation=continuation,
    )
    tag = f"{stage}-{arm}-{distance}{'-mirror' if mirror else ''}"
    archive = root / "evidence" / f"{tag}.tar.gz"
    receipt = root / "receipts" / f"{tag}.json"
    manifest = root / "trials" / f"{tag}.json"
    files = inputs(root, distance, mirror, arm)
    declaration = dict(
        stage=stage,
        arm=arm,
        distance=distance,
        mirror=mirror,
        intact=intact,
        preparation=prepare,
        release_tick=cb.release_tick if prepare is not None else None,
        override_tick=override_tick,
        continuation={str(k): v for k, v in (continuation or {}).items()},
        inputs={p: digest(p) for p in files},
    )
    if manifest.exists():
        if declaration != read(manifest):
            raise ValueError(f"existing declaration differs for {tag}")
    else:
        write(manifest, declaration)
    if receipt.exists():
        return verified_receipt(root, receipt)
    suffix = 0
    while archive.exists():
        suffix += 1
        archive = root / "evidence" / f"{tag}-attempt{suffix}.tar.gz"
    result = seal(
        NATIVE,
        read(scenario_path(root, distance, mirror)),
        cb,
        archive,
        intact=intact,
        input_files=[*files, str(manifest)],
    )
    out = measure(result["outcome"], cb.trace)
    proof = result["proof"]
    if not (
        proof["integrity_passed"]
        and proof["physical_replay"]
        and proof["controller_reconstruction"]
        and proof["planner_reconstruction"]
        and proof["neutral_replay_passes"] == 3
    ):
        raise ValueError(f"incomplete independent proof for {tag}")
    row = dict(
        stage=stage,
        arm=arm,
        distance=distance,
        mirror=mirror,
        intact=intact,
        prepare=prepare,
        trace=cb.trace,
        outcome=out,
        proof=proof,
        cost=cost_kg(out),
        archive=archive.name,
        manifest_sha256=digest(manifest),
        archive_sha256=digest(archive),
    )
    write(receipt, row)
    return row


def job(
    stage,
    arm,
    distance,
    *,
    mirror=False,
    intact=False,
    prepare=None,
    override=None,
    continuation=None,
):
    return stage, arm, distance, mirror, intact, prepare, override, continuation


def run_jobs(pool, root, jobs):
    return list(pool.map(sealed_job, [(root, *args) for args in jobs]))


def fit(args):
    root, mode, seed, intact = args
    arm = f"{mode}-{seed}"
    config = read(root / "protocol.json")
    prior = root / f"{arm}.json"
    if prior.exists():
        saved = read(prior)
        if saved["protocol"] != digest(root / "protocol.json") or saved[
            "qualification"
        ] != digest(root / "qualification.json"):
            raise ValueError(f"checkpoint bindings differ for {arm}")
        TransferPolicy.restored(saved["weights"])
        return arm
    ppo = SequentialPPO(seed, TransferPolicy)
    batches = []
    for index, distances in enumerate(config["train_draws"][str(seed)]):
        flights, records, landed = [], [], 0
        for slot, dist in enumerate(distances):
            rollout_seed = seed * 100000 + index * 100 + slot
            cb = Guidance(mode, dist, model=ppo.model, seed=rollout_seed)
            out, _, _ = fly(NATIVE, scenario_for(dist), cb, intact=intact)
            measured = measure(out, cb.trace)
            landed += measured["landed"]
            flights.append(dict(steps=cb.steps, reward=reward(measured)))
            records.append(
                dict(
                    distance=dist,
                    seed=rollout_seed,
                    physical=out["physical"],
                    mission=out["mission"],
                    fuel_kg=out["fuel_kg"],
                    flight_time_s=out["flight_time_s"],
                    touchdown_error_m=out["touchdown_error_m"],
                    work=measured["work"],
                    commands_sha256=out["commands_sha256"],
                    policy_steps=cb.steps,
                    trace=cb.trace,
                    reward=flights[-1]["reward"],
                )
            )
        info = ppo.update(flights)
        batches.append(
            dict(**info, landed=landed, mean_return=mean(x["reward"] for x in flights))
        )
        record(
            root / "training" / f"{arm}-{index:02}.json",
            dict(batch=batches[-1], flights=records),
        )
    write(
        root / f"{arm}.json",
        dict(
            arm=arm,
            weights=ppo.model.weights(),
            protocol=digest(root / "protocol.json"),
            qualification=digest(root / "qualification.json"),
            batches=batches,
        ),
    )
    return arm


def select_fixed(rows):
    def rank(mult):
        runs = [r for r in rows if r["arm"] == f"fixed-{mult}" and not r["mirror"]]
        costs = [r["cost"] for r in runs if r["cost"] is not None]
        return (-len(costs), mean(costs) if costs else math.inf, MENU.index(mult))

    return min(MENU, key=rank)


def mirror_error(positive, negative):
    a, b = positive["handoff"], negative["handoff"]
    if "observation" in a:
        a, b = a["observation"], b["observation"]
    errors = []
    for key, value in a.items():
        if key in ("position_m", "velocity_mps"):
            errors += [abs(value["x"] + b[key]["x"]), abs(value["y"] - b[key]["y"])]
        elif isinstance(value, (int, float)):
            signed = key in ("target_dx_m", "attitude_rad", "angular_rate_radps")
            errors.append(abs(value + b[key] if signed else value - b[key]))
    return max(errors)


def qualify_native(pool, root, reference):
    jobs = [job("qual", f"fixed-{m}", d, intact=True) for d in ANCHORS for m in MENU]
    jobs.append(job("qual", "fixed-1.0", 800, mirror=True, intact=True))
    rows = run_jobs(pool, root, jobs)
    index = {(r["arm"], r["distance"], r["mirror"]): r["outcome"] for r in rows}
    for row in rows:
        out = row["outcome"]
        if (
            out["poly_work"]
            or out["first_poly_command"] is not None
            or (
                out["handoff"] is not None
                and not out["first_terminal_transfer_command_applied"]
            )
        ):
            raise ValueError(
                "terminal actuator ownership differs from the native baseline"
            )
    for d in ANCHORS:
        out, ref = index["fixed-1.0", d, False], reference[str(d)]
        if not (
            out["landed"]
            and out["first_terminal_transfer_command_applied"]
            and all(
                out[k] == ref[k]
                for k in ("commands_sha256", "physical", "mission", "flight_time_s")
            )
            and abs(out["fuel_kg"] - ref["fuel_kg"]) < 1e-8
        ):
            raise ValueError(
                f"ordinary controller comparison failed at {d} m: {out['commands_sha256']} vs {ref['commands_sha256']}"
            )
    pair = sorted(
        (r for r in rows if r["arm"] == "fixed-1.0" and r["distance"] == 800),
        key=lambda r: r["mirror"],
    )
    pos, neg = [r["outcome"] for r in pair]
    commands = mirror_commands(*(root / "evidence" / r["archive"] for r in pair))
    prefix = commands["transfer_owned_prefix"]
    if not (
        neg["landed"]
        and mirror_error(pos, neg) < 1e-6
        and abs(pos["fuel_kg"] - neg["fuel_kg"]) < 0.01
        and abs(pos["flight_time_s"] - neg["flight_time_s"]) < 0.01
        and prefix["fully_aligned"]
        and prefix["command_count"]
        and max(
            prefix["max_throttle_delta_frac"],
            prefix["max_reflected_attitude_delta_rad"],
        )
        < 1e-6
    ):
        raise ValueError("reflected native control differs")
    holds = hold_checks(root, index, intact=True)
    if not all(holds.values()):
        raise ValueError(f"constant action differs across policy interfaces: {holds}")
    write(
        root / "qualification.json",
        dict(
            anchors=reference,
            mirror=commands,
            holds=holds,
            use_intact=True,
            fixed_baseline=select_fixed(rows),
            preparations={d: preparation_release(d, True) for d in ANCHORS},
        ),
    )


def qualify(pool, root):
    jobs = [
        job("qual", arm, dist, intact=arm == "intact")
        for dist in ANCHORS
        for arm in ("intact", "fixed-1.0", "fixed-0.75", "fixed-1.25")
    ]
    jobs += [
        job("qual", arm, 800, mirror=True, intact=arm == "intact")
        for arm in ("intact", "fixed-1.0")
    ]
    rows = run_jobs(pool, root, jobs)
    index = {(r["arm"], r["distance"], r["mirror"]): r["outcome"] for r in rows}
    anchors = []
    for dist in ANCHORS:
        a, b = index["intact", dist, False], index["fixed-1.0", dist, False]
        anchors.append(
            dict(
                distance=dist,
                prefix=a["prefix_sha256"] == b["prefix_sha256"],
                handoff=a["handoff"] == b["handoff"] and a["handoff"] is not None,
                first_poly=b["first_poly_command"] is not None
                and b["first_terminal_transfer_command_applied"] is False
                and a["first_terminal_transfer_command_applied"] is True
                and a["first_terminal_transfer_command"]
                == b["first_terminal_transfer_command"],
                intact=a["landed"],
                hybrid=b["landed"],
            )
        )
    mirror = {}
    for arm in ("intact", "fixed-1.0"):
        a, b = index[arm, 800, False], index[arm, 800, True]

        def archive(mirrored):
            return (
                root
                / "evidence"
                / next(
                    r["archive"]
                    for r in rows
                    if r["arm"] == arm
                    and r["distance"] == 800
                    and r["mirror"] == mirrored
                )
            )

        mirror[arm] = dict(
            handoff_error=mirror_error(a, b),
            commands=mirror_commands(archive(False), archive(True)),
            fuel_delta=abs(a["fuel_kg"] - b["fuel_kg"]),
            time_delta=abs(a["flight_time_s"] - b["flight_time_s"]),
            same_outcome=a["physical"] == b["physical"],
        )
    holds = hold_checks(root, index)
    if not all(
        r["prefix"] and r["handoff"] and r["first_poly"] for r in anchors
    ) or not all(holds.values()):
        raise ValueError(f"controller/handoff contract failed: {anchors}, {holds}")

    def reflected(arm):
        m = mirror[arm]
        return (
            m["handoff_error"] < 1e-6
            and m["fuel_delta"] < 0.01
            and m["time_delta"] < 0.01
            and m["same_outcome"]
        )

    if not reflected("intact") or not all(r["intact"] for r in anchors):
        raise ValueError(f"intact chain did not qualify: {anchors}, {mirror}")
    for arm, check in mirror.items():
        prefix = check["commands"]["transfer_owned_prefix"]
        if (
            not prefix["fully_aligned"]
            or not prefix["command_count"]
            or max(
                prefix["max_throttle_delta_frac"],
                prefix["max_reflected_attitude_delta_rad"],
            )
            >= 1e-6
        ):
            raise ValueError(f"{arm} mirror transfer command prefix differs")
    if mirror["fixed-1.0"]["handoff_error"] >= 1e-6:
        raise ValueError(
            "hybrid forward and reflected transfer prefixes reached different handoffs"
        )
    intact = not all(r["hybrid"] for r in anchors)
    if intact:
        rows = run_jobs(
            pool,
            root,
            [
                job("qual-intact", f"fixed-{m}", d, intact=True)
                for m in MENU
                for d in ANCHORS
            ],
        )
    preparations = {d: preparation_release(d, intact) for d in ANCHORS}
    write(
        root / "qualification.json",
        dict(
            anchors=anchors,
            mirror=mirror,
            holds=holds,
            use_intact=intact,
            fixed_baseline=select_fixed(rows),
            preparations=preparations,
        ),
    )


def preparation_release(distance, intact):
    histories = []
    for m in (0.75, 1.25):
        states = {}

        def fixed(status):
            states[status["tick"]] = status["observation"]
            return m

        fly(NATIVE, scenario_for(distance), fixed, intact=intact)
        histories.append(states)
    low, high = histories
    for tick in range(480, 1441, 60):
        if tick not in low or tick not in high:
            break
        deltas = {
            k: math.hypot(
                *(low[tick][k][axis] - high[tick][k][axis] for axis in ("x", "y"))
            )
            for k in ("position_m", "velocity_mps")
        }
        if max(deltas.values()) >= 1.0:
            return dict(tick=tick, separation=deltas)
    return dict(tick=None, separation=None)


def hold_checks(root, index, intact=False):
    init_worker(root)
    results = {}

    class Constant:
        def __init__(self, multiplier):
            self.index = MENU.index(multiplier)

        def act(self, features, eligible, generator):
            return self.index, 0.0, 0.0

    for d in ANCHORS:
        for mult in MENU:
            for mode in MODES:
                cb = Guidance(mode, d, model=Constant(mult))
                out, _, _ = fly(NATIVE, scenario_for(d), cb, intact=intact)
                ref = index[f"fixed-{mult}", d, False]
                results[f"{mode}-{d}-{mult}"] = all(
                    out[k] == ref[k]
                    for k in (
                        "commands_sha256",
                        "prefix_sha256",
                        "handoff",
                        "physical",
                        "mission",
                        "fuel_kg",
                    )
                )
    return results


def evaluate(pool, root):
    q = read(root / "qualification.json")
    frozen = read(root / "frozen.json")
    for name, sha in frozen["sha256"].items():
        if digest(root / name) != sha:
            raise ValueError("frozen model or selection changed: " + name)
    learned = [f"{m}-{s}" for s in SEEDS for m in MODES]
    arms = [*(f"fixed-{m}" for m in MENU), *learned]
    if not q["use_intact"]:
        arms.append("intact")
    rows = run_jobs(
        pool,
        root,
        [
            job("heldout", a, d, intact=q["use_intact"] or a == "intact")
            for d in (*INTERIOR, *OUTER)
            for a in arms
        ],
    )
    record(
        root / "heldout.json",
        dict(rows=[[r["distance"], r["arm"], r["archive"]] for r in rows]),
    )
    confirmation = read(root / "protocol.json").get("confirmation")
    if confirmation:
        extra = run_jobs(
            pool,
            root,
            [
                job("confirmation", arm, d, intact=True)
                for d in (*confirmation["interior"], *confirmation["outer"])
                for arm in arms
            ],
        )
        record(
            root / "confirmation.json",
            dict(rows=[[r["distance"], r["arm"], r["archive"]] for r in extra]),
        )
    diagnostics = run_jobs(
        pool,
        root,
        [
            job(f"prep-{p}", f"{m}-{SEEDS[0]}", d, intact=q["use_intact"], prepare=p)
            for d in ANCHORS
            if q["preparations"][str(d)]["tick"] is not None
            for p in (0.75, 1.25)
            for m in MODES
        ],
    )
    ablations = []
    for r in rows:
        if r["arm"] != f"live-{SEEDS[0]}":
            continue
        trace = r["trace"]
        for prev, now in zip(trace, trace[1:]):
            if (
                now["applied"] != prev["applied"]
                and "boost" in str(now["phase"]).lower()
            ):
                continuation = {s["tick"]: s["applied"] for s in trace}
                ablations.append(
                    job(
                        "hold-once",
                        r["arm"],
                        r["distance"],
                        intact=q["use_intact"],
                        override=now["tick"],
                        continuation=continuation,
                    )
                )
                break
    ab = run_jobs(pool, root, ablations)
    write(
        root / "diagnostic.json",
        dict(
            preparations=len(diagnostics),
            ablations=[(r["distance"], r["archive"]) for r in ab],
        ),
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("stage", choices=("freeze", "qualify", "train", "evaluate"))
    ap.add_argument("--workers", type=int, default=9)
    ap.add_argument(
        "--native-reference",
        type=Path,
        help="On freeze, use native terminal control throughout and qualify against this ordinary simulator suite.",
    )
    args = ap.parse_args()
    if args.native_reference is not None and args.stage != "freeze":
        ap.error("--native-reference is selected at freeze")
    root = args.root.resolve()
    if args.stage == "freeze":
        for name in ("receipts", "scenarios", "evidence", "trials", "training"):
            (root / name).mkdir()
        extra = (*CONFIRM_INTERIOR, *CONFIRM_OUTER) if args.native_reference else ()
        for dist in (*ANCHORS, *INTERIOR, *OUTER, *extra):
            write(scenario_path(root, dist), scenario_for(dist))
        write(scenario_path(root, 800, True), scenario_for(800, mirror=True))
        write(root / "protocol.json", protocol(root, args.native_reference))
        return
    conf = read(root / "protocol.json")
    if digest(root / "pd_coast_native.so") != conf["native"] or any(
        digest(HERE / n) != h for n, h in conf["source"].items()
    ):
        raise ValueError("source or native differs from frozen protocol")
    if any(digest(root / "scenarios" / n) != h for n, h in conf["scenarios"].items()):
        raise ValueError("geometry differs from frozen protocol")
    with ProcessPoolExecutor(
        args.workers, initializer=init_worker, initargs=(root,)
    ) as pool:
        if args.stage == "qualify":
            if conf.get("terminal_backend") == "native":
                qualify_native(pool, root, conf["ordinary_reference"])
            else:
                qualify(pool, root)
        if args.stage == "train":
            q = read(root / "qualification.json")
            arms = list(
                pool.map(
                    fit, [(root, m, s, q["use_intact"]) for s in SEEDS for m in MODES]
                )
            )
            files = [
                "protocol.json",
                "qualification.json",
                *(f"{a}.json" for a in arms),
            ]
            write(
                root / "frozen.json",
                dict(
                    sha256={n: digest(root / n) for n in files},
                    fixed_baseline=q["fixed_baseline"],
                ),
            )
        if args.stage == "evaluate":
            evaluate(pool, root)


if __name__ == "__main__":
    main()
