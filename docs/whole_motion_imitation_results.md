# Learning lift-off and landing from mixed starts

One live policy trained on labels from its own flights made 11, 7 and 12 verified target landings on the same 20 development starts. The scripted pilot made all 20. All three matched controls trained on additional scripted trajectories made zero. [Browser report and flight explorer](http://starship:8787/reports/b0250770eb55300641f6f05327df0ca75d1680d0698ed1f4cbe0dfd22537fb0d/).

## How the ship learned to leave the pad

On eight grounded training starts, changing the scripted first horizontal velocity request to ±0.001 m/s preserved all landings. At ±0.01 m/s all ships registered an immediate touchdown on the source pad. At ±0.1 and ±1 m/s they crashed on the first physics step. With a zero sideways request, all tested upward requests of 13, 16, 17, 18 and 21 m/s preserved all landings. Replacing each old clone’s first request with the teacher’s lifted all 24 clone flights, but none completed the mission.

With the original 400 demonstrations, giving extra weight to starts and low approaches improved predicted velocities. Only the combination of this sampling and a learned option to output exactly zero horizontal speed cleared all four development pads at all three seeds. This option was available in every state and preserved the policy’s continuously updated vertical request. All 60 full missions still crashed.

## What converted departures into completed missions

The two continuations shared their starting policy, 100 training origins, 900 additional optimizer steps and the same number of labels per origin. In one branch the script labeled the state reached by the learner. In the control it labeled its own states on the same origins. The learner-visited branch added 4,779–4,835 distinct labels per seed absent from the original demonstrations. The scripted control repeated previously seen labels.

| Verified development landings | Seed 419 | Seed 773 | Seed 947 |
| --- | ---: | ---: | ---: |
| Grounded pad | 1/4 | 2/4 | 2/4 |
| Rising | 3/4 | 1/4 | 3/4 |
| Near apex | 4/4 | 1/4 | 3/4 |
| Descending | 3/4 | 3/4 | 3/4 |
| Near contact | 0/4 | 0/4 | 1/4 |
| All starts | 11/20 | 7/20 | 12/20 |

Across seeds, 26 of 30 failed attempts were safe off-target touchdowns. All 11 near-contact failures touched down to the right of pad center. On their respective common successes, seeds 419, 773 and 947 used 90%, 108% and 69% more mean fuel than the script. Mean flight time increased by 31, 32 and 22 seconds. Final center error increased by 4.3, 8.5 and 7.2 m. The 60 attempts reuse 20 origins.

## Next experiment

Preserve the three learner-state checkpoints. Compare paired left/right labels from the learner’s own near-pad approaches with an equal-budget original-orientation continuation. Check full-footprint contact, drift and the last useful lateral correction. Keep all five start families in ordinary flight evaluation. Unlock stochastic flight and PPO only when every seed makes at least two target landings in each four-origin family. Reserve a fresh, sealed qualification panel for a later competence claim.

The experiment and captured evidence are in `outputs/course-planner/whole-motion-imitation.S1r32khy/` in the main checkout. The 380 development flights have retained physical and mission outcomes, full command reconstruction, independent audits, three neutral replays each and 23,006 restored high-level decisions. Separate checks cover 176 launch probes and 630 training and takeover captures. The browser report records the metadata serialization correction, checkpoint reference correction and roster provenance.
