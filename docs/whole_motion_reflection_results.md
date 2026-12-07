# Near-pad training and exploration qualification

The whole-flight pilot now qualifies for a controlled PPO comparison on mixed starts. Additional supervision on the learner’s own near-pad approaches raised verified ordinary development landings from 30 to 48 across three seeds on 20 repeated parents. [Browser report and flight explorer](http://starship:8787/reports/fd44d637897f7c4bc499a6e5a03408d0933ec8c0d805b9169dfd9c43ee606ef5/).

| Training | Seed 419 | Seed 773 | Seed 947 | Near contact across seeds | Worst family at any seed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Prior learner-state checkpoint | 11/20 | 7/20 | 12/20 | 1/12 | 0/4 |
| Original near-pad examples | 19/20 | 14/20 | 15/20 | 10/12 | 2/4 |
| Paired original and reflected examples | 19/20 | 15/20 | 14/20 | 12/12 | 1/4 |

Only the original-orientation continuation passed the requirement of 2/4 verified landings in every family at each seed. The mirrored seed-947 pilot cleared all four source pads but completed one of those missions. The script completed all 20 ordinary and all 20 reflected starts. The reflected copies of the same parents gave 48/60 landings for the original-only continuation and 51/60 for the mirrored arm.

## Native phased controller comparison

The current native controller landed 19/20 ordinary and 19/20 reflected development starts. Transfer PDG landed all four source-pad departures in each orientation. Three of the four ordinary departures coasted with the engine off before terminal handoff. The remaining departure transitioned directly from boost to terminal descent. Terminal PDG took the airborne starts directly and timed out in flare on the same near-contact parent in both orientations. The scripted teacher using the shared velocity tracker landed all 20 ordinary starts.

On shared successful ordinary flights, the original-orientation learners used 54–73% more mean fuel than native PDG and took 16–23 seconds longer, depending on seed. Seed 419 tied native PDG at 19/20, with one gained landing and one lost landing. The two comparisons covered the same physical inputs and goals. Transfer PDG also received the required route declaration. Each native flight passed an exact repeat and three command-log replays. [Updated browser report with native phases and matched flight paths](http://starship:8787/reports/76e95aa7c97f1282c45a47b4edd4aff7619b52f5f982ddddfefcd03b746aacd7/).

### Corrected native controller

A follow-up fixed the standalone Terminal PDG command conversion. On descending-000 the old aircraft rebounded 17.7 m while the desired vertical speed remained downward. Terminal guidance had supplied an applied thrust fraction where the engine expected a minimum-to-full throttle command. The corrected path now uses the existing engine converter. The follow-up also keeps lateral guidance active when the ship is still moving sideways outside the pad’s central window at altitude and reuses the existing coordinated braking command when planned vertical thrust cannot arrest an unsafe descent.

The conversion-only candidate removed the rebound but missed the maintained Earth terminal centering test and lost one former landing in the 756-case terminal matrix. The final code preserved those checks. The corrected controller landed all 20 ordinary starts and all 20 reflections, including the prior 90 s near-contact timeout. Descending-000 landed in 17.03 s using 428 kg, down from 25.61 s and 623 kg. The eight grounded command tapes matched exactly. The 756-case matrix preserved 686 verified landings and gained 22. Each matrix flight passed an exact action replay. [Before-and-after report](http://starship:8787/reports/9b050c308553dccc14bb6bf10d35b6c05f73964f5b62b5e70e4fe87c0f0d1603/).

Its mixed-start and matrix captures are retained under `outputs/course-planner/terminal-throttle-fix.4xH2sJZ0/` in the main checkout.

## What changed in flight

The trained policies used the same observations, half-second motion interface and deterministic tracker as their frozen controls. Each seed supplied 100 native training flights. The two branches for each seed used the same 450 supervised updates and 226,560 draws, half of them for retention. Each selected near-pad state appeared twice in the original-orientation control. The paired arm reflected the second copy and its label. The teacher labels were absent from normal evaluation flights.

On the 12 near-contact attempts the median absolute footprint-center error fell from 23.55 m to 5.58 m with original-only data and 5.62 m with reflected data. On common successes the original-only pilots used 9–17% less mean fuel than their own frozen controls. They still used 53–82% more than the script on their respective common successes.

Replacing only the sideways velocity request on frozen near-contact approaches rescued all 11 misses at 24 seconds before nominal contact, four at 16 seconds, two at 12 seconds and none at eight seconds. At eight seconds every missed footprint projected outside the pad. Native controller prefixes matched exactly up to the intervention. This diagnostic used nominal flight end time and script assistance.

## Exploration and next decision

The original-only actor at each seed passed full stochastic qualification at noise multipliers 0.003, 0.01 and 0.03 relative to the prior initial latent standard deviation. At 0.03, seeds 419, 773 and 947 landed 54/60, 35/60 and 40/60 respectively. Each seed landed at least two distinct origins in every family. These were three streams on the same development parents.

Use the three original-only checkpoints and the 0.03 calibrated distribution for the next comparison. Save each unchanged checkpoint. Compare plain PPO, PPO with a decaying supervised term, and an equal-label supervised continuation. Preserve the discrete coast/tracking choice, the learned sideways-zero option, the continuous velocity transform and their applied-action likelihoods. Report gains and regressions by family plus matched flight cost. Freeze the held-out roster before model selection and assess it only after freezing the resulting policies.

The retained directory is `outputs/course-planner/whole-motion-reflection.PVdcYk3k/` in the main checkout. It contains the registration, both fit arms, 400 deterministic development captures, 252 lateral-intervention captures, the 1,260-flight exploration matrix and proof receipts. Independent checks restored 38,003 deterministic development decisions, all 32,713 training decisions and all 16,171 applied actions and joint log probabilities at the chosen stochastic scale. The earlier [whole-flight imitation record](whole_motion_imitation_results.md) identifies the frozen controls.
