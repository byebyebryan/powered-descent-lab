# Descending sideways entries: braking-goal decision value

Authorized by the November 15 goal-loop request after the research review.
This is a new diagnostic population, not a rerun or qualification extension of
the earlier supplied-arc or arrival experiments. The controller is unchanged.

## Question and frozen contract

Can a short intermediate braking instruction improve complete flat airborne
landings over the existing direct Poly 132-pair timing search, and is choosing
that instruction meaningfully state dependent? The remembered overshoot belongs
to older terminal PDG evidence; it is not assumed to occur in this backend.

Reuse the retained timing-reference native library and its original compiled
source ledger. Arrival uses `native_pair_v2` with its existing 0.72 rad bound;
the final Poly burn has no identical fixed tilt clamp. Preserve vehicle, Earth
gravity, 120/60 Hz, target, original attitude/fuel/clocks, actual first-resolution
handoff, command ordering and the complete 132-pair continuation. Admission is
an attempt, not reachability. A deadline is neither an exact arrival time nor
an attitude guarantee. Finite-bank no-plan is not physical impossibility.

## Prospective inputs and choices

The development grid is the Cartesian product of initial center height
450/900 m, absolute horizontal speed 100/140/180 m/s, vertical speed -20/-50 m/s
and pad distance 800/1600 m: 24 physical originals, upright, zero initial angular
rate. Alternate travel direction by index; reflections are not extra originals.
All are actually descending. Use flat terrain and a 36 m target pad, no routes
or obstacles, and the unchanged 90 s operation budget. No feasibility filtering,
outcome replacement or post-outcome recipe edits.

Choices: direct plus six native endpoint-derived arrival goals. Recipe duration
is 2 or 4 s; braking strength is 0, 0.5 or 1 of
`min(g*tan(0.72), sqrt((Tmax/m)^2-g^2), abs(vx)/duration)`. Vertical thrust
acceleration is g; this preserves descending vertical velocity approximately,
not altitude. Preparation is zero, so native slew costs are retained. Native
witness endpoints supply the existing unchanged position/velocity windows;
construction failure remains a scheduled outcome. Witness reachability does
not qualify controller tracking or subsequent landing. Duration sets a physical
handoff location; it does not impose exact arrival time on the controller.

Before outcomes, freeze a simple physical rule: select the strong 4 s goal only
when the engine-off impact passes the far pad edge, abs(vx) >= 140 m/s and
`height + 4*vy > 100 m`; otherwise select direct. This is a comparator, not an
admission mask or a safety certificate. No policy sees IDs, families, seeds,
future states, hindsight winners or feasibility masks.

## Releases and decision gates

1. Freeze source, inputs, schedule and workspace preservation ledger. Cost pilot
   uses development indices 0/7/16/23, all seven Summary choices, with complete
   proof for direct and the strong 4 s goal. Reserve 30 million steps first.
   Software tests use distinct inputs and are accounted separately.
2. Release the remaining development roster only after the pilot accounting and
   source audit. Reuse pilot results without creating additional independent
   originals. Summary choices are exploratory until captured proof is complete.
3. Rank constants by composite success count, then fuel on the shared successful
   set of all constants, then fixed menu order. Hindsight chooses minimum fuel
   among composite-successful choices, or direct when none succeeds. Preserve
   per-choice native landing and instruction fulfillment separately.
4. Capture every unique direct, best constant, frozen-rule and hindsight choice
   on all originals, including failures. Recompute actual arrival predicates,
   preserve full physical/mission/integrity/replay evidence, regenerate goals,
   reconstruct controllers, check Summary equality and selected forecast contact.
5. Learning releases only after full proof and if hindsight exceeds both the
   best constant and the frozen rule: either >=2 additional complete landings,
   or >=1% mean fuel opportunity on common successes with >=3 originals saving
   >1 kg. At least two distinct choices must be selected. This is development
   opportunity, not a learned result or a population reliability claim.
6. If released and proof/cost reserves fit, generate 64 training, 16 validation
   and 24 confirmation originals with independent fixed seeds and continuous
   jitter of the declared physical variables. Freeze source, seeds, generator,
   reward, optimizer and selection before those outcomes. Train a small one-shot
   contextual-bandit selector from episode outcomes; keep direct available.
   No continuous goal updates or simultaneous lower-level learning. Confirmation
   compares the frozen selected policy with direct, best constant and physical
   rule, with full proof for every unique compared execution. No tuning follows
   confirmation. If prerequisites fail, record zero fresh inputs/updates and stop.

Fuel comparisons require complete successful instructions and verified landing;
crashes receive no efficiency credit. Success comes first. Overshoot, reversal,
flight time, saturation and actual handoff position/velocity/attitude explain
outcomes but are not rewarded independently. Charge all goal construction,
forecast, local-model, episode, replay and reconstruction steps. Report planning
cost; a larger maneuver menu is not a proof of global optimality or free compute.

## Bounds, preservation and delivery

Outer deadline: Unix 1794775821 (2026-11-15 20:50:21 UTC), including presentation.
Check it before each continuation, phase release and publication. Hard caps:
400 million campaign native/model/forecast/replay steps, 192 complete captures,
3 GiB new output/publication bytes, one native worker and 40 GiB free space.
Reserve complete proof before releasing dependent work. Pilot cost determines
later reservations; it cannot change inputs or thresholds. A failed source,
integrity, time or resource check stops the allocation and retains its receipt.
Tests and the maintained developer gate are separate software validation.

Use the established compact comparison tree and rich detail templates. Show
all Summary choices in clearly labelled exploratory charts; only complete proof
supports landing claims. Compare direct, best constant, physical rule and
hindsight without calling the latter a learned policy. Include requested goals,
actual handoffs, coast/ignition/contact, fuel and instruction failures. Preserve
the prior report link and expose evidence/source bindings. Publish at most two
bounded snapshots through the existing shared report service; do not start/stop
services or refresh earlier reports. No push or default promotion is authorized.

Own only `experiments/braking-goals/`, this plan and its execution record. Preserve
all pre-existing dirty/untracked work; validate its bytes before closure. Link
this dated study without committing another owner's documentation changes.

Research basis: [constrained subgoals](https://arxiv.org/abs/2006.11485),
[free-ignition constrained descent](https://arxiv.org/abs/1811.10803) and
[timed subgoals](https://proceedings.neurips.cc/paper_files/paper/2021/hash/b59c21a078fde074a6750e91ed19fb21-Abstract.html).
These motivate the architecture, not a guarantee for this executor. The earlier
[arrival result](arrival_planning_execution.md) remains a zero-learning,
landing-compatibility failure; it is not relabelled as learned arc shaping.
