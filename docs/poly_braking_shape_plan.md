# Poly timing quality and horizontal braking

[Documentation home](README.md) · [Prior recovery](poly_search_recovery.md)

This is a new bounded development study, not a reopening of the failed
[braking-goal learning gate](braking_goal_execution.md). It tests whether a
horizontal reference degree of freedom offers useful decisions after improving
timing selection. No training, fresh confirmation or default promotion belongs
to this allocation.

## Questions and controlled comparisons

1. Reproduce the saved `braking-paired-008` forecast with 90 preparation ticks
   and 5,760 burn ticks, and its mirror, inside the original 90-second episode.
2. Replace first-feasible recovery with complete fuel ranking in a declared
   finite timing bank. Preserve the original successful 132-pair decisions.
3. Compare horizontal braking biases `0, 0.5, 1, 2` with the same timing bank,
   fixed vertical shape and incumbent fallback for each mission.
4. At the timing-only selected coast/duration, vary only horizontal bias. This
   ablation distinguishes an actual horizontal change from retiming.

The 24 exposed conditions and their 48 exact directional executions are
diagnostics, not a fresh sample or 48 independent originals. The new recovery
choices affect the eight original conditions rejected by the old 132-pair
search. The other sixteen original conditions retain that search and flight.

## Controller and planning boundary

The planner supplies a finite candidate list containing preparation duration,
burn duration, vertical shape and horizontal bias. The executor fully forecasts
each candidate, selects the greatest remaining fuel among verified native
target contacts, and executes that exact reference in the original episode.
Equal fuel keeps the first declared candidate. A singleton list supplies a
prescribed witness. Resource exhaustion closes selection; it is neither a
partial optimum nor proof that a mission is physically impossible.

For positive bias, add a cubic horizontal-acceleration perturbation scaled by
`bias * entry_vx / burn_duration`. Its exact-discrete constraints are initial
value −1, final value zero, zero velocity sum, and zero position-weighted sum.
It therefore front-loads braking while retaining terminal x, vx and horizontal
acceleration. The continuous limiting coefficients `[-1, 9, -18, 10]` are not
the implementation: solve the discrete constraints at the actual tick count.
Bias zero uses the existing reference arithmetic and backend identity exactly.
The established vertical nullspace term is independent and remains fixed at
the prior selected value for each input, or absent for a prior no-plan input.

All thrust, fuel, preparation, rotation, body-contact and original-clock checks
remain authoritative. No angle limit is relaxed; no state, fuel or clock is
reset. Preparation coast is flown, not granted as free rotation. Defaults,
Policy 3, terrain, launch, transfer and arbitrary waypoint execution are outside
this study.

## Frozen finite bank

Use the union of the original 132 coast/duration pairs and the Cartesian product
of coasts `0.5, 0.75, 1, 1.5, 2, 3` seconds with burns
`6, 8, 10, 12, 14, 16, 18, 20, 24, 30, 36, 42, 48, 54, 60, 66, 72, 80, 89`
seconds, excluding candidates that exceed the original deadline plus four
residual ticks. Prepend the prior recovery incumbent at bias zero when one
exists; deduplicate identical candidates. Each positive-bias profile retains
this same zero-bias incumbent as a safety fallback. Report the actual selected
bias, including zero, rather than attributing every profile result to shaping.

The complete bank is a bounded reference, not a continuous or full recovery-bank
optimum and not a demonstrated real-time planner. Measure actual forecast
steps, algebraic actuation checks, selection wall time and ordinary-frame time.
Pilot the known witness condition before the matrix; retain and charge every
failed or stopped attempt. Do not silently shrink the bank to fit a budget.

## Evidence and value gate

Require full captured physical/mission/integrity/replay proof and exact
finalized Summary equality plus one joint controller/selection reconstruction
for new comparisons. The unchanged original successful flights may reuse
their old sealed captures only with exact execution-fingerprint, selected
timing and final-state parity; identify those as reused evidence, not new
captures or exact equality of differently labelled search feedback.

Success is primary. Fuel comparisons include only common verified landings;
also show elapsed time, pad overshoot, first-crossing speed and actual selected
actions. Overshoot is diagnostic, not an additional reward or automatic failure.
Mirror executions must agree, but are not independent statistical replicates.

The prospective opportunity gate is: no loss of the 44 retained successful
directional executions; at least 5% median fuel improvement on common successful
hard original conditions over timing-only; and at least 5% median advantage of
per-state hindsight profile choice over the best single fixed profile, with at
least two non-tied winning profiles (greater than 1% state-local difference).
This is an engineering screen, not statistical confirmation or an RL result.
If only a fixed profile helps, report a controller improvement. If the gate
passes, a later proposal must freeze independent conditions, a simple-rule and
supervised baseline, multiple fits, budgets and a fresh-test release rule before
training. Failure ends this allocation without forcing a larger action space.

## Execution bounds and delivery

Create-only root: `outputs/poly-braking-shape/20261117T010100Z`. Its allocation
allows three hours, 800 million charged native/forecast/model/replay steps,
512 episodes, 120 new captures, 2 GiB generated files, 128 MiB published files
and a 20 GiB free-space floor. Existing experiments, source runtimes and dirty
work remain protected by hashes. Build/runtime and harness identities are
frozen before flights. A corrective source epoch requires a distinct runtime
and retained attempt records; no previous result is overwritten.

Deliver the maintained compact tree and rich details with separate contrasts
for current recovery versus stronger timing and stronger timing versus shaping.
Include visual fuel/action/trajectory comparisons, search costs and rejections,
scope, proof reuse and the gate outcome. Publish through the shared HTML report
service without restarting servers. Run the maintained development gate and
commit reviewed owned changes locally; do not push.
