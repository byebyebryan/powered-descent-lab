# Flat transfer with a launch commitment or repeated guidance updates

**Design question.** Is it enough to choose a desired flight profile at launch,
or does it help to revise that same profile as the transfer unfolds? Use a
slower high-level guidance loop above the deterministic flight controller.
The policy can keep its current target as long as it is working. The target pad
stays fixed and repaired Poly owns the landing after handoff.

The experimental variable is **when the policy can revise its request**.
Choose one guidance target that the executor can track, and use identical
semantics, bounds and tracking in all arms. The following comparison applies
to an arc-height setting or a desired flight-state profile. Selecting the
permanent target representation is a separate decision. The
[first flight comparison](flat_transfer_feedback_results.md) uses the native
apex multiplier on level routes.

## Vehicle, clock and handoff

Start the empty reference vehicle upright at rest on two level, unobstructed
pads. Use the nominal 400, 800 and 1,200 m geometries, Earth gravity, 120 Hz
physics, 60 Hz commands and the original 90 s transfer deadline. Fix the
horizontal axis from source toward target for the entire flight. A positive
horizontal velocity always means motion along that axis, even after overshoot.
Use the original pad separation for grouping and the live displacement from
the target for observation. [Transfer geometry](transfer_suite.md)

Keep the intact transfer controller as an end-to-end reference. In the
experimental composition, transfer owns the prefix until its **first terminal
command boundary**. Supply that same live observation to repaired Poly before
applying a terminal command. If the existing controller has already computed
its terminal frame, record the proposed command and discard it before the
plant steps. Poly issues the command for that tick. Different
trajectories can reach it at different times. The routed mission and both pads
remain authoritative for physics, contact, scoring and replay through touchdown.

Poly currently rejects a routed mission. Use an experiment-local landing view
only after checking the supported vehicle, level two-pad geometry, empty
waypoint list and matching route and mission target. The view omits only the
route descriptor. Keep the world, pads, target, vehicle, original initial
conditions and deadline identical. Start the exact airborne explicit candidate
bank at the retained tick and enable its no-plan recovery before the first
command. Continue the one live episode. Forecasts use private state and share
a bounded work budget. [Transfer phase selection](../pd-control/src/transfer/mod.rs) ·
[Poly admission](../pd-control/src/maneuver/poly_landing.rs) ·
[Airborne handoff implementation](../examples/coast-ignite-policy/src/approach.rs)

**Qualification before comparing requests.** With the native reference setting, match
every intact launch command up to the switch and the complete observation at
the switch. Check remaining fuel, original clock and first Poly command.
Verify that a contact on the source pad cannot score as target success.
Compare the mirrored nominal 800 m flight with signs reflected. Verify a full
native target landing for the nominal hybrid at each anchor before using it
to judge launch choices. A baseline handoff failure is an integration finding
to resolve or explicitly rescope before opening the feedback comparison.

## Compare the update rules

| High-level policy | At launch | At each later guidance tick until handoff |
| --- | --- | --- |
| Launch commitment | Choose a profile from launch conditions and pad geometry | Keep the chosen profile |
| Scheduled revisions | Choose from the same profiles | Keep or revise using launch conditions, elapsed time and its own requests |
| Live revisions | Choose from the same profiles | Keep or revise using those inputs plus the observed flight state |

Use the same native controller at 60 Hz in all three arms. It tracks the
active profile using current state throughout flight. The proposed high-level
cadence is **2 Hz**. It gives the policy an opportunity every half-second;
the number of actual revisions is an outcome. Record the requested and
applied profile, phase, and commands at each opportunity. Handoff takes
precedence if it falls on a guidance tick.

A launch commitment must describe a valid instruction for the entire transfer.
For example, a coefficient can parameterize a route-relative reference that
the executor follows as the vehicle climbs and descends. If instead using a
short-horizon velocity target, the launch choice must select a persistent
rule for generating those targets. Give every arm the same rule and allow
later decisions to change its parameters. Keeping the current request must
preserve the reference, including its clock and anchor. A launch request that
expires after two seconds would handicap the launch-only arm.

The existing apex coefficient is a low-cost first instantiation. Bind its
distance and height anchor at the same first boost update in every arm.
Changing the coefficient revises the desired arc against that anchor.
On flat terrain the existing coast phase commands zero throttle and ordinarily
continues to terminal handoff. Report which guidance ticks could change the
trajectory. An apex-only comparison can establish the value of revisions
during boost. A claim about later revisions requires a target and executor
with meaningful authority in that later phase.
[Native transfer controller](../pd-control/src/transfer/mod.rs)

## Run and interpret the comparison

1. **Qualify holding.** On matched pad starts, give all arms an identical
   launch choice and force every later decision to keep it. Require identical
   commands, handoff state and terminal outcome. Compare a range of fixed
   launch settings to establish a strong launch-only baseline.
2. **Compare complete flights.** Use 400, 800 and 1,200 m level routes as
   development anchors. Train or fit each policy for its own update rule,
   with the same target menu, executor, full-flight objective and matched
   episode budgets. Log decision counts and compute separately. Rank first
   by verified target landings, then paired fuel, elapsed time and touchdown
   error. Use the same native time basis for returns so that extra policy
   calls cannot improve a score. Freeze policies and hold out whole distance
   bands before confirmation. Group mirrored runs by underlying geometry.
   [Landing objective](../experiments/course-planner/landing_objective.py)
3. **Attribute any gain.** Scheduled revisions versus launch commitment
   measure the value of changing the plan as time passes. Live versus scheduled
   revisions measure the additional value of observing how the vehicle is
   actually flying. Also compare live directly against launch commitment.
   For diagnosis, replay the same prefix up to a tick where the live policy
   revised its target, then compare keeping the previous request with applying
   the revision under a common continuation. Include misses and early handoffs.
   Keep full-flight native integrity, controller and decision reconstruction
   and three neutral replays as the landing evidence.
4. **Make the design decision.** Report lost and gained landings first. On
   shared successes use the existing 10 kg-equivalent materiality threshold
   alongside fuel and time in physical units. If scheduled and live revisions
   help equally, a schedule is sufficient on the tested routes. If live
   revisions add a repeatable gain on held-out routes while retaining baseline
   landings, keep state-dependent replanning. If the launch commitment performs
   comparably, retain it for the flat envelope.

On a deterministic nominal route, elapsed time may already predict the full
flight state. A secondary check can use two physically flown launch histories
at the same route distance and clock. Give all arms the same external preparation
and score from liftoff. This checks whether live guidance responds usefully to
departures from the expected trajectory. Report that result separately from
ordinary pad starts. The primary experiment allows repeated decisions across
each flight, independent of any single diagnostic tick.
