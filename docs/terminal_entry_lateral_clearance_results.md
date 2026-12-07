# Starting clearance and far-descending placement

In the [learned horizontal request study](terminal_entry_lateral_student_results.md),
the student reproduced the scripted teacher across the held-out
panel. Both overshot the same two far-descending starts. Those
starts had the lowest initial clearance and the highest mass in
the cell. This experiment varies initial height within matched
starts to test the effect of clearance directly.

[Open the standard flight report](http://starship:8787/reports/f9f578cd2eb1a63e1af41c162453700b7e5f23d8657a0c9a9b429fb3b917e320/report.html)
to inspect both heights and all 160 flight records.

## Registered comparison

Sixteen independently generated far-descending backgrounds each
have a 94 m and a 140 m initial foot-clearance start. The two
halves, A and B, each contain two backgrounds per world target
side and per initial horizontal speed band. The offset remains
50–65 m and the velocity points toward the pad. All physical
inputs within a pair are identical after removing the initial
vertical position. Actual foot clearance is checked against the
native first observation at each height.

Five arms fly every start. The frozen student, scripted teacher
and original request share the 14 m/s descent target, original
coast decision, tracker and settled terminal controller. Both the
same-terminal and ordinary stock references fly the identical
scenario. The test binds the existing checkpoint, script, plant
and controller receipts before any flights.

## Registered decision

For each background and reference, compute the student's absolute
touchdown error minus the reference's error at each height. From
this relative error at 94 m subtract the corresponding error at
140 m. Positive values mean reduced clearance hurt the student's
relative placement. The primary reference is same-terminal stock.
The original request corroborates the result, and ordinary stock
provides a diagnostic comparison.

A robust material excess requires all 16 backgrounds to have
verified landings in all four flights for the comparison. Mean
excess must be at least 0.25 m, with a positive mean in each
half and every single-background omission. At least nine
backgrounds must have a positive excess. Report losses and shared
sample counts separately, and show each arm's own height effect.

The same test applies to the teacher. Attribution to the shared
approach requires the teacher to corroborate the student's result
and the student to retain the teacher at both heights. Student
retention requires no lost teacher landings and at most +5% fuel,
+1 s time and +0.10 m mean center error. Same-terminal stock
competence uses the original +0.25 m placement margin with the same
landing, fuel and time limits. These competence checks describe
each height. The placement interaction remains visible when
competence fails.

Record native takeover time, signed pad offset and velocity at the
first warm observation at or below 24 m, subsequent center
crossing and final touchdown error. These readings describe the
resulting flight. They can guide a follow-up intervention.

## Results

All 160 flights recorded verified target landings. Relative to the
140 m sibling, the 94 m start increased absolute touchdown error
on all 16 student pairs and all 16 same-terminal stock pairs.

| Controller | Mean error at 94 m | Mean error at 140 m | Low minus high |
| --- | ---: | ---: | ---: |
| Student | 2.467 m | 0.055 m | +2.412 m |
| Script teacher | 2.467 m | 0.055 m | +2.412 m |
| Original request | 3.097 m | 4.138 m | −1.041 m |
| Same-terminal stock | 2.477 m | 0.141 m | +2.336 m |
| Ordinary stock | 2.580 m | 0.155 m | +2.425 m |

The primary relative effect was +0.075 m for both the student
and teacher. Twelve backgrounds had a positive relative change.
The mean fell below the 0.25 m materiality threshold. Half A
averaged −1.125 m and half B +1.276 m. Single-background
omission means ranged from −0.271 to +0.668 m. The primary
evidence establishes a shared absolute precision loss when
starting lower. It leaves the size and direction of an extra
student penalty relative to stock unsettled.

The relative effect against the original request was +3.453 m.
Both halves had positive means, ten backgrounds favored this
direction, and omission means ranged from +2.993 to +3.801 m.
The teacher reproduced this result. The student placed closer
than the original at both heights. Its advantage fell from
4.083 m at 140 m to 0.630 m at 94 m, partly because the
original's absolute error improved at the lower start.

The student met all teacher-retention and same-terminal stock
margins at both heights. Compared with same-terminal stock it
used 31.07% less fuel and took 5.63 s less at 94 m. At 140 m
it used 26.27% less fuel and took 5.87 s less. Those stock
margins compare controllers and permit the absolute placement
loss at 94 m to remain visible.

## Approach and landing observations

| Measurement | 94 m | 140 m |
| --- | ---: | ---: |
| Student time to native takeover | 2.75 s | 6.09 s |
| Student mean absolute offset at warm 24 m | 8.17 m | 1.85 m |
| Student mean targetward speed at warm 24 m | 5.42 m/s | 1.37 m/s |
| Same-terminal stock mean absolute offset at warm 24 m | 11.60 m | 2.61 m |
| Same-terminal stock mean targetward speed at warm 24 m | 3.44 m/s | 0.99 m/s |
| Student center crossings after warm 24 m | 16/16 | 12/16 |
| Same-terminal stock center crossings after warm 24 m | 5/16 | 7/16 |

Every student flight at 94 m ended with its body beyond the
pad center along the approach direction. Same-terminal stock
ended short on 11 of those 16 starts. The largest student
placement error at 94 m was 6.61 m. The largest same-terminal
stock error was 10.23 m. At 140 m, the student crossed center
in twelve flights and its largest landing error was 0.219 m.
Warm arrival speed, crossing direction and final placement
together describe the failure pattern more precisely than
crossing incidence alone.

The continuation trace recorded zero applied settled-centering
updates on every student flight. Same-terminal stock recorded
centering updates on nine low starts and two high starts. These
activation counts help choose continuation controls for a
follow-up. They do not assign responsibility for either
placement error.

Late suppression was recorded on seven low student starts and
zero high student starts. Those seven ended an average 4.73 m
beyond center, compared with 0.71 m for the other nine low starts.
Four low stock starts recorded both centering and suppression.
They landed 4.46–10.23 m short. These are post-flight groups
defined by controller activation.

The student and teacher matched native takeover and touchdown
times on all 32 starts. Eight command tapes were byte-identical.
Their maximum matched horizontal request difference was
7.11 × 10⁻¹⁵ m/s, and their vertical requests agreed. All
283 eligible observations on each arm used the powered script
branch. This panel exercised the student's powered interpolation.

## Reproduction and next experiment

The [roster](../experiments/course-planner/entry_lateral_clearance_roster.py)
sealed 16 height-only pairs with zero direct or reflected origin
overlap after excluding clearance from identity. The independent
split check also found zero normalized background overlap with
the 144 preceding student fit and test starts. The
[runner](../experiments/course-planner/entry_lateral_clearance_study.py)
reused the frozen game executable, teacher and student checkpoint.
Readback verified all 160 hashes and outcome and replay tuples
and recomputed all body crossing records. Separate exact
arithmetic reproduced all six placement interactions from the
saved flight ledger. All 19 planner development checks and
39 focused entry tests passed.

The create-only evidence is under
`outputs/course-planner/entry-lateral-clearance.SfK487L4/` in
the main checkout. The roster seal, `test/study-seal.json`,
`test/flights.json`, `readback.json` and `analysis.json` bind
the inputs and results.

The next comparison can preserve the recorded prefix through
the warm 24 m observation and compare existing native terminal
continuations from the same state. Include student overshoots
and stock shortfalls. Compare ordinary terminal control,
late-braking suppression alone and settled centering. Require
exact replay of the original continuation before scoring changed
commands, landing and signed touchdown error. This tests how much
placement the terminal controller can recover before varying
the earlier horizontal request. The frozen student remains a
reference for that diagnostic.
