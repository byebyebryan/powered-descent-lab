# Learned flight guidance · December 7 handoff

**The flat airborne approach pass is closed. The next proposed experiment is a short, state-informed correction during native boost on a pad-to-pad mission.** The December 7 reviews used saved flights. No policy has been trained or flown with the proposed late slowdown. [October–December RL retrospective](learned_guidance_retrospective.md) · [Checkpoint report and handoff plot](http://starship:8787/reports/89f7b909601dbb3abcc7f5b1b83c58f1fdd672c7a71f72dbaf618174acdd0b2a/) · [Wide evaluation flight browser](http://starship:8787/reports/9df58f059d9e05f51ab1ccc92a86c43ecc42ef1fa5b404d4a38241181ac5bdfe/report.html)

## Start a new thread here

Use branch `experiment/course-planner`. On Starship its worktree is `/home/bryan/code/powered-descent-lab-course-planner`. The retained flight archives live in the **sibling main checkout**, under `/home/bryan/code/powered-descent-lab/outputs/course-planner/`. A Git checkout contains the study source, results notes and [40-route measurements](learned_guidance_handoff_measurements.json). The original policies, runtime bindings and full flight captures have separate on-disk identities below.

> Resume the Lunar Lander research on `experiment/course-planner`. Read the October–December retrospective, then the loaded-boost results and the proposed experiment below. Design the smallest paired comparison that can show whether observing a late slowdown changes a useful boost decision. Compare native continuation with one expiring correction on each climb, through landing. If the same choice works across histories, retain it and close the timing comparison. If the useful choice changes, plan the sealed live-versus-clock evaluation. Keep native boost exit, coast and terminal landing.

The long-term question is whether the ship can reach a target and land from varied recoverable ground and airborne states as geometry, mass and eventually terrain change. Comparable reliability, fuel, time and placement can be a success. The proposed engineering benefit is extending the task with less new guidance logic. Separate zero-shot performance of a frozen policy from expansion after refitting. [Research objective](guidance.md#research-objective-for-learned-guidance)

## What to carry forward

Use the [cross-study comparison](learned_guidance_retrospective.md#what-changed-across-the-experiments) for the landing counts, denominators and control ownership. Keep the native phased controller as the pad-to-pad reference, the script and frozen student as airborne references, and the early contact and braking cases as regression evidence. The whole-flight imitation checkpoints remain a separate path. Before further PPO updates, verify that the trainer reproduces the qualified low-noise sampler and its applied action probabilities. [Whole-flight reopen gate](learned_guidance_closeout.md#whole-flight-reopen-gate)

The frozen approach student is **supervised imitation**. Every half-second, imitation pilot seed 419 chooses coast or a velocity request. For eligible powered downward requests, the study supplies the vertical speed (20 m/s for apex, 14 m/s for toward-moving descending starts). The student selects horizontal velocity from pad offset, targetward velocity, vertical velocity and foot clearance. The tracker commands thrust and attitude at 60 Hz. The student disarms on the first descending decision at or below 60 m or yields to native ownership. The live handoff and settled Terminal PDG finish the flight. The experiment supplied the starting family and vertical preset. [Student design and independent test](terminal_entry_lateral_student_results.md)

The wide roster had 48 nominal and 48 shifted scored starts, eight in each group. It varied distance, clearance/speed and cargo on flat terrain. The 528 captures comprise 96 starts × five arms and 24 coverage probes × two fallback arms. They passed integrity, reconstruction, complete replay and three neutral replays each. All 24 fallback pairs agreed. The six pad-rest probes crashed on their first physics tick under standalone Terminal PDG. The working pad-launch comparison uses phased `transfer_pdg`. Preserve the 3.77 m and 2.06 m shifted far-descending overshoots as regressions. Eight starts per group give limited evidence about rare failures. [Wide results and regressions](terminal_entry_lateral_wide_results.md#far-descending-precision)

## What the real transfer handoff looks like

The native pad-to-pad controller owns takeoff, boost, any coast and the switch to its embedded Terminal PDG. Readback of its **first terminal command** gave the following results. The four bounds come from the 2,323 requests at which the frozen student actually operated in the wide study. They describe the sampled states. Flight competence beyond those ranges remains unmeasured.

| Measured opportunities | Mixed-start pad panel | Repaired flat transfers |
| --- | ---: | ---: |
| Verified native pad-to-pad landings examined | 16 | 24 |
| Actual handoff above 60 m | 16 | 24 |
| Descending above 60 m on a half-second tick before handoff | 7 | 10 |
| Within all four observed ranges at the handoff | 0 | 0 |
| Within all four on any earlier half-second tick | 0 | 0 |
| Within all four later, under terminal control | 16 | 24 |

On 39/40 missions the targetward speed at handoff exceeded the observed student maximum of 30.08 m/s. Every pre-handoff sample that was descending above 60 m occurred in coast. Five of the 16 mixed-start pad cases went directly from boost to terminal. Thus inserting the student after coast would change command ownership. The readback did not test how it would fly there. Any later trial inside terminal control needs a declared action interface, an observable choice of vertical target, and matched native pass-through, scripted and learned continuations from the same prefix. [Per-route measurements and capture hashes](learned_guidance_handoff_measurements.json)

## Proposed next experiment

The loaded-boost study supplies a physical reason to observe the flight. At the same cargo and geometry, the best scripted maneuver sometimes changed after a slowdown. All twelve PPO fits and both scripts landed 72/72 held-out missions versus 62/72 for ordinary phased transfer. All ten native misses were fully loaded level transfers. Every fit exceeded at least one registered cost margin. At seven seconds the matched histories changed median velocity by 6.30–6.56 m/s, while the largest change in a repeated policy's requested increment was 0.089 m/s. The scored slowdowns had ended by seven seconds. Forced release at nine seconds improved all three mean costs on an exposed 36-case diagnostic. Those cases can support regression comparisons. [Scripted feasibility](boost_velocity_feasibility.md) · [Boost PPO and release diagnostic](boost_velocity_ppo_results.md)

1. **Establish a choice before training.** Use paired clean and delayed-slowdown histories with identical starting route, cargo and fuel. Sample while native still owns boost. Within each history, fork the same actual state, held command, fuel and clock. Compare ordinary native continuation with a short velocity correction that expires. Record the first changed actuator command, whether native exited boost before the intervention, and the verified mission outcome, fuel, time and absolute placement. Look for a reproducible change in which continuation is useful across histories. If one action suffices throughout development, keep it as the benchmark and end the timing test there.
2. **If the choice matters, compare planners on sealed fresh missions.** Include ordinary phased transfer, the script, a launch/clock controller and a policy with live flight observations. Compare that same frozen policy when supplied only launch information and time. Hold the action, tracker, current-mass physics and native phase ownership common. Let the policy monitor the flight between interventions. Reserve unseen route/load/disturbance combinations before fitting and retain the clean, early-limit and full-cargo regressions.
3. **Decide what passed.** Report physical target landing, mission success, capture integrity and complete replay per flight. Count native successes lost and native misses recovered separately. Start from the existing paired competence margins of +5% fuel used, +1 s time and +0.25 m mean absolute center error, report the shared denominators and inspect the tails. Score live-observation value separately. On the next expansion, compare the frozen model first, then record new examples, simulator cost, hand-written rules and retained performance after training. An unknown outcome from a starting state stays distinct from demonstrated impossibility.

## Locate and verify the retained evidence

Paths in this table are relative to the Starship evidence root above. The [checksum manifest](learned_guidance_retained.sha256) binds 23 files, including the seed-419 pilot, student, native executable, input seals, independent scoring and the earlier boost result. The December 7 Git record and the published measurements share SHA-256 `9461cbea1d9d98fbd78583375d66c2f4f91fe3de746e529c7105f505af69ec36`.

| Retained directory | Contents needed when resuming |
| --- | --- |
| `entry-lateral-wide.jyoDxLwi/` | Authoritative `sealed-roster/input-seal.json`, `study-seal.json`, `test/flights.json`, `readback.json`, `independent-scoring.json` and `teacher-parity.json`. The study seal binds the checkpoint, pilot, native runner, source and scoring rules. Use the sealed roster for the 120 flown scenarios. |
| `entry-lateral-student.6Xnhbzm2/` and `whole-motion-reflection.PVdcYk3k/` | Exact student `train/checkpoint.json` (SHA-256 `9c3e4ab226ebf9da29aaf9778917a8d802e546614f3f1a6e5c026a94defacdd5`) and pilot `fit/original-419.pt` (`e2726c25229f21bc0b50ee11e4cf1a35b2a6afc7516567e2e19e1377c92171e2`). The student’s own `test/study-seal.json` binds the fitted checkpoint to the pilot and native runner. Full hybrid re-execution also uses the imitated pilot code and native binary named in the wide study seal. |
| `live-terminal-handoff.qFhoIkRj/` and `native-transfer-rl.3ipVD1vb/` | The 16 native pad captures under `fresh-final/results/` and 24 fixed-1.0 transfer archives from `heldout.json` and `confirmation.json`. The committed readback lists their individual relative paths and hashes. |
| `rl-direction-review.Ulhd5x2U/` | Original readback script, export, chart sources and verified publication receipt for the December 7 overview. The published report and the local export both link the standard flight browser. |
| `rl-progression-review.suCQkdHP/` | Full [October–December browser retrospective](http://starship:8787/reports/8592032afd09a0ee875c9bb49dfcfb7bfc9babd4c3772c98cb54242059267e1d/). Open `export/index.html` locally if the cached snapshot is unavailable. `sources.json` identifies the 21 study extracts, `verify_evidence.py` reads the saved airborne and wide results, and `publication-receipt.json` identifies the verified snapshot. |
| `velocity-ppo.B1Vhb8Yv/` | Earlier boost protocol, checkpoint hashes, matched training and evaluation records, campaign drivers and `diagnostic.json` for nine-second release. Use the [boost driver](../experiments/course-planner/velocity_ppo_run.py) and the [native training example](../examples/coast-ignite-policy/examples/velocity_train.rs) to inspect the current action and ownership. |

The exact earlier flight runners also use `whole-motion-imitation.S1r32khy/option.py` and `game.py` and the frozen source layout under `whole-motion-ppo.PKEhnc5z/frozen/`. The archived teacher and mixed-motion policy have byte-identical branch copies. Preserve the old paths for replay. For new boost design, the [timed probe](../examples/coast-ignite-policy/examples/velocity_probe.rs) supports boost-only pulses and throttle limits. The interactive training example currently offers windows at 4–5 s and from 7 s in two-second steps up to 18 s. A native phase change ends a window early.

With the archives available, check the retained identities and reproduce the 40-route summary from the research worktree. These commands read saved flights and write a new JSON file. They need standard-library Python 3.12. On a fresh clone without the captures, the committed JSON can be inspected directly.

```sh
evidence_root=/home/bryan/code/powered-descent-lab/outputs/course-planner
manifest="$PWD/docs/learned_guidance_retained.sha256"
(cd "$evidence_root" && rtk proxy sha256sum --check "$manifest")
readback_dir="$(rtk proxy mktemp -d)"
rtk proxy python3 -B experiments/course-planner/read_native_handoff_states.py \
  "$evidence_root" "$readback_dir/handoff.json"
rtk proxy cmp docs/learned_guidance_handoff_measurements.json "$readback_dir/handoff.json"
```

For code validation use the [development gate and course-planner Python checks](development.md#course-planner-experiment-checks). No training or new roster is needed to review this checkpoint.
