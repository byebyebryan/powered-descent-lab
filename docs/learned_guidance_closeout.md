# Learned guidance closeout

November 26, 2026 · Powered Descent Lab Lunar Lander experiments

For the subsequent airborne approach evaluation and the next-thread starting
point, see the [December 7 handoff](learned_guidance_thread_handoff.md).

Use native phased guidance with bounded learned corrections as the next
experiment. Retain the whole-flight policy for a separate, calibrated training
comparison. Grounded and airborne starts share one mission objective. Reach the
designated pad reliably with reasonable fuel use, elapsed time and touchdown
precision as geometry and vehicle conditions change.
[Research objective](guidance.md#research-objective-for-learned-guidance) ·
[Reviewed browser checkpoint](http://starship:8787/reports/819b83c81d1855a1b1c956410c3b109bef08e42d744e7d628ff170c1992b1416/)

## What the completed experiments establish

| Experiment | Result and limit |
| --- | --- |
| [Airborne selection](airborne_selection_results.md) and [late recovery](airborne_late_recovery.md) | All nine arms shared 143 of 144 fresh target landings. Fixed lateral saved more fuel and time than the primary sequential PPO. A native repair recovered the shared miss on that exposed panel. The ability to apply useful corrections was established. The primary failed its adaptive-value test. |
| [Repaired native transfer](native_transfer_feedback_results.md) and [physical height](physical_reference_mixed_results.md) | All nine multiplier policies landed all 24 flat routes. Live and scheduled arms produced identical actuator tapes on 72 matched seed–route pairs. All nine physical-height fits and all three untrained actors landed all 72 level and signed-elevation routes. Short uphill transfers exposed a precision gap, and the controls show how much of the nominal result comes from the native executor. |
| [Loaded boost feasibility](boost_velocity_feasibility.md) and [boost PPO](boost_velocity_ppo_results.md) | Different climb histories sometimes favored different corrections for the same cargo and geometry. All 12 fitted actors and both scripted controls landed 72/72, versus 62/72 for native alone. Every fitted actor exceeded at least one physical margin. Earlier release to native improved fuel, time and placement in a separate exposed-route diagnostic. |
| [Whole-flight PPO](mixed_motion_ppo_results.md), [lift-off and imitation](whole_motion_imitation_results.md) and [near-pad continuation](whole_motion_reflection_results.md) | The script showed that one velocity-or-coast interface works across pad and airborne starts. Early PPO logged zero target landings in 4,800 training flights. Noise ablations reproduced the failure with the script and recovered landings at smaller scales. Exact-zero lateral requests, reweighting, and labels from learner-visited states restored lift-off and mission completion. Near-pad fits raised verified ordinary development landings from 30/60 to 48/60 across three seeds. The three original-orientation continuations later passed stochastic qualification on reused parents. |
| [Corrected native comparison](terminal_suite.md#standalone-terminal-pdg-throttle-correction) | Commit `bf3006c` brought native from 38/40 to 40/40 on the mixed-start development panel and its reflections. All eight grounded tapes stayed exact. The separate 756-case matrix preserved 686 landings and added 22. The correction changes the native comparison. The learned pilot and the teacher continue to use the separate velocity tracker. |

The latest learned runs are imitation checkpoints. On ordinary flights that also
landed with native, they used 69–90% more fuel and took 17.6–25.3 s longer
depending on seed. On `pad-000`, the script flew a lower arc in 27.1 s using
886 kg. Seed 419 also flew low, took 69.9 s and used 2,111 kg, including about
932 kg after first coming within 15 m horizontally of pad center. Late sideways
corrections and conservative descent requests are measurable guidance problems.
The combination of a working scripted pilot and improving imitation establishes
feasibility on these starts. It leaves full-flight learned competence on fresh
conditions and the value of the next PPO update open.
[Matched flight report](http://starship:8787/reports/99853b1998580a4c42ab7e157a0dad8e9f5c48b3f79ca290c350306e1c59fa52/report.html)

## Next experiment

Start with a paired continuation. Use the same saved learned approach state,
including the simulation clock, fuel, mass, held command, motion and mission.
Compare the frozen learned continuation, the scripted pilot on the same tracker,
and corrected Terminal PDG. Preserve and prove the common prefix. Define the
handoff from the observed approach state before flare, while there is room to
correct sideways motion. Record an unreached or inadmissible handoff explicitly.
Include a slow successful approach such as `pad-000` and a late off-pad attempt
such as `rising-002`. Use the saved grounded and airborne development cases for
diagnosis.

Measure verified landing, fuel and time before and after the handoff, and final
pad error. Any improvement from the same state measures what is recoverable
after the branch. If the branches agree or arrive outside an admissible terminal state,
inspect the incoming state and earlier guidance before allocating training.
The earlier matched boost histories give a second candidate for a bounded
correction.

Once the comparison shows a useful decision, test one correction or release
against native and a fixed or scheduled correction. Keep native phase changes
and terminal execution in authority. Verify that zero correction reproduces the
native tape. Freeze fresh parent scenarios before fitting, and compare verified
landings, fuel, time and pad error by start family with the same physics and
budgets. Treat mission competence, savings over native and the value of live
observations as separate questions. Report the added observations, rules and
training needed to extend coverage.

## Whole-flight reopen gate

Retain original-orientation seeds 419, 773 and 947 with their frozen controls.
At the selected noise scale of 0.03 times the original latent standard
deviation, the qualification returned 54/60, 35/60 and 40/60 across three
stochastic streams on the development parents. Qualification establishes usable
exploration on those parents. The optimizer comparison remains pending.

The original PPO trainer floors the latent standard deviation at about 0.0498.
The qualified sampler uses about 0.0090. Before the first weight update, verify
that the actual trainer reproduces the qualified distribution and its applied
action probabilities for coast, exact-zero horizontal tracking and two-axis
tracking. Verify a likelihood ratio of one with unchanged weights across these
modes. Use a sealed fresh roster to compare frozen imitation, plain PPO, PPO
with a decaying imitation term, and matched supervised continuation.
[Original trainer](../experiments/course-planner/mixed_motion_policy.py) ·
[Qualification and applied-action audit](whole_motion_reflection_results.md#exploration-and-next-decision)

## Retention

- **Active experiment tools.** Corrected native PDG, the native phase adapters,
  the shared tracker and scripted pilot, the intervention runner and the matched
  scoring and report views.
- **Frozen evidence.** Protocols and rosters, weights and optimizer state,
  captures, exact replay receipts, reference binaries and source hashes. Keep
  the whole-motion PPO, imitation and reflection directories together under
  the main checkout's ignored course-planner output root. The reflection fit
  imports the original frozen binary, trainer, teacher, demonstrations and
  imitation option from the earlier studies.
- **Native and browser dependencies.** Retain terminal matrix inputs, the
  settled and historical replay arms, and the staged and previously rendered
  flight pages used by the fitted camera verifier. The focused browser export
  is a display of saved runs. Its capture hash verification reads the original
  evidence.
- **Housekeeping.** The failed packaging copy for the focused learned/native
  report duplicates files in the verified export. It can be isolated with an
  inventory and restore path. Generated caches and older screen trees need
  specific dependency checks. Matching landing totals alone do not make two
  screen trees interchangeable. Keep Git worktree registrations and concurrent
  source work outside this cleanup.

The completed evidence stays available in the
[development history](history.md) and
[report library](http://starship:8787/reports/#project=powered-descent-lab).
