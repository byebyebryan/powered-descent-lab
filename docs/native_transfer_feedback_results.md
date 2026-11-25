# Transfer RL on the repaired deterministic baseline

**The learned guidance policies performed the flat transfer task close to the repaired deterministic baseline.** All nine policies landed on all 24 scored routes (216/216 learned-policy flights). On the 12 fresh confirmation distances, each policy's mean cost was between 0.20% below and 0.97% above ordinary transfer. Across both panels, the largest single-flight cost increase was 1.56%, on the 1,350 m route. These are measured differences. The frozen protocol specified a superiority test for update timing and did not define a competence tolerance.

The research goal is to learn guidance that reliably reaches the target at reasonable fuel, time and touchdown precision as the route family grows. The deterministic controller gives a reference for those outcomes. A learned policy may fly a different arc successfully. The longer-term question is how much new route-specific engineering each expansion requires. In this study PPO selected among three multipliers on a hand-designed apex rule. The native controller still set up the trajectory, flew the vehicle and landed it. The study establishes competence for that limited decision on flat routes. Live and scheduled policies produced identical actuator commands on all 72 matched seed–distance pairs.

## What flew

The vehicle starts upright at rest on a level pad and must land on the designated target pad. Every arm flies the repaired `transfer_pdg` from commit `b219fa1`. Its takeoff and boost set up the arc, its coast commands zero throttle, and its embedded Terminal PDG takes over at the native terminal boundary. The ordinary controller corresponds to a fixed 1.0 multiplier. The experiment changes only the multiplier on the distance term of the desired apex. The choices are 0.75, 1.0 and 1.25. [Deterministic baseline and phase trace](transfer_suite.md#deterministic-direct-transfer-baseline)

- **Launch-only PPO** sees the route distance once and commits to a multiplier.
- **Scheduled PPO** can revise every half second using launch distance, clock and its own previous request.
- **Live PPO** has those inputs plus current distance remaining, height, velocities, attitude, angular rate and fuel after launch. The three policies receive identical information at the first decision. The native controller applies their requests and owns every actuator command, including the first terminal command.

All nine PyTorch fits started fresh. Each received 192 on-policy flights across 12 batches, with the same distances and rollout seeds across timing arms within each training seed. All 1,728 training flights recorded a successful target landing. Training uses one terminal reward per flight, applied to its sampled decisions. For seed 419, launch made 192 sampled decisions, scheduled made 4,597, and live made 4,598. Equal flight budgets allow the sequential learners more decisions per flight.

The frozen objective prices fuel at 1 kg-equivalent/kg, time from launch at 10 kg-equivalent/s and absolute touchdown offset beyond 0.25 m at 20 kg-equivalent/m. A target landing earns `1 − cost / 3000`. A failure earns −3. A cheaper flight may still land farther from the pad center, so the physical measurements appear alongside cost.

## Baseline qualification

The nominal experiment reproduced the **complete 60 Hz actuator tape**, landed-on-target result, successful mission, fuel and elapsed time from three ordinary simulator runs. In each case guidance stopped accepting requests at the handoff, the native controller applied its first terminal command and Poly did zero work. In an additional check against the repair study’s saved results, all 12 historical evaluation distances and all three anchors matched the exact scenario hash, handoff tick, elapsed time, physical result and mission result. Fuel agreed within 10⁻⁸ kg. The reflected 800 m case also landed. All 27 constant-request comparisons matched across the three policy interfaces.

| Level route | First terminal tick at 120 Hz | Fuel used | Flight time | Absolute pad offset |
| ---: | ---: | ---: | ---: | ---: |
| 400 m | 1,034 | 1,126.33 kg | 41.70 s | 1.48 m |
| 800 m | 1,294 | 1,483.88 kg | 55.00 s | 5.65 m |
| 1,200 m | 1,894 | 1,723.52 kg | 64.89 s | 7.08 m |

On the development anchors the least expensive fixed setting was 0.75 at 400 m and 1.25 at 800 and 1,200 m. All settings landed at every anchor. The lowest average cost belonged to **fixed 1.0**, selected before opening either scored panel.

## Matched flat results

The replication panel reuses 12 route distances from the earlier study. The confirmation panel uses 12 separately declared distances. Each panel has eight distances between training bands and four beyond the training range. Training distances were sampled from 360–540, 720–900 and 1,090–1,230 m. Both panels use the same frozen policies. The earlier study used Poly for terminal guidance in the learned arms and has its own measurements. [Earlier hybrid experiment](flat_transfer_feedback_results.md)

**All 288 scored flights landed on target with successful missions, integrity checks, reconstruction and three neutral replays per flight.** Rows below average the 12 confirmation distances. Positive savings in the following table favor live PPO.

| Confirmation strategy | Fuel used | Time | Absolute pad offset | Cost (kg-equivalent) |
| --- | ---: | ---: | ---: | ---: |
| Ordinary transfer, fixed 1.0 | 1,568.60 kg | 58.67 s | 5.30 m | 2,256.30 |
| Fixed 0.75 | 1,584.02 kg | 59.15 s | 5.38 m | 2,278.10 |
| Fixed 1.25 | 1,565.78 kg | 58.58 s | 5.26 m | 2,251.85 |
| Launch-only PPO, seed 419 | 1,584.02 kg | 59.15 s | 5.38 m | 2,278.10 |
| Scheduled PPO, seed 419 | 1,568.60 kg | 58.67 s | 5.30 m | 2,256.30 |
| Live PPO, seed 419 | 1,568.60 kg | 58.67 s | 5.30 m | 2,256.30 |

| Seed | Live vs launch, replication / confirmation | Live vs scheduled, replication / confirmation | Live vs nominal, replication / confirmation |
| ---: | ---: | ---: | ---: |
| 419 (primary) | +21.41 / +21.80 | 0 / 0 | 0 / 0 |
| 773 | +0.73 / +2.49 | 0 / 0 | +1.07 / +4.45 |
| 947 | +10.21 / +9.90 | 0 / 0 | 0 / 0 |

The two revising arms matched fixed 1.0 on seeds 419 and 947, and fixed 1.25 on seed 773, by full actuator-tape hash. On all eight extrapolation distances across the panels, 1.0 and 1.25 themselves produced identical commands. The distance term for a flat route uses 0.18 times distance and multiplier, capped at 240 m. Both settings hit that cap on these longer routes. The primary launch-only fit committed low on every scored route. Choosing the ordinary 1.0 setting at launch recovered its entire deficit. Even choosing the cheapest of the three fixed settings **in hindsight for each route** would save only 6.89 and 8.78 kg-equivalent per flight against nominal on the two panels. This bounds the gain available to a launch-only selector with this menu. A boost revision can produce a different trajectory. [Apex calculation](../pd-control/src/transfer/mod.rs) · [Default coefficients](../pd-control/src/transfer/config.rs)

The predeclared decision required the primary live policy to preserve landings and save at least 10 kg-equivalent per shared landing against both the scheduled and launch-only fits, with the direction confirmed by at least two seeds. A separate gate required the same savings against the development-selected fixed control. Both gates failed on both panels.

## When did the live request matter?

![Flight paths for the 989 m confirmation route and a timeline of the three policies' requests](assets/native-transfer-timing.png)

On the 989 m confirmation route, live PPO requested 0.75 at launch, switched to 1.0 at 0.5 s before boost, and returned to 0.75 at 10.0 s after coasting began. Scheduled PPO held 1.0. Both entered terminal at 13.32 s and landed at 59.78 s with identical commands. The dotted phase boundaries in the figure come from the live controller's transition markers. The lower launch-only profile enters coast and terminal on its own clock.

Across the two panels, the primary live arm made 49 post-launch changes over 677 decision opportunities. All changes occurred during takeoff or coast. There were zero eligible primary boost revisions for the planned one-interval ablation. State feedback in the deterministic flight controller remained active throughout.

### Same destination and clock, different incoming flight states

On each development distance we forced a low or high setting for the first four seconds. At release the positions differed by 2.94, 2.40 and 4.88 m respectively. We flew all three constant continuations from each state. The table compares the cheapest common continuation with the cheapest continuation per history, giving the two histories equal weight. All 18 continuation flights and all 18 prepared PPO flights landed with complete proof.

| Distance | Best common continuation | Best after low / high start | Value of knowing the history (kg-equivalent) |
| ---: | ---: | ---: | ---: |
| 400 m | 0.75 | 0.75 / 1.0 | 5.55 |
| 800 m | 1.25 | 1.25 / 1.25 | 0 |
| 1,200 m | 1.25 | 1.25 / 1.25 | 0 |

At 400 m, after a low start, holding low cost 1,515.14 and switching to nominal cost 1,527.27. After a high start the order reversed, with 1,590.45 for nominal and 1,601.55 for low. The primary live policy selected nominal during boost after both starts. At 1,200 m it did emit one different post-release request at a common clock tick, when one vehicle was already coasting. The scheduled and live flights still matched in cost for each history. These comparisons distinguish the physical value of revising after an unexpected start from what PPO actually learned.

## Signed-elevation development check

The horizontal distance stays at 800 m. Both pads stay level, with a straight unobstructed slope between their inner edges. Changing the route angle to ±15° changes target elevation by ±214.36 m and the slant distance to 828.22 m. These are scripted development flights. PPO trained and took its scored tests on flat routes only.

The ordinary simulator flew and replayed each of the three scenarios with the saved nominal controller configuration. All actuator commands, events, samples and mission manifests matched their replay. Times include the entire flight.

| Target relative to source | Nominal fuel | Nominal time | Absolute pad offset |
| --- | ---: | ---: | ---: |
| 214.36 m lower | 1,525.79 kg | 57.17 s | 6.80 m |
| Level | 1,483.88 kg | 55.00 s | 5.65 m |
| 214.36 m higher | 1,562.93 kg | 59.67 s | 5.97 m |

The probe held either 0.75 or 1.25 from launch to four seconds and then tried each of the three continuations. For a history to qualify, at least two continuations had to produce different powered boost commands before terminal entry. Both flat and both uphill histories qualified. On the downhill route only the high history qualified. The low history produced identical actuator tapes for all three continuations. The prespecified six-history gate therefore failed. The separate route measurements remain descriptive.

All **21 corrected captures** (three ordinary controls and 18 continuation flights) landed on target, passed integrity, reproduced the controller and passed three physical replays. An independent check compared all three ordinary command tapes against the simulator CLI and all six flat continuation tapes and costs against the separate flat experiment. Every match was exact at command precision. Every recorded setter call preceded the native handoff.

At 800 m the cheapest common four-second continuation was 1.25 on level ground and 0.75 uphill. The uphill low and high starts reached exactly the same position and velocity at release. Their subsequent commands diverged under power when given different continuations, and their cheapest continuation was the same. Downhill, 0.75 was among the cheapest choices for both histories, with all three choices tied after a low start. In all three sampled geometries, knowing the start history would have saved zero beyond the best continuation for that geometry. These are individual development results. The failed six-history eligibility gate precludes a pooled signed score.

The initial probe implementation searched only the first two seconds after release and looked for a terminal label on the embedded landing controller’s phase field. That missed the uphill command divergence at tick 762 and recorded no terminal handoffs. The corrected probe reads the outer controller’s `transfer.phase`, searches through the end of boost, and checks whether terminal entry is due before applying any request on the half-second grid. The uphill nominal controller enters terminal exactly at tick 1,980. The corrected wrapper skips the setter on that tick. The original and corrected attempts are retained separately.

## Retrospective flat competence check

The [generalization plan](transfer_guidance_generalization_plan.md#what-counts-as-progress) defines competence using verified landings and three separate physical margins. Applying those criteria retrospectively to the saved multiplier policies, **each of the nine policies qualified separately on each flat panel**. Each policy landed on all 12 replication routes and all 12 confirmation routes. The reference, fixed 1.0, landed on those same 24 routes. The earlier frozen timing protocol retains its original verdict.

The table shows differences from ordinary transfer on the 12 confirmation routes. Fuel is the percentage difference between paired mean fuel amounts. Time and absolute pad-center error are paired mean differences. Positive means higher fuel use, longer flight, or farther from center.

| Policy | Training seed | Fuel | Time | Pad-center error |
| --- | ---: | ---: | ---: | ---: |
| Launch only | 419 | +0.983% | +0.481 s | +0.079 m |
| Launch only | 773 | −0.103% | −0.066 s | +0.016 m |
| Launch only | 947 | +0.432% | +0.231 s | +0.041 m |
| Scheduled and live, each | 419 | 0 | 0 | 0 |
| Scheduled and live, each | 773 | −0.180% | −0.092 s | −0.036 m |
| Scheduled and live, each | 947 | 0 | 0 | 0 |
| Competence margin | each seed | +5% | +1 s | +0.25 m |

The margins apply to the **panel means**. The largest individual increase in absolute pad-center error across both panels was 0.330 m at 669 m for the launch-only policies. The largest individual fuel increase was 29.53 kg at 1,350 m and the largest time increase was 0.958 s at 1,335 m, both for launch-only seed 419. Both fixed-multiplier alternatives also met all three margins and landed on every route. These flights show how much the shared native executor already accomplished. They supply no measurements for a policy trained on signed elevation or one choosing a physical apex independently.

The [offline scorer](../experiments/course-planner/score_retained_transfer.py) checked 288 scored archives and the saved independent audit of the frozen policies. It validated the panel declarations, archived outcomes, recorded reconstruction and neutral replay proofs. The separate result at `outputs/course-planner/flat-competence.H5WdzkA5/mission-competence.json` in the main checkout contains per-route and per-seed comparisons. To reproduce with the [course-planner Python environment](development.md#course-planner-experiment-checks), pass the retained source directory shown below. The optional output path must be new.

```sh
rtk proxy experiments/coast-ignite/.venv/bin/python -B experiments/course-planner/score_retained_transfer.py /path/to/native-transfer-rl.3ipVD1vb --output flat-competence.json
```

## What to test next

The [current research objective](guidance.md#research-objective-for-learned-guidance) and [next-pass design](transfer_guidance_generalization_plan.md) carry this interpretation forward.

For the next experiment, give the learned layer responsibility for choosing a physical guidance target from vehicle state and destination. A bounded desired apex above the target pad is one simple first action. Keep the native tracking and landing layers as the common executor, and run ordinary transfer alongside the learned policy. Before training, agree on acceptable target-landing reliability, fuel, time and touchdown error. Score per-route outcomes and the worst regressions alongside averages. Actuator-tape equality remains useful for verifying the harness.

Use horizontal distance and signed target elevation as the first two geometry inputs. Reserve combinations for frozen-policy evaluation and recheck the existing flat routes after expanding training. Record which gains came from additional training examples, how much training they took, and which required new guidance rules, observations, or controller changes. That measures the proposed engineering benefit directly. The existing slope captures are scripted diagnostics. A terrain experiment would also need an observation that distinguishes two different intervening ridges with the same start and destination.

The 400 m paired histories remain a useful diagnostic for choosing between launch commitment, one state-informed boost update and repeated updates. The preference reversal shows that incoming state can matter there. A cost saving on this particular pair is a secondary timing question.

## Retained evidence

The flat evidence directory is `outputs/course-planner/native-transfer-rl.3ipVD1vb/` in the main checkout. It contains the exact executable, its 188-file source identity, the research source tree, training batches, nine checkpoints, declarations, receipts and replayable archives. The native library was built from `b219fa1`. The retained Python driver includes this experiment's explicit native-terminal option.

| File within the run | What to inspect |
| --- | --- |
| `protocol.json`, `qualification.json` | Frozen geometry, objective, ordinary command hashes, reflected 800 m pair, fixed-control selection |
| `baseline-replication-check.json`, `native-source-git-check.json` | Repaired results on 15 identical geometries and all 188 native source hashes checked against Git |
| `frozen.json`, `training/` | Checkpoint and selection hashes, draws, sampled actions and per-flight rewards |
| `summary.json` | Separate replication and confirmation metrics, comparisons by seed and range, proof counts and prepared-state findings |
| `receipts/`, `evidence/` | Per-flight requests, action-tape hashes, physical and mission outcomes, complete-episode replay and planner/controller reconstruction |
| `independent-audit/result.json`, `independent-audit/flat-continuations.json` | Independent receipt, replay, training and policy checks, plus separate verification of the 18 continuations |
| `release-diagnostic/result.json` | Six continuation cells per development distance, costs, archive hashes and neutral replay counts |
| `plot_timing.py` | Generates the 989 m figure directly from three retained captures |

An independent audit loaded the nine frozen policies and reproduced all 6,493 logged request opportunities from archived pre-decision observations, including the held launch choices. Every request matched. It also reproduced the sampled distances, rollout seeds and rewards across all 108 training batches.

The main analysis covers 316 sealed flights with 948 neutral replays, including 10 qualification and 18 prepared-policy flights. The subsequent 18 flat continuation captures add 54 neutral replays. The 1,728 training episodes are a separate denominator. For a fresh run, the study's `freeze --native-reference <ordinary-suite>` option binds the three ordinary simulator tapes. The stages then run in order through qualification, training and evaluation. [Study driver](../experiments/course-planner/transfer_update_study.py) · [Paired analysis](../experiments/course-planner/transfer_update_analysis.py)

The signed protocol, source and 21 corrected captures are in `outputs/course-planner/signed-elevation-20261124-corrected/`. The original harness diagnostic is preserved in `signed-elevation-20261123/`. The independent comparisons against CLI and flat tapes are under `ordinary-signed/` and `independent-audit/signed-continuations.json` inside the flat evidence directory.
