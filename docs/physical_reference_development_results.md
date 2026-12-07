# First learned physical-reference transfer

On the registered 800 m flat development route, the flat-trained policy chose a 174.05 m height reference at launch and reached a verified soft landing. Relative to ordinary transfer it used 4.01 kg more fuel (+0.27%), took 0.17 s longer and finished 0.006 m farther from pad center. It entered zero-throttle coast at 8.70 s and native terminal guidance at 10.75 s. The terminal controller flew the vehicle through touchdown.

## Matched flights

Each row started from the same source-pad rest state. The ordinary row reproduced the established command tape by supplying the ordinary controller’s physical reference at its boost anchor. Each capture passed evaluator integrity, independent controller and policy reconstruction, target mission success, physical touchdown on the target and three neutral replays.

| Guidance during boost | Requested height above higher pad | Sampled peak height | Fuel used | Flight time | Absolute pad-center error |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordinary transfer | 153.03 m | 222.04 m | 1,483.88 kg | 55.00 s | 5.646 m |
| Fixed physical reference | 30.00 m | 179.22 m | 1,118.09 kg | 38.15 s | 2.351 m |
| A-419, state-informed updates | 173.81–174.61 m | 223.49 m | 1,487.89 kg | 55.17 s | 5.652 m |
| Same A-419 policy, first choice held | 174.05 m | 223.49 m | 1,487.89 kg | 55.17 s | 5.652 m |

The live policy made 17 decisions including launch. Holding its launch choice gave exactly the same actuator commands through touchdown. On this route the policy achieved the mission with an independent height choice, and subsequent revisions had no observable flight effect. This paired diagnostic reuses the same checkpoint. Training a separate launch-only policy would answer a different timing question.

Flat development selection compared constant 30, 175 and 320 m requests across the 400, 800 and 1,200 m anchors. All nine flights landed. The 30 m reference had the lowest mean full-flight cost. On the 800 m case it followed a distinct trajectory, briefly re-entered takeoff, and went from boost directly into native terminal guidance at 18.00 s. Its lower fuel use and shorter duration show how much the shared executor can accomplish with a single request. On the 1,200 m anchor the same 30 m control burned 163.3 kg more than the 320 m control. The selected constant is specific to the development comparison.

## Qualification and fit

- The opt-in action sets the complete boost height reference in metres above the higher pad. The learned actor receives observed vehicle state, pad geometry and its previous request. The native controller owns source clearance, actuator commands, coast and terminal landing. The policy can request a height at launch and on 2 Hz ticks when the upcoming native phase is boost.
- Re-injecting the ordinary physical reference reproduced the full command tape, phase changes, handoff, fuel and outcome on all five ordinary anchors. These covered 400, 800 and 1,200 m flat plus the two 800 m signed probes. The uphill handoff at physics tick 1,980 coincided with a policy tick. Native terminal entry took precedence. All 15 low/middle/high captured sweeps landed, and the three references produced distinct powered commands on every anchor.
- All nine ordered route manifests were fixed before training. The independent check read the actual pad coordinates for all 3,456 draws, excluded the historical and reserved geometries and verified zero entries from the entire short/uphill and long/downhill cells. Each mixed continuation has an equal-budget flat control with the same horizontal distances in the same slots. An earlier, unused draw failed the whole-cell exclusion and was rejected before fitting.
- A-419 completed 384 on-policy flat flights, 6,671 sampled decisions and 12 PPO updates in 20.85 s of fitting time. The training summaries recorded zero failures. Evaluation used the final checkpoint, SHA-256 `7e259dafbb8afd3f4fecb81c0e960d72fc71f3abd3aeb0a62979f562e1670ecd`. The fixed reference and development result were never used as training labels.

At this development checkpoint the reserved routes were still sealed. The [subsequent mixed-elevation comparison](physical_reference_mixed_results.md) completed the remaining fits and evaluated all nine final checkpoints on the 72 routes. This development result measures feasibility on one exposed route. The [registered design](transfer_guidance_generalization_plan.md) defines the population, replication rule and physical margins for broader conclusions.

## Retained evidence

Under the main checkout’s `outputs/course-planner/`, the accepted route bundle is `physical-draws.ihtxov01/`. The simulator build, accepted-draw check, qualification captures, final checkpoint, training log, full matched captures and `comparison.json` are in `physical-reference-800.11eDOlys/`. The run used a frozen copy of the flight code. Its `comparison-driver.py` adds checkpoint identity checks and the pre-training launch-hold diagnostic. Its `draw-generator.py` is the source that produced the accepted draw bundle. This development bundle predates the reserved-panel scores.
