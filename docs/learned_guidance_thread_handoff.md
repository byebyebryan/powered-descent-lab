# Learned flight guidance · December 7 handoff

**Close the flat airborne approach pass. Keep the frozen student, scripted teacher and native controller as references. The next proposed experiment is a short, state-informed correction during native boost on a pad-to-pad mission.** The December 7 review read existing flights. No policy has been trained or flown with the proposed late slowdown. [Checkpoint report and handoff plot](http://starship:8787/reports/89f7b909601dbb3abcc7f5b1b83c58f1fdd672c7a71f72dbaf618174acdd0b2a/) · [Standard flight browser for the wide evaluation](http://starship:8787/reports/9df58f059d9e05f51ab1ccc92a86c43ecc42ef1fa5b404d4a38241181ac5bdfe/report.html)

## Start a new thread here

Use branch `experiment/course-planner`. On Starship its worktree is `/home/bryan/code/powered-descent-lab-course-planner`. The retained flight archives live in the **sibling main checkout**, under `/home/bryan/code/powered-descent-lab/outputs/course-planner/`. A Git checkout contains the study source, results notes and [40-route measurements](learned_guidance_handoff_measurements.json). The original policies, runtime bindings and full flight captures have separate on-disk identities below.

> Resume the Lunar Lander game research on `experiment/course-planner`. Read this handoff and the loaded-boost results. Design a paired development comparison of native continuation and one expiring boost correction after matched normal and delayed-slowdown climbs. First establish that the observation could change a useful decision. Keep native boost exit, coast and terminal landing. A later frozen-policy test should measure mission competence, then what extra training and hand-written changes were needed to extend it.

The long-term question is whether the ship can reach a target and land from varied recoverable ground and airborne states as geometry, mass and eventually terrain change. Comparable reliability, fuel, time and placement can be a success. The proposed engineering benefit is extending the task with less new guidance logic. Separate zero-shot performance of a frozen policy from expansion after refitting. [Research objective](guidance.md#research-objective-for-learned-guidance)

## What to carry forward

| Experiment | What the evidence supports |
| --- | --- |
| Airborne corrections over Poly | All nine arms shared 143/144 fresh landings. A native recovery repair brought all nine to 144/144 on those same starts. Fixed lateral correction saved more fuel and time than the primary PPO. [Airborne repair](airborne_late_recovery.md) |
| Launch choice versus later updates | All nine multiplier PPO policies landed all 24 flat routes over repaired native transfer. Live and scheduled revisions produced identical commands on 72 matched seed–distance pairs. With a physical height target, even the three untrained actors landed the 72 level and signed-elevation routes. [Flat comparison](native_transfer_feedback_results.md) · [Physical height comparison](physical_reference_mixed_results.md) |
| Mixed-start whole-flight control | The velocity-or-coast interface can fly from pad or air. Early exploratory PPO landed zero of 4,800 training flights. Later imitation pilots landed 187/240 on 80 fresh starts across three seeds. Native terminal takeover raised that to 231/240, versus 230/240 for a clock-based switch. Stock landed 78/80 distinct starts. Retain the whole-flight path with its low-noise optimizer check before further training. [Matched whole-flight studies](learned_guidance_closeout.md#whole-flight-reopen-gate) · [Fresh handoffs](live_terminal_handoff_results.md) |
| Frozen airborne approach | Student and scripted teacher each landed 96/96 fresh flat starts, the original pilot with the same descent target landed 94/96, and both stock arms landed 95/96. All 12 registered groups passed. Across 95 shared landings the student used 26.21% less fuel, took 7.64 s less and averaged 0.123 m less absolute touchdown error than stock with the same terminal settings. The teacher shared those gains. [Wide evaluation](terminal_entry_lateral_wide_results.md) |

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
