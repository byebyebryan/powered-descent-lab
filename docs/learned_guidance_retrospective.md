# What the lander learned to control

December 7, 2026 · Powered Descent Lab Lunar Lander simulation

Use bounded learned guidance over deterministic flight control as the main research path.
Keep the mixed-start whole-flight pilot as a separate experiment. Across these studies,
the clearest reinforcement-learning result is an ignition decision. The strongest frozen
approach result comes from supervised imitation. Whether new training can absorb additional
mission complexity with less hand-written guidance is still the open engineering question.
[Browser retrospective and matched comparisons](http://starship:8787/reports/8592032afd09a0ee875c9bb49dfcfb7bfc9babd4c3772c98cb54242059267e1d/) · [Next-thread handoff](learned_guidance_thread_handoff.md#start-a-new-thread-here)

## What changed across the experiments

These studies changed the starting states, the actions available to the pilot and the work
done by the native controller. Each comparison below uses its own population. The
historical results come from the recorded physical, mission, integrity and replay checks
for each completed campaign. Training summaries and withheld evaluations are identified separately.

| Study | What the pilot owned | Outcome and interpretation |
| --- | --- | --- |
| October procedural flight | PPO commanded throttle and attitude after a supplied upright launch. | Nine allocations used 72,032,256 transitions. Each selected final-design seed landed 0/2,048 held-out missions. The reflected incumbent landed 1,973/2,048. The later 12-fit curriculum and control-interface comparison also found zero target successes on its recurring panels. Broad validation and stress flights were withheld. [Procedural results](procedural_learning_results.md) · [October experiment ledger, E01–E02](http://starship:8787/reports/8592032afd09a0ee875c9bb49dfcfb7bfc9babd4c3772c98cb54242059267e1d/source/early.html) |
| October contact and braking | Policies first learned one-dimensional control, then had to coordinate throttle and steering. | Four packages achieved 3,072 one-action confirmations on 256 shared inputs. All 12 two-action fits missed the contact gate. In a later joint-control study, PPO seed J-7601 landed 48/48 fresh vertical arrests versus 8/48 for the best fixed baseline, but 0/48 lateral and 0/48 combined corrections. On the original airborne suite all six final fits landed 0/280 scored inputs. [October ledger, E05 and E28](http://starship:8787/reports/8592032afd09a0ee875c9bb49dfcfb7bfc9babd4c3772c98cb54242059267e1d/source/early.html) |
| Prepared airborne arcs | PPO chose when to ignite. The study supplied a target-directed arc and touchdown time. Poly planned and flew the landing burn. | One validation-selected checkpoint landed 589/600 fresh arcs versus 446/600 for the selected fixed delay. PPO recovered 146 delay misses and lost three delay successes. Elsewhere, better deterministic timing saved 20.45% fuel on 60 exposed starts and left only 0.21% additional mean savings even with hindsight choice from the arrival menu. The team stopped before fitting that selector. [Ignition](rl_coast_ignite_execution.md) · [Arrival timing](arrival_timing_selection_execution.md) |
| Airborne course correction | A policy requested a change in lateral footprint or crossing time. A deterministic executor checked the maneuver and its landing continuation. | All nine arms landed the same 143/144 fresh starts. Primary sequential PPO saved 18.0 kg and 0.86 s per shared landing versus direct Poly. A fixed lateral request saved 61.2 kg and 2.70 s. A native recovery repair then brought every arm to 144/144 on those exposed starts. [Fresh selection](airborne_selection_results.md) · [Repair](airborne_late_recovery.md) |
| Pad-to-pad transfer and loaded boost | PPO selected an apex or temporary velocity request. Native transfer owned takeoff, boost exit, coast and terminal landing. | Live and scheduled apex revisions produced identical actuator commands on 72/72 matched seed–route pairs. In loaded boost, all 12 fits and both scripts landed the 72 held-out missions versus 62 for ordinary transfer. Two seeds achieved 72/72 before training. The third recovered all ten misses. Every fit exceeded at least one physical cost margin, and the repeated-observation actors gained little from seeing the changed climb. [Repaired transfer](native_transfer_feedback_results.md) · [Loaded boost](boost_velocity_ppo_results.md) |
| Mixed-start whole flight | One pilot requested coast or world velocity twice a second through touchdown. A 60 Hz tracker commanded thrust and attitude. | Exploratory PPO saw no target landings in 4,800 training flights. Later supervised imitation landed 187/240 trials on 80 fresh parents across three seeds. Native terminal takeover raised that to 231/240. A clock-based handoff landed 230/240, and stock landed 78/80 distinct parents. With the original exploration noise even a competent scripted pilot went 0/30. [PPO and noise controls](mixed_motion_ppo_results.md) · [Fresh handoffs](live_terminal_handoff_results.md) |
| Frozen airborne approach | The supervised student chose a horizontal velocity request. Imitation pilot 419 chose power or coast, the study supplied the family-specific descent speed, and the tracker and native terminal controller executed the approach and landing. | Student and scripted teacher each landed 96/96 fresh flat airborne starts across 12 groups. The original pilot with the same preset landed 94/96 and same-terminal stock landed 95/96. On the 95 shared stock landings the student used 26.21% less fuel, took 7.64 s less and averaged 0.123 m less absolute center error. The teacher shared those gains. The 24 additional fallback probes did not exercise the student. [Student fit](terminal_entry_lateral_student_results.md) · [Wide evaluation](terminal_entry_lateral_wide_results.md) |

## What we can carry to a new mission

- **Competence.** A different flight path can succeed if it reaches the target safely with
  reasonable fuel, time and precision relative to competent native guidance. The frozen
  student met that standard across new offsets, speeds, clearances and loads in two flat
  airborne families. The experiment supplied the starting family and vertical preset.
  Whole-mission competence from arbitrary starts and around terrain remains open.
- **Value of observing the flight.** A live policy can land even when a launch choice or
  a schedule would produce the same commands. The loaded-boost scripts showed that two
  climbs at the same load and geometry can favor different maneuvers. Testing the same
  fitted actor with live state and with launch information plus time isolates what the
  later observations buy. [Scripted boost feasibility](boost_velocity_feasibility.md)
- **Cost of expansion.** The signed-elevation experiment compared mixed training with
  equally budgeted extra-flat training from the same checkpoints. It added no
  route-specific guidance rule and retained flat competence. Flat-only and untrained
  actors already passed the elevation-group margins, so the comparison could not establish
  a training advantage on the expansion. For a harder expansion, score the frozen model
  first, then record retained missions, training and simulator cost, labels, observations,
  and hand-written changes and effort on both paths. [Physical-height comparison](physical_reference_mixed_results.md)

## Where to resume

The first deliverable is a paired development comparison during native boost. Determine
whether a delayed slowdown changes which continuation is useful before allocating training.
The [handoff](learned_guidance_thread_handoff.md#proposed-next-experiment) gives the
controls, scoring, stopping condition and saved evidence. The late slowdown has not
been flown. Reopening whole-flight PPO has its own [exploration and optimizer check](learned_guidance_closeout.md#whole-flight-reopen-gate).

The browser retrospective includes extracts of the October direct-control ledger.
On Starship its source is `docs/rl_experiment_history.md` in the sibling main checkout
(SHA-256 `97d281cf22e160e58218ea962b4f4f994d77dfc3a9554920adb288ed86c69a64`).
The local historical branch also contains the original curriculum result, readable with
`rtk proxy git show dev/rl-v2-20261012:docs/rl_overnight_results.md`.
The [retirement record](rl_code_retirement_results.md) describes what survives from the
old direct-control worktree. The later course-planner checkpoints and flight archives
have separate [locations and checksums](learned_guidance_thread_handoff.md#locate-and-verify-the-retained-evidence).
