# Learned transfer on level, uphill and downhill routes

All nine frozen policies reached verified target landings on all 72 reserved routes. Each finished within the registered fuel, time and precision margins in all three elevation groups. This meets the research objective for nominal, unobstructed pad-to-pad transfer in the Lunar Lander sandbox. Three exact seed initializations also passed before receiving any training. The comparison establishes competence with this high-level interface and leaves the contribution of PPO to that competence open. [Registered design](transfer_guidance_generalization_plan.md)

## What flew

The policy chose a height in metres above the higher pad at launch and could revise it twice per second during powered boost. The ordinary game controller retained takeoff clearance, actuator commands, boost exit, coast and terminal landing. The route set crossed 24 horizontal distances with flat, uphill and downhill targets. The same distances appeared in all three groups. Each fit had 384 on-policy flights and used its final checkpoint.

| Guidance | Training at each of seeds 419, 773 and 947 | Reserved landings | Separate regressions |
| --- | --- | ---: | ---: |
| Ordinary transfer | Built-in controller | 72/72 | 30/30 |
| Fixed 30 m reference | Selected on the earlier flat development routes | 66/72 | 28/30 |
| A · Flat | 384 flat flights | 72/72 each | 30/30 each |
| B · Mixed continuation | From A, then 192 flat, 96 uphill and 96 downhill | 72/72 each | 30/30 each |
| C · Extra flat continuation | From the same A, then 384 flat at B's ordered distances | 72/72 each | 30/30 each |
| Untrained actor | Restored exact initial weights, zero optimizer updates | 72/72 each | Outside this control's scope |

All nine checkpoints were sealed before opening the reserved panel. Replaying the sampler and the entire first training flight of each fit reproduced its training actions. B and C inherited identical weights, optimizer state and random-number state within each seed. The three fit stages across three seeds used 3,456 training flights, 59,993 policy decisions and 233,347,737 simulator work units. Training recorded zero failures and 194.66 summed seconds of fitting. The move to signed routes added no route-specific guidance rules. All fits used the same observation scales, action, reward and native executor. [First fit and executor qualification](physical_reference_development_results.md)

## How close to ordinary transfer?

The primary mixed fit, B-419, produced the following differences from ordinary transfer. Fuel is the percentage difference of the two mean fuel uses. Time and center error are paired mean differences. Each sign contains 24 shared verified landings. The registered upper limits are +5% fuel, +1.00 s and +0.25 m in mean absolute pad-center error.

| Elevation group | Fuel difference | Time difference | Center-error difference |
| --- | ---: | ---: | ---: |
| Flat | +0.055% | +0.044 s | +0.001 m |
| Uphill | +0.185% | +0.120 s | +0.112 m |
| Downhill | +0.248% | +0.173 s | +0.024 m |

The two replication seeds passed alongside the primary seed. Across all nine fits and all three groups, the largest increases in the three means were 0.302% fuel, 0.205 s and 0.132 m, rounded upward. Flat-only A already qualified on uphill and downhill routes. B retained flat competence at every seed. Mixed training yielded the same mission coverage as equal-budget extra flat training. The largest absolute B–C group mean differences were 0.231% fuel, 0.165 s and 0.023 m. The direction of the uphill time difference changed across seeds.

The fixed 30 m control crashed on six flat routes at distances of 886, 899, 901, 916, 920 and 956 m, and on the separate 950 and 957 m regressions. All six flat failures reached terminal entry at 18 s after skipping coast. On the 886 m case, B-419 and ordinary entered coast at 9.18 s and terminal at 12.00 s, then landed at 57.36 s. The 30 m control crashed at 21.80 s. Every learned and ordinary panel flight recorded takeoff, boost, coast and terminal in order. By contrast, all three untrained actors qualified in all three elevation groups with launch choices in the 173.08–177.34 m range. For B-419 the launch choice varied by only 1.01 m across the panel, from 177.20 to 178.21 m. Compared with their own seed initializations, the B policies changed the full actuator sequence on 42, 37 and 57 routes respectively. Those changes preserved the same 72 verified landings. The native executor can complete these missions under a narrow band of high-level requests.

## What the elevation averages hide

The short/uphill and long/downhill combinations were entirely withheld from fitting. All nine fits landed all eight routes in each cell. Applying the same physical margins to each cell separately produced different results.

- All mixed fits passed the long/downhill cell. B-419 averaged −0.001% fuel, −0.015 s and −0.014 m in absolute center error relative to ordinary.
- All nine fits and all three untrained actors missed the precision margin on short/uphill. The three B seeds averaged 0.312–0.326 m more absolute center error than ordinary. B-419 landed farther from center on each of the eight routes. The largest gap was 0.831 m on the 618 m route with a 77 m rise, where B-419 ended 5.028 m from center and ordinary ended 4.198 m from center.
- On those same eight routes the fixed 30 m control landed every flight and averaged 1.419 m closer to center than ordinary. The panel shows that the boost reference can improve this group, while its six flat crashes show why simply lowering the reference everywhere would lose reliability.

## Revisions during boost

The launch-only diagnostic used each live actor's exact launch request, held through boost, on all 72 routes. Across 648 paired flights, 409 produced the same complete actuator sequence through touchdown and 239 changed a powered boost command. All held launches reached the target in the diagnostic simulations. On a single fit, allowing revisions changed mean elapsed time by at most 0.021 s in magnitude, fuel by at most 0.477 kg and center error by at most 0.004 m. For B-419, 60 of 72 tapes were identical, including all eight short/uphill routes. Holding the initial request also left the short/uphill precision gap at +0.330 m for B-773 and +0.313 m for B-947. These comparisons measure the value of using an already trained actor's later decisions. A separately optimized launch-only policy remains an open experiment.

On the exposed 400 m route, a fixed 63.03 m or 99.03 m request prepared the vehicle for four seconds before releasing the actor. Both command prefixes and the measured physical state at release matched the historical preparations despite the change in experiment adapter. The high preparation was 2.38 m higher with 2.15 m/s greater upward velocity. B-419 requested 178.33 m after the low preparation and 178.01 m after the high one. Across all fits the largest difference between release requests was 0.445 m. All 18 diagnostic simulations reached the target. For B-419 the high preparation used 41.98 kg more fuel and took 1.83 s longer. The starting history affected the trajectory appreciably. Establishing the best continuation still requires varying the subsequent action within each history.

## Next experiment

Use fresh short/uphill development routes and reserve a new evaluation set. Compare physical height requests from matched starting states and from the same four-second flight history. Inspect changes in powered commands, coast entry, terminal entry state and eventual center error. If the best continuation differs by history, compare a trained launch-only policy, a time-scheduled update and a state-informed update under the same flight budget. Include ordinary guidance, the initialized actor and a simple fixed height in that comparison. Score mission success, fuel, time and precision first. A later terrain study needs matched endpoints with different intervening terrain, a terrain observation, and a demonstrated effect of its high-level action on clearance.

## Retained evidence

The main checkout's `outputs/course-planner/physical-mixed.Cq1i1xlu/` holds the local interactive `report.html`, `freeze.json`, `routes.json`, `scores.json`, `initialization-scores.json`, `regression-scores.json`, `paired-contrasts.json` and per-route evidence. The 72 routes in 24 blocks support conclusions within the registered unobstructed distance and elevation ranges. Repeated seeds and timing comparisons reuse those geometries.

Independent inspection covered 1,020 learned and fixed-height archives, 102 ordinary captures and 216 initialization captures. Landing claims required physical touchdown on the target, mission success, evaluator integrity, controller and applicable policy reconstruction, and three neutral replays. The ordinary game CLI separately reproduced every action sequence and flight metric on all 102 routes. Candidate receipt extraction was corrected against the original sealed archives. The original failure record, runner identity and correction are retained alongside the receipts. The separate timing interventions have diagnostic native evidence.
