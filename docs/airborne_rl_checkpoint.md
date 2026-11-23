# Airborne RL above Poly Landing

November 21, 2026 · `experiment/course-planner` · flat, retrograde airborne approaches in the native 2D simulator.

**The controller repair is the dependable gain.** Immediate Poly landed all 102 retained starts after the repair, up from 91. **A learned planner can improve the approach.** On the same starts, the primary sequential PPO policy saved 23.9 kg and 1.2 seconds on average. Across the 54 starts in the three shifted families it used 4.1 kg more on average. The remaining question is whether the policy can recognize useful corrections across fresh arrival conditions. The 102 starts are now regression cases.

## What the planner learns

At each eligible half-second tick, the policy observes the live vehicle state, its position relative to the pad, the projected ballistic crossing, and whether a correction has been used or rejected. It can coast for another interval, commit to Poly, or request a change in lateral footprint, crossing time, or both. The request changes a prediction from the current state. It gives the executor an objective without requiring a particular pitch or brake duration.

The native catalog records profile-specific IDs. The executor folds equal command tapes at the same cutoff together and verifies that their predicted handoffs agree. It shortlists up to six distinct reached candidates and takes the first whose forecast lands. When direct Poly also lands from that state, the candidate must be within 10% of its fuel and within 25 m of both its overshoot and reverse travel. Admission forecasts an immediate Poly handoff. A later planner decision can still change the flown result. An accepted correction owns the commands until its end. The sequential planner then sees the actual handoff state. A rejected request consumes a planner interval, and at most one correction can be applied in this experiment. Once committed, Poly owns any coast it selects, the landing burn, recovery and touchdown. Physics runs at 120 Hz and commands at 60 Hz on the original flight clock. [Session design and ownership](../experiments/course-planner/sequential-rl-design.md)

The final training pass used the completed flight as feedback. Successful target-landings scored fuel used plus 10 kg-equivalent per second from planner exposure and 20 kg-equivalent per metre of pad-center error beyond 0.25 m. PPO received `1 − cost / 3000` on success and `−3` on failure. Overshoot, reverse travel and simulation work were measured separately. All six policies used 384 training episodes each. The one-decision comparison used the same arcs, offsets, objective and training budget, with one choice at exposure. [Terminal objective and paired metrics](../experiments/course-planner/landing_objective.py)

## What changed the conclusion

| Question | Measured finding | Consequence |
| --- | --- | --- |
| Can timing alone be learned? | On prepared, target-directed arcs with a supplied touchdown time, learned ignition produced 589/600 verified target landings versus 446/600 for the selected delay heuristic. Typical fuel gains from timing alone were small in the later timing sweep. | Keep this narrower task as evidence that the planner/controller split can work. [Ignition](rl_coast_ignite_execution.md) · [Timing and fuel](rl_coast_ignite_efficiency_execution.md) |
| Does reaching a local goal yield a better landing? | Prepared arrival goals could be executed reliably in a bounded composition test. Other proposed arrivals reached their local target and still lacked a feasible Poly continuation. | Score the whole flight and forecast the handoff. [Arrival composition](arrival_composition_execution.md) · [Planning results](arrival_planning_execution.md) |
| Was the failure an angle limit? | Changing Poly's timing recovered landings. The tested positive horizontal bias failed its prospective value gate. A separate scripted prefix cut flyback on one physical approach and its mirror. | That witness established a better path on that approach. The cause of flyback and the useful duration depend on the entry state and the available landing plans. [Poly shape study](poly_braking_shape_results.md) |
| Could learned braking transfer? | A learned policy removed one witness's 218 m overshoot and used 651 kg versus 1,438 kg for direct Poly. Other studies missed opportunities, intervened on clean arrivals, or lost landings. An abstention threshold helped selectivity but missed qualification on 84 fresh starts. A partial-benefit refit lost three shifted landings. | Keep the direct controller as the primary comparison. Use fixed braking to reveal available improvement. |
| Can RL ask for a course change while the controller flies it? | The first executor reached its nominal local goals but missed the quality/diversity criterion. Checking full Poly continuations yielded 72 verified captures, including comparable alternatives on all eight hard starts. A two-level decision tree later failed calibration and its held-out set stayed closed. | Use the continuation-aware executor. Keep the fitted tree as a diagnostic comparison and PPO as the learned policy under test. |
| Did PPO learn when to act? | The first one-decision PPO missed comparability across all shifts. The first sequential screen closed before training. With more approach time the three trained sequential seeds then chose direct Poly on every evaluation start. With the final landing objective, 49/72 development starts showed a useful correction and only 4/72 a useful delay. On the initial controller, the primary landed 47/48 familiar and 44/54 shifted starts. Only seed 773 met all declared transfer margins. | Learning the choice of correction is plausible. Evidence for useful learned waiting remains sparse. The reward and sampled population both changed between studies, so the outcome cannot be attributed to reward alone. |

One exposed flight shows why a fixed brake direction was a poor contract. On Mission 24 a 0.5 s horizontal brake produced zero overshoot while retrograde braking overshot by about 306 m. At 2 s horizontal braking overshot by 658 m while retrograde produced zero overshoot. The direction that worked depended on maneuver duration even on this single approach. The two direction sweeps are retained under `rl-partial-benefit/diagnostics/`.

### Why repair the baseline first?

Mission 68 (`transfer-faster-steep-01`, late exposure) arrested descent and then exhausted the landing search. Its upright hold carried it away until timeout. The `dd6ad64` repair tests a short braking continuation from that arrested state, checks for a subsequent landing plan, then replans from the actual handoff. The existing safe hold remains available when the bounded search cannot establish a continuation. All 91 previous successful outcome records matched exactly. Eleven late starts gained landings, with matching commands up to the post-arrest intervention. The repair study sealed 13 candidate trajectories. The subsequent PPO comparison sealed every arm on every start. [Direct recovery mission tree](http://starship:8787/reports/f67b10c65b83f31474692c2bcf92c7c2b6e7f68dca698195b0b909d3c7728257/report.html)

### Frozen policies after the repair

The comparison reused 34 physical arcs at three exposure times. The familiar cohort has 16 arcs (48 starts), the shifted cohort 18 arcs (54 starts). All eight strategies landed 102/102. Values below are paired mean differences from immediate repaired Poly. Negative fuel and time values are savings. Work is the ratio of mean charged simulation steps to direct Poly, including forecasts.

| Strategy | Applied corrections / 102 | All fuel Δ kg | All time Δ s | Shifted fuel Δ kg | Shifted time Δ s | Work × |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Immediate Poly | 0 | 0 | 0 | 0 | 0 | 1.00 |
| Fixed crossing-time request | 102 | −75.2 | −3.6 | −72.9 | −3.5 | 3.75 |
| One-decision PPO 419 | 101 | −76.6 | −3.5 | −63.1 | −3.0 | 3.46 |
| One-decision PPO 773 | 102 | −69.1 | −3.3 | −62.7 | −3.2 | 3.66 |
| One-decision PPO 947 | 50 | −1.4 | −0.2 | +0.8 | −0.2 | 2.02 |
| **Sequential PPO 419 (declared primary)** | **60** | **−23.9** | **−1.2** | **+4.1** | **−0.1** | **2.32** |
| Sequential PPO 773 | 91 | −75.8 | −3.6 | −73.1 | −3.5 | 3.54 |
| Sequential PPO 947 | 10 | +56.2 | +2.2 | +106.0 | +4.1 | 1.18 |

Direct Poly averaged 1,403.0 kg and 44.84 s from exposure. The primary had 19 material wins and 20 material losses at the study threshold of 10 kg-equivalent. It never waited. None of the three sequential policies showed a measured material gain from delaying a correction. Seed 773 often obtained the benefit of the fixed request, while 947 could make a flight considerably more expensive. Millimetre-scale touchdown errors gave the accuracy term little leverage here. No policy was retrained after the repair.

On Mission 68, repaired direct Poly used 2,408.5 kg, landed 80.8 s after exposure and reached 1,763 m beyond the pad edge. Sequential 773, one-decision 419 and the fixed request each used 2,194.1 kg, landed in 71.4 s and reached 1,333 m beyond the edge. Primary 419 handed straight to Poly. The saved 214.4 kg shows why an approach planner could matter even with reliable local recovery. The remaining 1.33 km of overshoot shows what this intervention actually achieved.

## Evidence for continuation

The repository worktree contains the study code. The retained evidence on Starship lives under `/home/bryan/code/powered-descent-lab/outputs/`. Paths below are relative to that directory. Frozen binaries, source trees, inputs and captures have absolute-path bindings. Retain their recorded locations for native replay. A fresh build from this checkpoint has its own source identity.

| Evidence root | What to open or preserve |
| --- | --- |
| `course-planner/rl-vs-repaired-poly.3ANfhXwH/` | **Current RL comparison.** `result.json` contains the eight arms and family/phase breakdowns. The two outcome tables link to the 816 archives and decision traces. `comparison-protocol.json` identifies the 23 bound inputs and evaluator. `evidence-audit.json` records 816 archive hashes and 2,448 neutral replay passes. `evaluate.py` and `audit.py` are the exact run-specific scripts. The result SHA-256 is `6f00ec5ce524bdba8b72ebb8fa5b446073eabffa0a25bca06996f8c05cdc6170`. |
| `course-planner/post-arrest-recovery.hfSG9krm/` | `acceptance.json`, `saved-hold-entry.json`, `matrix/candidate-frozen-runtime-20261121/`, `source/` and `frozen/` bind the baseline repair. The frozen module SHA-256 is `9daf0bf658938c24b3c859cccca475d348a9280a7af0d349e3c4cdcd071014c5`. Its identity file lists 187 sources. The HTML tree above shows the old and repaired direct controller. |
| `course-planner/handoff-value-ppo.UM6eCBgc/` | Original training protocol, input scenarios, implementation, rollouts, development capability screen, six frozen weights, outcome tables, captures and audit. `policies.json` SHA-256 is `2d587933c786bdb7dd1c289ff7bc3b1cec03d7584372d774c3db9c8ffd6e6354`. Its report uses the controller **before** the repair. [Original PPO mission tree](http://starship:8787/reports/46b6d6d2c435ca185d5c2e13ec10e3c222a9d7498653dd77797d132989665756/report.html) |
| `course-planner/sequential-ppo-replay.mUWo94KY/` and `approach-course-correction/20261120T091248Z-continuation/` | Frozen original runtime, source, scenario template, and exposed parity record used by the training protocol. The sequential run also retains the earlier all-direct result. Preserve inputs named in the respective protocols for reconstruction. |

For a fresh thread on Starship, open
`/home/bryan/code/powered-descent-lab-course-planner` for source and roadmap
work. To inspect the paired run without starting the simulator, from the
**main checkout** use:

```sh
rtk proxy jq '.combined.direct_comparison["sequential-419"]' \
  outputs/course-planner/rl-vs-repaired-poly.3ANfhXwH/result.json
rtk proxy jq '.rows[] | select(.origin == "transfer-faster-steep-01" and .phase == "late")
  | .strategies | map_values({first: .steps[0].action, outcome: .outcome})' \
  outputs/course-planner/rl-vs-repaired-poly.3ANfhXwH/transfer-outcomes.json
```

The columns in the summary table above can be recovered from
`.combined.strategies` and `.evaluations.transfer.groups.all.strategies`.
The weights and 102 exposed starts are useful for regression. New scientific
claims need their own prospective comparison.

### Source checkpoint and review

The repair is `dd6ad64`. The seven native session, manifest and dependency
files in `7349b52` and the 19 Python study and test files in `606debf`
match their copies in the retained repair source tree byte for byte. The
frozen binaries and their identity files still establish which build actually
flew. The maintained experiment keeps the historical tree and one-decision
runners because old protocols bind those implementations and the one-decision
policy supplies a matched comparison.

The native review traced live stepping, preview forks, work charging and
replay. A preview keeps the original clock and receives a copy of the live
state. Only an admitted prefix can run on the live episode, where the command
hash and actual handoff are checked again. The checkpoint cleanup also checks
the Python evidence path on optimized interpreters and rejects malformed
action indices before they can select a request. New temporary captures use
the system temporary directory, configurable with `TMPDIR`. As a checkpoint
regression, the cleaned Python code ran Mission 68 late using the frozen
repaired native runtime and weights for seeds 419 and 773. Both complete
outcomes, policy traces and command tapes matched the saved flights exactly,
including three neutral replays per capture.

The reporting commit `c008427` retains per-run thumbnails in the compact
comparison and a shared scale for recorded-time inspection. The group camera
keys include cohort (or population), physical input hash and occurrence. A
focused study now reads each capture once for camera and speed ranges before
rendering its detail view. The two published editions above retain their
original evidence and presentation.

The wrap-up passed all 19 repository development checks and all 31
course-planner Python tests. A read-only audit rehashed the 23 comparison
inputs, both outcome tables, all 816 archives and the 187 files in the
repaired runtime's source ledger. The eight rows above were reconciled against
the saved cohort results. The 2,448 neutral replay passes belong to the
original comparison. The two Mission 68 regression captures above are the
flights rechecked during this wrap-up.

### Earlier experiments and decisions

Each key below names a specific retained directory under the same evidence root. The native version, population, proof level and denominators belong to each run. The earlier failed calibration and interrupted output roots remain historical records.

| Retained directory or directories | Decision to carry forward |
| --- | --- |
| `scripted-braking/20261117T190640Z`, `approach-pilot/20261117T223703Z`, `arrival-entry-witness/20261118T185520Z` | The scripted witness used one condition, two directions and seven variants. The simple pilot established the native action boundary. The arrival witness missed its gate, so the broad panel stayed closed. |
| `approach-learning-readiness/20261119T013220Z`, `brake-duration-map/20261119T065316Z`, `entry-duration-learning/20261119T081909Z` | Mixed schedules added no best landing/fuel outcome on the independent decision panel. A finer duration grid exposed individual opportunities. The fitted duration policy still missed its adoption screen. |
| `approach-trigger/20261119T085220Z`, `transfer-approach/20261119T092740Z`, `approach-generalization/20261119T181518Z` | The trigger and transfer trials established a limited handoff interface. The learned trigger was gated off in the first trial. Subsequent brake decisions failed to transfer consistently even when landing and fuel looked comparable. |
| `rl-flyback/20261119T210144Z`, `poly-no-plan-recovery/20261119T220921Z-final`, `rl-flyback-recovery/20261119T235129Z` | Learned braking could remove a flyback. A complete Poly search rejection also exposed a controller problem. The initial recovery repair and a matched refit separated these two effects. Fresh qualification still failed. |
| `rl-brake-abstention/20261120T050838Z`, `rl-paired-benefit/20261120T060150Z`, `rl-partial-benefit/20261120T062812Z` | Raising the threshold reduced unnecessary interventions. Paired-benefit labels failed to improve fresh selectivity. Rewarding partial gains recovered opportunities at the cost of three shifted landings. |
| `approach-course-correction/20261120T084946Z`, `approach-course-correction/20261120T091248Z-continuation`, `course-planner/20261120T193102Z` | Full continuations changed which local endpoint was worth executing. The one-split and two-level policies were fitted trees. Inspect the calibration receipt for the decision to leave the tree's held-out set closed. |
| `course-planner/rl-ppo.Hhi95Q61`, `course-planner/sequential-ppo.VQwnGnk7`, `course-planner/sequential-ppo-replay.mUWo94KY` | One-decision PPO ran on 32 familiar and 72 shifted test origins. The initial sequential capability screen withheld training. The completed upstream sequential repeat used two offsets per arc and selected direct at every test offset. |

## Next decision

The later [airborne selection results](airborne_selection_results.md) answer
this question for the declared fresh panel.

Use an unopened set of flat airborne approach families to ask whether a frozen planner can choose a good-enough correction or direct handoff as arrival conditions change. The [roadmap](roadmap.md#next-airborne-rl-pass) sets out the comparison, measurements and decision to make before allocating another training run.
