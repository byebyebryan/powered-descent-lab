# Learning a terminal approach descent target

The [settled centering study](terminal_settled_centering_results.md) retained
the landing recoveries from coordinated-braking suppression and improved
touchdown placement. On those fresh starts, the frozen learned approach still
used 7.12% more fuel and took 1.49 s longer than stock with the same terminal
control. Most of that cost accrued before the first warm 24 m boundary. The
eight apex histories accounted for the largest deficit.

This experiment tests whether the initial observation can select a useful
descent target. Mission completion at reasonable fuel, time and precision
remains the competence criterion. Adaptive value is a separate comparison
against the best fixed target. The scope is flat airborne starts in the game
simulator with one frozen approach pilot.

[Interactive comparison of learned, fixed and stock flights](http://starship:8787/reports/8655f132db955f96a8c67ed3b037a999b61791c01a5289a5056cf2d0c596aee5/)

## Flight contract

The actor from the original imitation seed 419 still chooses whether to
coast and what horizontal velocity to request. At tick zero the experiment
selects identity or a downward velocity target of 8, 14 or 20 m/s. A
nonidentity choice replaces only the vertical component of a powered
downward request while the ship is descending above 60 m foot clearance.
The correction disarms on the first descending request observation at or
below 60 m. The existing native takeover test runs first. The tracker and
the native terminal controller execute flight commands at 60 Hz.

On experimental flights the native controller engages settled centering at
its first descending half-second observation with positive foot clearance
at or below 24 m, strictly after takeover. Its existing 8 m suppression
latch runs on its own descent. Stock with the same terminal mode starts
native at tick zero. Ordinary stock starts native at tick zero with the
standard kernel. The [whole-motion research host](../examples/coast-ignite-policy/examples/whole_motion.rs)
provides the opt-in trigger.

## Fit and evaluation

The seal held 48 development parents and 36 untouched final parents.
Each of four apex and descending family-by-shift cells offered eight fit
and four validation parents. The final panel also included contact, with
six parents in each of six family-by-shift cells. The roster balanced
directions and excluded direct and reflected origin twins across splits
and retained rosters.

Every development parent flew all four actions. The fit ranks verified
landing count first, then mean regret relative to each parent's best
verified action. The cost sums fuel divided by 40, 30 or 20 kg for apex,
descending or contact, elapsed time divided by 1 s and absolute touchdown
center error divided by 0.25 m. A miss on a parent with any verified
landing receives the worst landed regret plus one. A parent that all arms
miss contributes one miss and zero regret to each arm.

The fit first selects the best constant in the order identity, 14, 8 and
20 for ties. A per-parent oracle must produce at least two distinct
actions that are each the sole lander, or beat every other verified
action by at least 0.1 cost unit, on three or more fit parents each. It
must also rescue at least two parents over the best constant or save at
least 0.5 composite units on average on shared fit landings.

If eligible, one decision stump can split on initial foot clearance,
absolute offset, targetward horizontal velocity, downward velocity or
total mass, with at least six distinct parents per leaf. The frozen
selector is evaluated on the 16 validation parents and flown on the
36 untouched parents with the fixed, identity, ordinary stock and
same-terminal stock arms. If the opportunity gate fails, the final panel
flies the four controls.

The ordinary-stock competence limits are at least as many verified
landings and shared means within +5% fuel, +1 s and +0.25 m center error.
The adaptive comparison covers untouched apex and descending parents.
It requires zero lost landings against the fixed target, at least two
rescues or at least 0.5 mean cost unit savings, and at least four
favorable parents whose approach command tapes changed. Contact
tests command parity outside the scope of the correction.

## Results

The 32 fit parents gave the best fixed choice, 14 m/s down, 32 verified
landings. The oracle averaged a 13.86-unit improvement on those same
landings. Identity, 14, 8 and 20 m/s had respectively 7, 9, 1 and 15
clear wins. The 20 m/s action alone landed on 28 of the 32 fit parents.
Five development apex flights with that target never entered native
ownership. Four crashed in the fit split and one landed through the
frozen tracker in validation.

The fitted rule selects 20 m/s at initial absolute pad offset at or below
140.521 m and 14 m/s above it. It and the fixed choice landed all 16
validation parents. Their mean regrets were 7.19 and 8.96 respectively.
On the final panel, the stronger target engaged on all 12 descending and
four of six nominal apex starts. Both arms chose 14 m/s on the six
shifted apex starts. All 12 contact parents issued the same requests and
commands under the fitted, fixed and identity arms.

| Untouched comparison | Verified landings | Shared | Fuel | Time | Absolute center error |
| --- | ---: | ---: | ---: | ---: | ---: |
| Learned vs best fixed | 36 vs 35 | 35 | −33.76 kg | −1.44 s | +0.19 m |
| Learned vs frozen pilot | 36 vs 36 | 36 | −16.15% | −4.16 s | +0.23 m |
| Learned vs ordinary stock | 36 vs 34 | 34 | −9.79% | −2.70 s | +2.26 m |
| Learned vs same-terminal stock | 36 vs 36 | 36 | −10.72% | −2.90 s | +1.67 m |

Deltas are paired means on shared verified landings. Fuel percentages
divide the paired mean difference by the reference mean. On the active
apex and descending parents the selector rescued one fixed-target miss,
lost none and saved 2.67 composite units across the 23 shared landings.
Sixteen parents had a verified change to the actual pre-handoff command
tape, including eleven favorable contributors. This passed the registered
adaptive gate. The learned choice did not meet all ordinary stock bands
in any of the six cells. Absolute center error exceeded the 0.25 m limit
in every cell. Shifted apex also used 7.45% more fuel and took 2.43 s longer.

The same-terminal stock recovered both ordinary stock crashes. The learned
selector's distinguishing recovery was on descending shifted 001, where
the fixed target crashed and both stock references landed. The adaptive
arm handed off at 3.5 s with −19.76 m/s vertical velocity. The fixed arm
handed off at 4.5 s with −14.04 m/s. The difference depends on the full
approach trajectory and incoming state.

Measured at each arm's own first warm 24 m boundary, the fitted policy
used 74.29 kg less fuel than same-terminal stock before the boundary
and 11.55 kg more after it. On the 12 apex parents, mean absolute offset
at that boundary was 23.24 m under the learned choice and 1.80 m under
same-terminal stock. Mean inward speed was 7.44 and 0.95 m/s respectively.
Those are differences in arrival state, with terminal mode held fixed.
The study did not intervene on individual components of that state.

The offset split largely separated starting families. All 12 fresh
descending cases used 20 m/s, compared with four of 12 fresh apex cases.
Only one of those four apex switches improved the composite score.
None of the eight validation apex cases chose 20 m/s. A post-hoc
comparison reconstructed from the flown arms, 14 m/s on every apex
and 20 m/s on every descending parent, also landed all 24 active cases.
It scored 0.60 composite units better on average than the fitted rule.
That diagnostic leaves the registered result intact and limits the claim
to value over one global fixed target.

The three fresh apex switches that worsened placement started with
horizontal velocity away from the pad. The sole improvement started
moving toward it. On apex nominal 003, the learned arm handed over 44.24 m
from pad center and touched down 7.52 m off center. Fixed 14 m/s handed
over 4.03 m from center and landed 0.03 m off center.

## Proof and evidence

There were six exact retained episode, command and frame comparisons.
All 192 development and 180 untouched final captures passed integrity,
complete replay and reconstruction, with three neutral replays per capture.
Separate readback recomputed the fit and paired comparisons, reconstructed
8,602 actor requests from the frozen checkpoint and captured observations,
and identified the first differing request at a shared observation for all
16 selected-versus-fixed changed prefixes.

Astra's code review caught a holdout guard that checked only for IDs
present in both development splits at once. The sealed panel already had
unique IDs and the independent audit confirmed the splits were disjoint.
The runner now checks both development lists against the roster and
rejects overlap with their union before flying. Deliberate overlap with
each split failed before output creation. A full reflight using the same
sealed cases matched all 372 command tapes, outcomes and reported
comparisons. The original runner bytes and the reproduction have
separate receipts.

The create-only evidence is at
`outputs/course-planner/entry-approach.N9LGeBfK/` in the main checkout.
Its roster, development and fresh seals bind the scenarios, scoring,
source, binary, checkpoint and decision. The
[study runner](../experiments/course-planner/entry_approach_study.py),
[fit](../experiments/course-planner/entry_approach_policy.py) and
[readback](../experiments/course-planner/entry_approach_audit.py) are
in the experiment worktree.

## Next comparison

Retain the selector as an experimental approach reference. On new
parents, cross initial offset with inward and outward motion within
apex and descending starts. Compare 14 and 20 m/s with the same terminal
controller and report the lateral offset and velocity at native takeover
and the warm 24 m boundary. Include the family-level schedule as a
reference. Fit another selector only if that comparison shows
repeatable value within a family at the stock placement margin.
