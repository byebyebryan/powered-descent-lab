# Frozen study design for airborne request selection

This bounded experiment follows the [research decision](airborne_and_transfer_research.md)
and the [previous airborne checkpoint](airborne_rl_checkpoint.md). Its subject is the
six existing PPO policies above repaired Poly in the flat native simulator.
The primary is sequential seed 419. The comparison includes both planning modes
and seeds 419, 773 and 947. All execute greedily. The weights and controller
binary carry their retained SHA-256 identities. This allocation includes zero
optimizer updates.

## Population and exposure

The [study declaration](../experiments/course-planner/airborne_pass.py) contains the
exact bounds and seeds. Each family stratifies height, horizontal speed magnitude,
downward speed and distance relative to the projected ballistic crossing at the
nominal anchor. Evenly many arcs travel in each direction. An arc has two
observations, two seconds before and half a second after its anchor, on one
original clock. The fixed unpowered prefix leads to the anchor; budget, fuel,
physics and commands continue from the original scenario. All arms share each
input and offset. Offsets and direction variants belong to their original arc.
Give every planned start equal weight. The equal family sizes and two exposures
per arc also give each family and each physical arc equal initial weight.

Development has 6 arcs in each of four strata: near crossing, lateral overshoot,
short undershoot and high energy near crossing. The confirmation panel has 24
per family at physically disjoint anchor ranges: lower horizontal energy,
high fast overshoots, and steep undershoots. Recipes and inputs are sealed before
the first development flight. Confirmation inputs receive flights only after a
passing development audit and selection gate. They have no outcome-based admission
filter. Six independent training runs produced six frozen policies; in each
mode there are three seeds. Sample counts and uncertainty estimates for physical
arcs are conditional on those policies and these specified families.

## Development and release

For 24 arcs at two exposures, fly direct, crossing-time, lateral and combined
requests at exposure and after two planner intervals (one second). Each fixed
program hands over after its request resolves. Count requested, rejected and
applied maneuvers. Identical command tapes at a start represent one behavior.
Select the strongest fixed immediate arm by landing count, then mean cost of
successful flights, then declaration order: direct, time, lateral, combined.
The landings-first immediate hindsight choice is a development diagnostic.
Use the established 10 kg-equivalent threshold for a material difference at one
start. A landing gained over a failed arm counts separately as a rescue.

Release confirmation when all of the following hold:

- Some immediate alternative beats the fixed arm materially or rescues the
  landing on at least four distinct arcs across two families.
- The fixed arm beats at least one such winning alternative on at least four
  distinct arcs across two families. Count only actually distinct flown tapes.
- The mean positive hindsight saving on jointly successful starts, including
  zeros, is at least 5 kg-equivalent, or the hindsight choice rescues at least
  two distinct arcs.

Separately, a timing opportunity requires a delayed program to materially beat
or rescue against the best immediate program on at least four arcs across two
families. This criterion describes availability of useful waits. It cannot by
itself demonstrate learned waiting. If the selection gate holds the panel closed,
retain the development findings and finish the pass.

## Frozen confirmation and interpretation

Fly direct repaired Poly, the earlier fixed time request, the selected fixed
immediate arm and the six frozen policies. Run identical arms once per start.
Each family requires at least 90% verified landings for the candidate, zero
direct successes lost and the previous limits on shared landings: mean extra
fuel up to 5% of direct mean fuel, time up to 1 s and center error up to 0.25 m.
Assess all three families separately. Call the physical result seed-consistent
within this panel if the primary and at least one other sequential seed pass
in every family.

For added value from adaptive choices, the primary must pass the family physical
gates and lose zero successes of the selected fixed arm. On jointly successful
starts it must save at least 5 kg-equivalent on average against that arm, with
a positive one-sided 95% lower bound. Estimate the bound with 5,000 fixed-seed
paired resamples of complete arcs within family. This is a sensitivity estimate
for stratified simulated arcs. Small families, three training seeds per mode,
and this sampling design limit population inference. Fuel, time, center error,
overshoot, reverse travel and forecast-inclusive work are reported in their own
units. Work savings are descriptive. Keep physical failures, missing evidence
and resource faults distinct. End the allocation after this test even if an
improvement or a seed needs investigation.

## Evidence and limits

Use 384 development seals and up to 1,296 confirmation seals, one per unique
start and arm. Each includes an independent summary-versus-capture comparison,
controller/planner reconstruction, integrity and three neutral replays. Preserve
physical failures with their actual outcomes. A technical interruption can
resume the same immutable allocation without changing its population, policy or
thresholds. The experiment retains the original 90 s episode horizon and
24 million charged native work units per session. Per-stage outcome tables,
capture hashes, protocol hash, audit and decision receipts establish completion.
Full-flight transfer, controller changes and retraining are separate research
decisions.
