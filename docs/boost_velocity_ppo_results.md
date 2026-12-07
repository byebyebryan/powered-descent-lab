# PPO for midflight transfer revisions

The [scripted velocity study](boost_velocity_feasibility.md) showed that the same simulated ship and destination can favor different boost maneuvers after different early climbs. This experiment trains the high-level choice directly from complete game flights. It measures mission competence and the contribution of fresh observations separately.

## Controlled comparison

Four PPO planners share one action and the same deterministic tracker. They can release to native transfer or request horizontal and vertical velocity increments in the range −6 to +6 m/s per axis. The tracker latches the requested velocity from the measured velocity at the start of each eligible window. It uses actual current mass and motion at the native control rate. Native transfer owns takeoff, the boost exit, coasting and terminal guidance.

| Planner | Commitment and observations |
| --- | --- |
| Launch only | Choose one maneuver at launch and reuse it at every eligible slot. |
| Clock schedule | Choose a maneuver at each slot using only launch state and the clock. Its deterministic schedule could be computed before launch. |
| One observed revision | Follow a clock schedule, refresh the flight state at seven seconds, then plan all remaining slots from that snapshot and the clock. |
| Repeated observations | Plan from the measured flight state and the clock at each eligible slot. |

The early window covers 4–5 s. Later windows begin at 7, 9, 11, 13, 15 and 17 s, ending at the next slot or at 18 s. Each ends earlier if native guidance leaves boost. Geometry, remaining distance, height above target, velocity, attitude, angular rate, fuel and cargo form the observation. The temporary throttle ceiling is hidden from every policy. Scripted controls use the prior pilot choices without refitting.

Each arm trains independently for 384 end-to-end missions at seeds 419, 773 and 947. At each seed, the four arms share initial weights and the exact ordered training roster. The terminal reward is −3 for a failed mission. A successful landing earns 1 minus cost divided by 3,000, with cost equal to fuel in kg + 10 × flight time in seconds + 20 × absolute center error in excess of 0.25 m. The optimizer updates after 32 flights. The twelfth and final update supplies the scored checkpoint. Decision counts and the number of optimizer minibatches can vary with the timing design and the duration of boost. Policy actions are sampled during fitting and deterministic during evaluation.

The primary competence test requires preserving all ordinary landings and staying within the existing physical margins on shared successes. The mean allowances are +5% fuel, +1 s flight time and +0.25 m absolute center error. A method qualifies across seeds if all three fits pass. The timing comparison asks whether repeated observations add a landing without any loss or save at least 10 kg-equivalent on shared landings with no loss, against both the corresponding trained clock and the same repeated actor supplied launch data and the clock. Replication requires two of three seeds. Failures have no landing-only efficiency score.

## Held-out outcomes

[Open the verified browser report and flight explorer](http://starship:8787/reports/0a4c0ca3dd525e7a24e741aa6bc4da313406881470f37f383c3e2e215cf195a6/).

The training distance range was 515–645 m, with level pads and rises of 60–110 m. The four withheld distances were 495.135, 527.080, 558.905 and 670.015 m. Each was crossed with level and uphill pads, all three cargo loads and all three histories. Training included clean climbs and throttle limits of 55% and 65%. The held-out panel used clean climbs, the familiar 55% limit and a withheld 45% limit with different timing. None of the four panel distances appeared in the fit or in the bound historical distance ledger.

The held-out set contained 72 missions across 24 route/load combinations and three early-flight histories. Ordinary transfer landed 62. All four learned timing designs landed 72 at every seed. On the 62 shared landings, ordinary guidance averaged 1,564 kg of fuel, 50.69 s of flight and 2.90 m absolute center error. The repeated-observation actors averaged 4.86–6.34% more fuel, 3.23–4.03 s more time and 1.00–1.35 m more center error. None of the twelve trained policies met all three physical margins.

All ten ordinary failures were fully loaded, level transfers. Both temporary limits caused failures at all four distances, and two uninterrupted departures also failed. Every trained actor recovered every one. The previous scripted schedule and state-informed rule also landed 72/72. On the 62 shared landings the scripted state-informed rule used 1.53% less fuel, took 0.40 s less time and landed 0.21 m closer to center than ordinary.

| Final policy | Verified landings (419 / 773 / 947) | Shared fuel change by seed | Shared time change by seed | Shared center error change by seed |
| --- | ---: | ---: | ---: | ---: |
| launch | 72 / 72 / 72 | +10.40 / +8.79 / +7.02% | +6.66 / +5.78 / +4.80 s | +2.15 / +1.84 / +1.58 m |
| clock | 72 / 72 / 72 | +5.70 / +6.23 / +4.05% | +3.68 / +3.95 / +2.82 s | +1.11 / +1.24 / +1.11 m |
| single | 72 / 72 / 72 | +8.21 / +1.91 / +2.91% | +5.34 / +1.76 / +2.10 s | +1.96 / +0.80 / +1.06 m |
| repeated | 72 / 72 / 72 | +4.86 / +4.86 / +6.34% | +3.23 / +3.23 / +4.03 s | +1.00 / +1.01 / +1.35 m |

The panel contains 72 missions per seed. All shared physical means above use the 62 ordinary landings.

## Learning and timing

Two seeds already landed 72/72 before their first update under all four designs. The third seed started at 62/72. Training recovered all ten lost missions on that seed. The repeated-observation fits at seeds 419 and 773 reduced mean flight cost by 148 and 125 kg-equivalent against their own initializations. Seed 947 gained coverage and raised mean cost by 167 on its 62 shared landings. This distinguishes reliable final performance from an improvement attributable to training.

The repeated actors made a consistent load-dependent choice. They released to ordinary guidance on all 153 eligible empty-ship decisions across the three seeds. On half- and full-cargo ships, they requested tracking on all 820 decisions. Every empty-ship command stream matched ordinary from launch to landing. The extra time and center error came from the loaded ships.

None of the three repeated-observation actors met the registered test for a benefit from live feedback. Giving each actor launch data and the clock still produced 72/72 landings and saved 56.9, 1.3 and 1.0 kg-equivalent on average at seeds 419, 773 and 947. At seven seconds the median velocity shift between clean and limited histories was 6.30–6.56 m/s across seeds. Across all three repeated actors, the largest corresponding change in the requested velocity increment was 0.089 m/s. No actor switched between tracking and releasing in those matched seven-second comparisons. The tracker itself still responds to motion when it latches and executes a request.

On the 495.135 m uphill route with full cargo and the familiar limit, the seed-419 actor kept issuing small requests through 17 s and entered terminal at 18.00 s. The prior scripted rule requested extra forward speed at 7 s and returned to native guidance at 9 s. It entered terminal at 13.98 s. Both landed. The learned flight took 67.83 s and finished 6.41 m from center. The scripted flight took 47.38 s and finished 0.10 m from center. The explorer opens on this pair.

## Exploratory release after 9 s

On 36 previously studied route/load/history cases at 557, 574 and 605 m, each trained repeated actor flew a paired continuation with compulsory release after 9 s. Each pair matched on the complete pre-9 s command prefix and the available branch state. All actors landed 36/36 with both continuations. Changes below are early release minus the unmodified actor.

| Seed | Fuel | Time | Absolute center error | Changed tapes |
| --- | ---: | ---: | ---: | ---: |
| 419 | -116.51 kg | -4.20 s | -1.46 m | 24/36 |
| 773 | -72.02 kg | -2.90 s | -0.96 m | 24/36 |
| 947 | -101.84 kg | -3.99 s | -1.58 m | 24/36 |

## Next experiment

Keep the state-aware planner and give it a better experiment for learning when to intervene and when to release. At matched boost states, compare continuing native guidance with issuing a short, expiring velocity correction. Let PPO keep observing after a release so it can intervene again if the climb changes. Include slowdowns that first appear later than seven seconds and reserve new route and disturbance combinations before fitting. Keep the mission, fuel, time and precision objective.

The 9 s release was an exploratory intervention on previously studied routes. Its value here supports learning a release decision. An optimal release time across unseen routes remains open. Both training disturbances occurred early, and all scored panel disturbances ended by 7 s. These missions cover one vehicle model, three cargo loads, unobstructed level and uphill pads and a temporary commanded-throttle limit. Physical engine faults, downhill transfers and terrain need their own evidence.

## Evidence and reproduction

All 4,608 training flights are recorded. Replaying every policy sample and optimizer batch from its journal reproduced all twelve final checkpoints byte for byte. Across 2,232 held-out policy and control evaluations, 1,604 distinct scenario/program pairs required independent native proof. Each matched the complete command stream and outcome, passed controller reconstruction and three neutral physics replays, and reproduced the checkpoint or scripted decisions from the independent flight state. No velocity override occurred outside boost. The stock game CLI matched all 24 clean ordinary cases. The maintained development gate passed all 19 checks.

The main checkout retains the complete protocol, draw manifests, build and checkpoint seals, raw flight journals, native proof archives, exact optimizer reconstruction, all paired scores and browser export in `outputs/course-planner/velocity-ppo.B1Vhb8Yv/`. The supplemental release experiment has its own plan and 108 paired comparisons in `diagnostic.json`. Reconstruction counts for the primary panel exclude those diagnostics.

The [native interactive adapter](../examples/coast-ignite-policy/examples/velocity_train.rs), [roster generator](../experiments/course-planner/velocity_ppo_draws.py), [hybrid PPO actor](../experiments/course-planner/velocity_ppo_policy.py) and [fit and flight driver](../experiments/course-planner/velocity_ppo_run.py) are opt-in research tools. The driver accepts a sealed study root, operation and group, such as `train repeated-419` or `panel repeated-419-final`. Fitting requires the locked game binary, training manifest hashes and source bindings in `freeze.json`. Evaluation requires the all-fit seal. Checkpoints restore inference, actor weights and RNG state. The exact training replay starts at initialization and reconstructs optimizer state from recorded flight returns and decisions.

Every fitted flight had at least 2 eligible boost slots. The fitter currently rejects a non-launch training flight with zero policy decisions. Future mission families that can exit before the first slot need explicit handling for that case. During roster creation, an initial registration error left the 1,176 scenario files in place. The final generator byte-compared each saved scenario against its deterministic expectation before completing the manifests. Independent verification found no train/panel distance overlap.
