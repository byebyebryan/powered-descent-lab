# Research decision for airborne landing and flat transfer

The November 21 review supports keeping a learned operator above native deterministic
maneuvers. The [airborne checkpoint](airborne_rl_checkpoint.md) binds the flown
runtime, inputs, outcomes and weights. On prepared arcs, learned ignition landed
589/600 against 446/600 for the selected delay heuristic. Later experiments showed
that reaching a local request can still leave a poor landing. Score the full flight
and let the executor check the continuation from the actual handoff.

## How much could better selection have bought?

The repaired comparison used 34 physical arcs at three exposure times. All
eight strategies recorded 102 verified target landings. Against immediate Poly,
the fixed crossing-time request won on 48 starts, lost on 24 and was within the
10 kg-equivalent materiality threshold on 30. An observer who knew the cheaper
of these two outcomes for every start could save another **7.6 kg-equivalent
per start** over always asking for the time correction. This is a two-action
hindsight calculation on exposed starts. Other requests and new families can
have different opportunities. Sequential PPO 419, the declared primary,
averaged 74.6 kg-equivalent more than the fixed request and used less forecast
work. The native cost accounts for fuel, time and pad-center error.
[Objective and materiality](../experiments/course-planner/landing_objective.py)

For reproduction use both outcome tables in the repaired comparison named by
the checkpoint. For each start calculate fixed cost minus direct cost. Count
differences at or beyond either materiality threshold. Average the positive
part of all 102 differences, including zeros, for the hindsight saving.

## Close airborne request selection

Use development arcs to compare direct handoff, each immediate request and a
small declared set of waits from identical observations. Compare delay with the
best immediate action at the same exposure. Count genuinely different applied
commands, rejections and clean approaches. On the old development panel a useful
correction existed on 49/72 starts and a useful delay on 4/72.

Freeze the population, caps, eligibility, practical gain, comparator selection,
sample sizes and seed rule before observing the new flights. Hold out complete
arrival families and group offsets and mirrored instances of an arc. If the
development panel contains opposing useful choices, evaluate the frozen policies
on unopened arcs alongside repaired direct Poly and the best development-selected
fixed request. Carry the earlier time request if the selected comparator differs.
Score verified landings and lost direct successes first. Show paired fuel, time,
pad error, forecast work, overshoot and reverse travel per family. Report seeds
separately. Distinguish comparable landings across more conditions from a benefit
over the fixed policy. A predeclared work advantage can be measured separately.

Zero observed losses on 24 independent direct-successful arcs bounds the loss
probability at 11.7% on a one-sided 95% exact interval for a single sampled
family. Exposure offsets and replays do not enlarge that denominator. A small
panel can support a bounded decision. Reopen training only for a reproducible
miss on development that can be identified from observations available to the
policy. A refit would need its own untouched confirmation.
[Roadmap](roadmap.md#next-airborne-rl-pass)

## Following experiment: flat pad-to-pad transfer

The [feedback experiment design](flat_transfer_feedback_design.md) compares
choosing a guidance target once at launch with revising that same target
throughout transfer. A timed schedule measures how much the live observation
adds. The [completed flat-route comparison](flat_transfer_feedback_results.md)
used the apex multiplier. All three training seeds produced identical
scheduled and live command tapes at every held-out distance.

Hold the vehicle, fuel, gravity and pad geometry fixed. Start upright at rest.
At equal elevation, horizontal pad separation is the only varying physical
input. The original launch-only proposal would select a categorical apex
multiplier at liftoff. Use one deterministic launch executor, one handoff rule
and repaired Poly throughout all matched arms. Score the complete native flight from the
source pad, including failures before handoff. Keep the intact transfer
controller as a separate end-to-end reference.

The existing apex rule uses the route measured at its first boost window,
after takeoff. Specify when the multiplier and clamps apply, and what happens
on a flight that never enters boost. Multiplier 1.0 must reproduce the original
launch commands up to the common handoff. An experimental pad-start adapter must
derive the axis from pad locations, measure fuel from the real start, preserve
the clock and command tape, and verify mirrored flights. The airborne adapter
requires particular pads and a retrograde start.
[Transfer controller](../pd-control/src/transfer/mod.rs) ·
[Airborne adapter](../examples/coast-ignite-policy/src/approach.rs)

Use level 400, 800 and 1,200 m development anchors to check requested and
achieved apex, command diversity, crossing and handoff state, fuel, elapsed
time and touchdown. Plot the distance-by-request table before budgeting PPO.
Compare the reference rule, strongest fixed multiplier, a distance rule fitted
to development sweeps and the learned choice through the same executor. Account
for the fitted rule's full feedback and simulator cost. Reserve interior distance
intervals for interpolation and a band beyond development support for
extrapolation. Introduce elevation only after the level-ground result can be
interpreted. A later crossed comparison of launch selection and airborne approach
selection can attribute their separate contributions to whole flights.
[Transfer geometry](transfer_suite.md)

## Research informing the design

- A 3D monopod study used a parameterized jump above a lower-level controller.
  Its achieved motion could differ from the requested launch. It motivates
  measuring both and extending the evaluation through native touchdown.
  [Bussola et al.](https://doi.org/10.3390/s24154981)
- Adaptive planetary landing guidance used RL to choose parameters inside an
  established guidance structure. This provides precedent for the division of
  responsibility. Apex selection requires its own evidence.
  [Furfaro et al.](https://arxiv.org/abs/2003.02182)
- Procedural game experiments demonstrated sensitivity to the distribution of
  training and evaluation instances. Reserve whole physical families.
  [Cobbe et al.](https://arxiv.org/abs/1912.01588)
- Few-run benchmark comparisons showed substantial uncertainty across training
  seeds. Show all frozen fits and analyze variation across physical arcs separately.
  [Agarwal et al.](https://papers.nips.cc/paper/2021/hash/f514cec81cb148559cf475e7426eed5e-Abstract.html)
