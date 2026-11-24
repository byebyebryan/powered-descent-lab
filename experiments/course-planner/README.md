# Flat-airborne course planner

The [experiment checkpoint](../../docs/airborne_rl_checkpoint.md) is the
starting point for continuing this work. It records the original training
runs, the repaired direct Poly baseline, the frozen-policy comparison and the
evidence on disk. The [roadmap](../../docs/roadmap.md#next-airborne-rl-pass)
records the fresh generalization comparison and proposed transfer study.

The [sequential planner](sequential-rl-design.md) observes the live flight on a
2 Hz decision clock. PPO chooses to wait, request a course correction, or
commit to Poly. The native executor evaluates the correction and owns its
actuation. Poly owns the landing. `handoff_value_study.py` is the latest
training entry point. The earlier experiments below have distinct objectives,
populations and protocols.

## Airborne selection pass

The [completed study](../../docs/airborne_selection_results.md) gives the
measured outcomes and exact evidence root. The subsequent
[late recovery comparison](../../docs/airborne_late_recovery.md#reproducing-the-comparison)
records the repaired flights and the command to verify their archives.

[The prospective protocol](../../docs/airborne_selection_protocol.md) fixes
the bounded development comparison and its conditional confirmation panel.
`airborne_pass.py declare` takes an unused output path, the repaired native
module, the six-policy weights file and its original scenario template. It
freezes the Python sources and physical inputs and prints the protocol digest.
The retained artifact paths are in the
[November 21 checkpoint](../../docs/airborne_rl_checkpoint.md#evidence-for-continuation).
Use the Torch environment and a normal Python interpreter with assertions
enabled. The second command executes the copy inside that evidence root:

```sh
rtk proxy "$study_python" "$study_output/source/airborne_pass.py" run \
  --output "$study_output" --protocol-sha256 "$declared_sha" --workers 6
```

Each arm seals a native capture. The stage then verifies archive membership,
scenario and command bindings before recording its decision. A completed run
has `closeout.json` with the protocol and stage-result hashes. Reading those
receipts requires no simulator or training allocation.

## Historical one-decision pilot

The original pilot chose once at airborne entry from five tick-zero
measurements. It could hand straight to Poly, request a change in the lateral
footprint or time of the projected coast crossing, or ask for both. If the
bounded search found no adequate continuation, it committed directly.

The diagnostic pilot used a depth-two, cost-sensitive policy tree. Each original
start supplied the measured outcomes for all four actions. The approach uses ideas
from [cost-sensitive contextual bandits](https://proceedings.mlr.press/v15/beygelzimer11a.html)
and [offline multi-action policy learning](https://pubsonline.informs.org/doi/10.1287/opre.2022.2271).
Complete paired labels in the simulator let the pilot fit the tree directly.
At inference, the tree chooses from the starting measurements. The executor
performs its own search after the tree chooses a request.

## Learning objective

The objective is a high-level planner that makes useful decisions across
different arrival conditions, including conditions outside the training and
calibration families. RL owns the choice of objective or request. The
deterministic executor and Poly own actuator commands and landing execution.

The tree pilot is a diagnostic baseline. Its fitted coast-miss cutoffs describe
the sampled starts. The two-level tree missed its calibration gate, so the
reserved evaluation stayed unopened. The reinforcement learning study below
uses independently generated starts. Keep fixed rules and fitted trees as
comparisons, and agree on any change to the learning approach before
substituting it for the RL experiment.

Each pass should start with a specific claim about which decision should
transfer and across which conditions. Define the training and independent
evaluation families, the baselines, and the success criteria before training.
Use known cases to diagnose behavior. Judge transfer on independent starts
from meaningfully shifted conditions, with the policy and evaluation fixed
before seeing their results. Comparable landing quality and efficiency can
be sufficient when the policy works across a broader range of approaches.

## Run the pilot

The measured PPO environment used Python 3.12 and CPU PyTorch. The pinned
[project environment](../coast-ignite/pyproject.toml) and its lockfile are in
`experiments/coast-ignite/`. Use that interpreter with the native example module. Build from a source
checkout you can retain at its absolute path. Cargo's native binding records
the build source paths and hashes for replay.

```sh
rtk proxy cargo build --release -p pd-coast-ignite-example
rtk proxy cp target/release/libpd_coast_native.so /path/to/pd_coast_native.abi3.so
rtk proxy python3 -B experiments/course-planner/study.py \
  --runtime /path/to/pd_coast_native.abi3.so \
  --template fixtures/scenarios/flat_terminal_descent.json \
  --output /path/to/new-run
```

The run freezes the full protocol and all input hashes before evaluating
anything. It uses 72 fit starts, 24 calibration starts, and 48 held-out starts,
including an entry family outside the fit and calibration ranges. Family and
direction are balanced within each cohort. The comparisons use immediate Poly,
the best fixed request learned on fit data, and a one-split fit tree. The
calibration gate controls release of the frozen policy to held-out evaluation.
The held-out choices are written before the held-out outcome matrix is opened.
Distinct selected flights are sealed and replayed. The other matrix entries are
native previews for headroom diagnostics.

For calibration evidence, run `seal_calibration.py RUN --runtime MODULE`.
This reconstructs the request and deterministic search for each distinct
selected calibration flight, then seals it. It covers every predeclared
threshold and baseline without opening the held-out cohort.

The score combines bounded fuel and overshoot gains, request and preview costs,
and a separate value for gaining a landing. Physical acceptance protects
landings, fuel, overshoot and reverse travel. The fit headroom and calibration
gates are tradeoffs for this pilot. The protocol records their exact values.
An advantage from correction over direct Poly and an advantage from learning
when to use each correction are separate measured results.

When calibration produces a `policy.json`, use `fly.py` with `--policy`,
`--protocol`, `--runtime`, `--scenario` and a new output directory to execute
one experimental flight. Supply the same flat world, craft, mission and clocks
and start airborne and retrograde. `result.json` records the separate held-out
verdict. The run and flight directories retain the bindings needed for replay.

Run focused learner checks with
`rtk proxy python3 -B -m unittest discover -s experiments/course-planner -p test_learner.py`.

## Run the simulator-trained policy-gradient study

`rl_study.py` uses one-step [PPO](https://arxiv.org/abs/1707.06347). It samples a
course request at the original airborne state, runs the deterministic executor
and Poly, and updates from the resulting reward. The paired direct Poly
reference supplies the scoring basis. The learner receives one sampled
request's reward per start and training seed. The executor handles all flight
commands. Use the project Coast Ignite Python environment with PyTorch.

```sh
rtk proxy /path/to/project-python -B experiments/course-planner/rl_study.py \
  --runtime /path/to/pd_coast_native.abi3.so \
  --template fixtures/scenarios/flat_terminal_descent.json \
  --pilot-calibration /path/to/frozen-tree-pilot/calibration.json \
  --output /path/to/new-rl-run
```

The study declares three training seeds with one predesignated primary, 384
unique training starts, 32 independent starts in the training families, and 72
starts in three shifted families. The shifted families cover more energetic
shallow entries, farther undershoot and lower-clearance steep entries. The
protocol freezes the sampling ranges, paired tolerances and work ceilings.
The runner freezes all weights and test choices before the first evaluation
flight. Immediate Poly, always-combined correction and the prior one-split tree
run on those same starts. The result distinguishes comparable performance
across the tested shifts from a material advantage, and retains per-start
signed differences and sealed replay evidence.

Run the complete course-planner tests using the project Python environment
with PyTorch and `-B -m unittest discover -s experiments/course-planner`.

## Run the live sequential PPO study

The experiment qualifies the live executor before training. It checks retained
tick-zero commands and handoffs and tests nonzero-tick intervention schedules
on development arcs. The first screen used the prior pilot's late-entry ranges.
The upstream edition begins three to five seconds earlier on freshly generated
ballistic arcs. It checks both physically distinct competitive delayed paths
and cases where delaying hurts. A material advantage from waiting is reported
separately. PPO trains only on its own sampled decision sequences.

Evaluation compares frozen policies with immediate Poly, the primary
one-decision PPO policy, and the strongest fixed schedule from development.
The independent and shifted panels use two start offsets per arc with the
original clock.

```sh
rtk proxy /path/to/project-python -B experiments/course-planner/seq_study.py \
  --runtime /path/to/pd_coast_native.abi3.so \
  --template fixtures/scenarios/flat_terminal_descent.json \
  --prior-policy /path/to/one-decision-ppo/policies.json \
  --parity /path/to/deterministic-course-study/exposed.json \
  --output /path/to/new-sequential-run
```

The run retains the protocol, development and qualification receipts,
sampled rollouts, frozen weights, and paired sealed evaluation flights.

The completed upstream run is retained as `sequential-ppo-replay.mUWo94KY`
in `outputs/course-planner/`. All three PPO seeds trained on live decision
sequences and chose immediate Poly at every frozen evaluation offset. The
native command tapes matched immediate Poly exactly. This preserved all
landings and missed the transfer margins against the prior one-decision PPO
policy in two shifted families. During training, 272 of 960 episodes included a
wait, and two of those met the declared material-improvement criteria against
immediate Poly. The study qualifies the sequential execution boundary. Useful
learned intervention timing remains open. See `result.json` and
`evidence-audit.json` in the retained run.

## Learn handoff value from finished flights

`handoff_value_study.py` keeps the live controller, correction checks and PPO
implementation fixed. It changes the reward to actual fuel, elapsed simulation
time from planner exposure through touchdown and absolute pad-center error.
The cost of a successful landing adds 10 kg-equivalent per second and
20 kg-equivalent per metre of center error beyond 0.25 m to the fuel used.
Controller search work and flyback stay visible as diagnostic measurements.

Fresh starts span three live observation offsets for each physical approach.
The development screen checks for useful corrections, useful timing and clean
direct approaches. Two PPO modes train from the same arcs, sampled exposure
offsets, seeds, flight outcome score, and episode budget. In the single-decision
mode the policy makes its choice at the exposure tick and hands off after an
accepted correction. Sequential PPO can wait, correct and commit on later
planner ticks. The paired final comparison includes immediate Poly and a fixed
schedule chosen on development.

```sh
rtk proxy /path/to/project-python -B experiments/course-planner/handoff_value_study.py \
  --runtime /path/to/pd_coast_native.abi3.so \
  --template fixtures/scenarios/flat_terminal_descent.json \
  --parity /path/to/deterministic-course-study/exposed.json \
  --output /path/to/new-handoff-value-run
```

## Compare launch commitment with in-flight revisions

`transfer_update_study.py` flies the same flat transfer with three high-level
PPO policies. Launch chooses a persistent apex multiplier once. Scheduled can
revise it every half-second from launch geometry, time and its own last request.
Live can also observe the moving vehicle. The native executor tracks the active
request at the same rate in all three arms. Takeoff and coast can have little
or no authority over the trajectory through this particular setting.

Use an absolute, new output directory containing `pd_coast_native.so` built from
the retained source tree. Use the project Python with PyTorch and run these
commands from that source tree. The first command freezes geometry, training
draws, seeds, objective, software identities and the comparison rule. Qualification
checks the terminal switch and fixed baselines before training. The training
stage freezes all nine policies before the evaluation stage reads held-out flights.

```sh
rtk proxy /path/to/project-python -B experiments/course-planner/transfer_update_study.py "$run" freeze
rtk proxy /path/to/project-python -B experiments/course-planner/transfer_update_study.py "$run" qualify
rtk proxy /path/to/project-python -B experiments/course-planner/transfer_update_study.py "$run" train
rtk proxy /path/to/project-python -B experiments/course-planner/transfer_update_study.py "$run" evaluate
rtk proxy /path/to/project-python -B experiments/course-planner/transfer_update_analysis.py "$run"
```

Training writes the sampled policy decisions and finished-flight rewards under
`training/`. Confirmation writes trial declarations, sealed native flight evidence
and per-flight receipts. The summary pairs strategies by distance and training
seed. A repeated deterministic flight provides a reconstruction check. The
independent geometries and training seeds determine the scope of the result.
