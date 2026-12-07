# Cargo load and height revisions during transfer

The scripted experiment varied cargo at fixed fuel, then compared the same height choice made at launch or at four seconds. The lander started upright between unobstructed pads. Native guidance owned takeoff clearance, actuator commands, boost exit, coast and terminal landing. The [previous learned-policy study](physical_reference_mixed_results.md) used empty cargo. This experiment tested whether the physical action and observed state give a policy a meaningful decision to learn.

## Registered comparison

Three horizontal distances were crossed with level and +90 m destinations and 0, 2,250 and 4,500 kg of cargo. All vehicles carried 6,300 kg of fuel. Each route/load combination had ten scored flights: ordinary native transfer, five fixed heights (30, 100, 175, 250, 320 m above the higher pad), and four revisions from 175 m to each alternative height at four seconds. Holding 175 m supplies the shared control for the revisions. The 574 m pilot was scored first. Nine revisions changed a powered command and saved at least 10 kg-equivalent over holding 175 m, triggering both preselected confirmations (525 and 624 m). All decision rules and all scenario hashes predate the scored scripted flights.

For each continuation, the study checks the complete command prefix and native release observation against hold-175. Outcomes include physical target touchdown, mission success, evaluator integrity, independently reconstructed guidance/commands and three neutral replays. Failures remain visible. Cost on successful landings is fuel in kg + 10 × flight time in seconds + 20 × absolute center error in excess of 0.25 m. The near-best set includes every verified landing within 10 kg-equivalent of the cheapest landing in that state. This grid estimates the value available from the tested heights and timing.

## What the 574 m pilot showed

On the +90 m route the empty, half and full cargo ships climbed at 30.09, 20.55 and 13.54 m/s respectively at the four-second branch. Their respective near-best continuation heights were 30, 100 and 30 m. Cargo was distinguishable from motion, and the useful height did not increase monotonically with load. On the half-loaded flat route switching from 175 to 30 m saved 592.46 kg-equivalent, but choosing 30 m at launch produced the same complete command sequence through touchdown. This distinction matters when interpreting the training opportunity.

On the flat, fully loaded route, ordinary guidance and every scripted arm crashed. Ordinary entered terminal guidance at 18 s with its center already 37.87 m beyond pad center, moving down at 20.36 m/s. Contact followed at 19.26 s, 73.04 m beyond center. Across the five fixed heights the actual peak ranged only from 91.42 to 106.66 m, and terminal entry occurred at 18 s for every setting. This illustrates a limit of the available boost-height action on this departure. The result merits a separate review of the deterministic controller and terminal handoff.

## What replicated

Each cell below lists the release heights in metres within 10 kg-equivalent of its cheapest verified uphill landing. All three cargo levels landed with every tested setting on all three uphill routes.

| Distance with a 90 m rise | Empty | Half cargo | Full cargo |
| --- | ---: | ---: | ---: |
| 574 m pilot | 30 | 100 | 30 |
| 525 m confirmation | 30 | 100 | 30 |
| 624 m confirmation | 30 | 175, 250 | 100 |

Both pilot comparisons replicated at both confirmation distances. Half cargo favored a higher setting than either empty or full cargo. The particular height still depended on distance. On the flat, fully loaded 525 m route ordinary guidance landed and four of the five fixed launch heights landed. The 30 m setting crashed whether selected at launch or after four seconds. At 624 m full cargo on the flat, all ten arms crashed, repeating the coverage gap at 574 m.

Across 18 vehicle/route combinations, ordinary transfer landed 16/18, the five launch-held heights landed 79/90, and the four revised heights landed 63/72. These denominators describe different arm grids. Matched comparisons answer the timing question. Of 72 revisions, 69 altered a powered boost command relative to continuing at 175 m, and 58 produced exactly the same whole-flight command tape as choosing the eventual height at launch. On one of the 16 combinations with shared landings, a revision beat the best of all five fixed launches by at least 10 kg-equivalent. On the empty 525 m level route, switching from 175 to 30 m saved 23.43 kg-equivalent, including 19.87 kg of fuel and 0.50 s, with 0.072 m more center error.

## Using the observation to choose

A secondary rule, declared after the ordinary pilot CLI readback and before inspecting any scored scripted outcome, used the 574 m data to choose heights. On confirmation routes it compared the vertical speed at four seconds with the three pilot speeds for the same elevation, selected the closest load, and used that load’s pilot continuation. A manifest-based revision received the true load, and the manifest-based launch rule chose among the fixed launch heights. Each rule was evaluated on the already captured flights it selected. All rules fall back to 175 m if no pilot option landed for a load.

The climb identified the cargo correctly on all 12 confirmation cases and recovered the same commands as the manifest-based revision on all 12. The common launch and common revision rules each landed 10/12. The load-aware launch, load-aware revision and observed-climb rules each landed 11/12. The extra 525 m full-cargo flat landing followed the fallback because the corresponding 574 m pilot cell had no landing. On the 11 shared landings the climb-based revision averaged 3.55 kg more fuel, 0.120 s more time and 0.073 m more absolute center error than the cargo-aware launch rule. This secondary result comes from two confirmation distances.

## Decision

The available observations can support a load-dependent choice in this sandbox. When cargo is recorded in the manifest, a load-aware launch policy is the appropriate first learned comparison. When the manifest is withheld, one state-informed revision is justified for learning about the load. A known-load claim for repeated feedback still needs different early trajectories for the same geometry and cargo, compared with a schedule receiving identical launch information.

First review the full-cargo level failure against the successful 525 m control. Compare boost performance, projected stopping state, coast eligibility and terminal entry, and preserve the 574 and 624 m failures as regressions. The candidate solutions are constrained by the existing reference, the native executor and a single four-second update. This sweep did not test a trained policy, multiple revisions, other references or an altered terminal controller.

## Retained evidence

The main checkout’s `outputs/course-planner/cargo-feedback-pilot.4607qGyF/` holds the local `report.html`, outcome-free `protocol.json` and `routes.json`, pilot decision `go-confirmation.json`, `audit-pilot.json`, `audit-confirmation.json`, `selectors.json`, `summary.json` and the original proof archives. All 162 scripted runs were checked against independently driven native command tapes. The 18 ordinary captures have independent no-setter controller reconstruction and native CLI comparisons. Six separate qualification captures reproduced the native ordinary choice, including its full-cargo crash. Product controller logic was identical to the retained empty-cargo experiment. The opt-in experiment constructor adds the three documented load variants and keeps the old constructor contract.
