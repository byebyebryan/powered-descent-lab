# Arrival planning: capability and decision value

Authorized by the October 27 goal-loop request. This pass follows the
[timing reference](timing_reference_execution.md) and keeps the controller,
native plant, fuel, clocks, contact limits, arrival tolerances, 0.72 rad tilt
bound and Poly arithmetic fixed. It performs no RL update or default promotion.
The [execution record](arrival_planning_execution.md) owns releases and results.

## Questions and contract

Separate reaching an arrival instruction, landing from its actual first
resolution, and useful state-dependent choice. One optional position/outbound-
velocity request precedes the existing 132-pair landing selector. A deadline is
not an exact arrival time or attitude promise. Keep direct landing available.
All alternatives use the same timing bank. Finite no-plan is not impossibility.

Reuse the frozen timing runtime and its absolute source ledger. New Python
orchestration has its own committed source snapshot; presentation uses current
maintained report components without relabelling captured source. No controller
implementation change is included. Local commits and new report delivery are
authorized; push and report-service lifecycle/configuration changes are not.

## Prospective schedule

1. Pilot on exposed composition originals 000/015/030/045: support and braking
   with 132-pair continuation (eight Summary executions). Capture 000/support,
   015/braking, 030/support and 045/braking. Check arrival-prefix identity against
   the complete retained 63-pair captures. Pilot cap: 25 million charged steps,
   four captures. Costs release later phase reservations, not different inputs.
2. Complete the same comparison on all 60 exposed composition originals:
   120 support/braking executions and complete captures, including failures.
   Reuse the sixty source-bound 132-pair direct captures; pilot repetitions stay
   separate. Preserve complete arrival feedback and native prefixes through
   first resolution. The former independent confirmation is now development.
3. Broader geometry uses exactly the 36 exposed original core states from the
   earlier airborne-arrival study: four angles (0/30/60/80 degrees), three energy
   bands and signed ballistic misses (-75/0/+75 m). Keep their original scenario
   bytes, including any ascending entries. Reflections are not new independent
   samples. Each state offers direct and two fixed native goal recipes:
   `support_short`: six seconds, gravity-support acceleration;
   `brake_long`: 7.5 seconds, gravity support plus acceleration removing 35% of
   initial horizontal velocity over that duration. Preparation is zero for
   every state; no metadata-dependent exceptions or post-outcome goal edits.
   Native witness endpoints define goals using unchanged tolerances. Retain
   failed construction without replacement; it is not controller admission or
   a fabricated flight. Charge construction and reconstruction work. Every
   admitted choice executes the corrected arrival controller and the same
   132-pair continuation, with complete captured proof.
4. Read-only development analysis selects a best fixed choice by complete
   instruction-plus-landing success first, then fuel on common successful
   originals, then fixed order direct/support/braking. Compare hindsight best
   per-state choice with direct and that best constant; report gains/losses,
   conditional fuel, individual and joint coverage and contact margins.
   A fixed winner alone does not establish a selection problem.
5. Independent confirmation is conditional. Its release requires every offered
   goal to construct, reach and verify landing throughout the prospectively
   designated 0/30-degree core (18 originals), no loss against direct, and at
   least 1% mean hindsight fuel opportunity against the best fixed choice with
   at least 10% of those originals saving over 1 kg. The 60/80-degree panel is
   predeclared stress, never merged into a core reliability estimate. Failure
   closes confirmation before new inputs or fits. Recovery findings are reported
   separately and do not retrospectively replace this fuel release criterion.
6. If released, freeze a small physical-state rule selected only on development,
   source, goal construction and independent generator before generating 60
   new originals: five per 0/30-degree x three-energy x two-miss-sign cell;
   radius jitter +/-10%, angle jitter +/-3 degrees (clamped at zero), ballistic
   miss magnitude uniform 25-100 m and both travel directions. Reject duplicate
   physical identities without replacing outcomes. Compare all three choices
   (180 captured executions) and assess the frozen rule, best fixed choice and
   direct. No fit, tuning or exclusion follows confirmation outcomes. Require
   complete arrival-plus-landing on all declared core choices for the engineering
   envelope claim; this sample is not a 99% population-reliability qualification.

## Evidence and accounting

Freeze each schedule and resource reservation before its outcomes. Capture
every scheduled new execution, including failed missions. Require physical,
mission, integrity and complete replay evidence, controller reconstruction,
regenerated-goal reconstruction, Summary equality and selected native forecast
agreement. Independent read-only analysis recomputes arrival predicates from
native observations and checks actual handoff equality. Never give crashes
fuel-efficiency credit or treat witness/goal alternatives as independent states.
IDs, family labels, future flown states and hindsight feasibility masks are not
policy observations. Any deployed model forecast is counted planning work.

Outer root: `outputs/arrival-planning/loop-20261027T073615Z`.
Initial head: `e3b9394`. Deadline: Unix 1793100975 (four hours).
Caps: 600 million native/model/forecast/replay steps, 450 captures, 12 GiB new
artifacts including publication snapshots, one native worker, 40 GiB free space,
zero optimizer updates. Publication is capped at four snapshots / 256 MiB.
Pilot, warmups, construction, faults and proof are charged; software tests are
separate. Reserve complete proof before execution. Stop on source, software,
resource or integrity faults; retain partial work and its receipts. Physical
misses remain outcomes and do not stop the scheduled diagnostic comparison.

Use the established compact mission tree and rich detail templates, with
direct/goal comparisons, requested position/velocity, local status, actual
handoff and downstream outcome. Preserve prior captures, editions, selectors
and foreign work. Missing instrumentation remains explicitly unavailable.
Run focused native/harness checks, the maintained developer gate, independent
source/evidence/accounting audits and desktop/phone browser acceptance.

## Research interpretation

[HIRO](https://arxiv.org/abs/1805.08296) motivates keeping the lower-level action
meaning stable. [Constrained subgoals](https://arxiv.org/abs/2006.11485) motivates
a bounded initial goal set; its guarantees do not qualify this controller.
[Free-ignition powered descent](https://arxiv.org/abs/1811.10803) motivates the
consistent timing baseline, not replacing native evidence with an ideal solver.
Zero useful choice headroom is a valid result. Controller repair, timing
amortization and subsequent RL each require their own hypothesis and pass.
