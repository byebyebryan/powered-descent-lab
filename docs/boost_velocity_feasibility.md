# Choosing a desired velocity during boost

This scripted game experiment asks whether the lander can change the course of a transfer after departure, and whether measuring its progress gives a planner a useful choice. The [height revision pilot](cargo_transfer_feedback_results.md) found that cargo changed the preferred height, but 58 of 72 midflight height revisions produced the same complete commands as selecting that height at launch. The new comparison holds starting cargo, fuel and route fixed while changing how the first part of the climb unfolds.

## Flight design

All 20 routes have two unobstructed pads. The 574 m pilot and the fresh 557 m and 605 m confirmation sets cross rises of 0 and 90 m with cargo of 0, 2,250 and 4,500 kg. Every ship starts with 6,300 kg of fuel. The 525 m and 624 m full-cargo level routes are additional historical controls. Each route receives two histories and six programs, for 240 flights.

Five continuations share a one-second request at four seconds, adding 2 m/s each to the ship’s measured horizontal and vertical velocities. In one history, the game receives at most 55% commanded throttle during boost between 5.5 and 7 s. The other history proceeds uninterrupted. At 7 s the program can continue ordinary guidance or track a new velocity for two seconds. The four requested changes in (along-route, upward) m/s are hold (0, 0), advance (+6, 0), climb (0, +6) and ease forward while climbing (−6, +6). A sixth program leaves native guidance active from launch, under each history.

The tracker latches each velocity target from the observed state and uses the existing actuator allocator, current mass, gravity and remaining fuel on each eligible boost update. Native transfer guidance keeps authority over phase changes. Takeoff, coast and terminal commands come directly from that controller. Pulse duration, magnitude and the 7 s decision time were design choices. This experiment exercises one opportunity for a later planning decision. The feedback used to track a chosen velocity runs at the native control cadence.

The 574 m data determine two rules for each known elevation and cargo. A schedule uses the same late maneuver after either history. A state-informed rule selects the maneuver associated with the nearest pilot velocity at 7 s. Both rules first maximize verified landings, then minimize mean cost among the successful flights. Cost combines fuel in kilograms, 10 times flight time in seconds, and 20 times absolute touchdown center error beyond 0.25 m. We sealed the choices before flying the fresh distances. A separate analysis asks whether the sets of maneuvers within 10 kg-equivalent of the cheapest landing differ between histories.

## What the flights established

All 24 fresh route/history combinations reached the 7 s decision in boost. Each of the three directional comparisons had 20 pairs in which both ships stayed in boost through 9 s. Every one of those pairs differed by at least 2 m/s in the requested direction. Native phase changes shortened the other comparisons. The advance and climb arms each produced verified landings at both fresh distances.

| 9 s velocity difference after a 6 m/s request | Pairs reaching 2 m/s | Median |
| --- | ---: | ---: |
| Advance compared with holding velocity, along route | 20/20 | +4.96 m/s |
| Climb compared with holding velocity, vertically | 20/20 | +5.18 m/s |
| Ease while climbing compared with climb alone, along route | 20/20 | −4.54 m/s |

The same launch called for different continuations on half-cargo uphill, full-cargo uphill and full-cargo level routes. The sets of near-best choices were disjoint for these three combinations at the pilot and both fresh distances. The clearest repeat was half cargo uphill. If the early climb proceeded normally, continuing ordinary guidance was cheapest every time. After the throttle limit, asking for 6 m/s more forward speed was cheapest every time. At 557 m the ship reached 7 s moving at 27.4 m/s forward and 26.9 m/s up in the uninterrupted history, compared with 24.7 and 21.2 m/s after the limit.

| Rule evaluated on fresh distances | Uninterrupted | Early throttle limit | Total |
| --- | ---: | ---: | ---: |
| Ordinary throughout | 10/12 | 10/12 | 20/24 |
| Early velocity request only | 12/12 | 10/12 | 22/24 |
| Clock-scheduled later maneuver | 12/12 | 12/12 | 24/24 |
| Later maneuver selected from measured velocity | 12/12 | 12/12 | 24/24 |

The velocity-based rule selected a different maneuver from the schedule six times. Five changes reduced cost by 58–222 kg-equivalent. The sixth cost 649 more on the uninterrupted, fully loaded 605 m level route. The rule continued ordinary guidance there and used 408 kg more fuel, took 11.73 s longer and landed 6.20 m farther from center than holding velocity. Averaged across all 24 cases, the state-informed rule saved 0.54 kg-equivalent. Both rules landed the two interrupted flat, fully loaded flights that crashed under the early request alone. On the 20 cases where ordinary guidance also landed, the state-informed rule averaged 7.48 kg less fuel, 0.12 s more time and 0.17 m more absolute pad-center error. It also landed the four fully loaded level cases that ordinary guidance lost.

The pilot lookup correctly identified the early history on 20 of 24 cases. At both fresh distances, empty level ships had identical measured velocities under both histories. Current speed can reveal a slowdown. It cannot by itself say which route to fly from there. The 605 m result is a reason to include remaining distance, height difference and fuel or mass in the first learned comparison.

## Loaded baseline and handoff

Ordinary transfer still landed at 525 m and crashed at 574 and 624 m on the fully loaded level routes. A previous 30 m height request also crashed at 525 m. Its commands first diverged from ordinary at 6.08 s. At 16 s the ordinary ship was 47.7 m short of pad center and 98.6 m above it. The low-height ship was already 6.0 m past center, only 42.6 m above it, descending at 16.4 m/s. Ordinary transferred to terminal at 16.63 s. The low-height case reached the 18 s boost limit with a poor approach.

The new 4–5 s velocity request alone landed the uninterrupted 574 and 624 m diagnostics. After the throttle limit the same early-only flights crashed, and holding measured velocity at 7 s landed both. At 574 m, holding velocity brought terminal entry forward from 18.00 to 13.67 s. The 557 m fully loaded ship illustrates why the current state matters. At 7 s the slower ship had 5,986 kg of fuel left, 25 kg more than its uninterrupted twin, and climbed at 7.2 versus 12.4 m/s. Across the study native guidance selected takeoff, boost, coast and terminal on 157 flights and moved directly from boost to terminal on 83. The scripted tracker yielded to both paths. These are recoveries under the experimental controller. The ordinary baseline still reproduces its failures.

The 525 m ordinary trace first reports an acceptable current approach at 16.63 s, with a projected offset of −54.79 m inside the 55 m limit and a descent angle of 64.96°. The 30 m run was still outside both the offset and 45° angle thresholds on the last boost update. The 574 and 624 m ordinary runs also reached the 18 s limit without passing the quality check. At terminal entry those ships were already 37.9 and 25.6 m beyond pad center, descending at 20.4 and 21.0 m/s. The trace records the gate mode and the phase transition. Gate readiness at that instant follows from the controller code. The trace cannot identify which individual candidate-score term caused the earlier commands.

## Decision and next comparison

Proceed to a bounded PPO comparison in this game. Let the policy periodically choose a desired along-route and upward velocity or release back to native guidance. Give it current motion, remaining distance and elevation relative to the destination, current fuel or mass, and known vehicle load. The deterministic tracker translates that request into actuator commands. Native transfer keeps phase authority, coast and landing. Compare a launch-only plan, a clock schedule, a single state-informed revision and repeated state-informed revisions at equal flight budgets. Carry ordinary guidance and the scripted controls forward.

Judge the frozen policies first on landing reliability, fuel, time and center error, and report lost cases individually. A policy that generalizes competently meets the research objective even when a schedule also succeeds. Use the same actuator tracker and action bounds for every arm. Withhold post-launch observations from the schedule’s planner. Separately measure when observing a change helped. Vary load, disturbance timing and strength on development routes, then test withheld geometries and perturbations. These flights used one late decision, one temporary command limit, two fresh distances and unobstructed pads. Continuous high-level updates, physical engine variation and terrain are open experiments.

## Evidence and reproduction

The main checkout retains the study under `outputs/course-planner/velocity-feasibility.kN4XmrIY/`. Open `report/index.html` for interactive flight paths. The directory contains the preregistered scenario/program manifest, sealed source and executable, independent CLI outcomes, per-flight compressed captures, frozen pilot choices, paired scores and a separate audit. The protocol and selector specify the competence, tracking and opportunity tests. This is a scripted feasibility experiment. The three neutral replays per flight confirm determinism and do not add independent mission cases.

The [research runner](../examples/coast-ignite-policy/examples/velocity_probe.rs) builds with `cargo build --release --locked -p pd-coast-ignite-example --example velocity_probe`. Invoke it as `velocity_probe SCENARIO.json PROGRAM.json NEW_OUTPUT.json` in a checkout containing the captured source. Example inputs in the study directory are `scenarios/d557-z0-full.json` and `programs/reduced-steady.json`. Input and executable hashes are retained in each capture. The ordinary reference uses the executable retained from the prior cargo pass. All 195 previously bound native source/build inputs matched that pass. Source for the new experiment is stored in `runner-source.tar.gz`. The reproducible success and crash examples can be inspected independently of the report.
