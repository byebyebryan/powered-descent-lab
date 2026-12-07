# Terminal approach capability by starting motion

The [prior descent-target study](terminal_entry_approach_results.md)
found enough value to choose between two downward requests on fresh
flat starts. Both the learned approach and stock with the same terminal
controller landed 36/36, with a 1.67 m larger mean touchdown error
for the learned approach. The offset threshold largely separated apex
from descending starts. Moreover, the earlier roster balanced world
direction and horizontal velocity sign independently. All six shifted
apex holdout starts moved away from the pad.

[Standard flight report for the crossed screen](http://starship:8787/reports/3dbd2607e1672e91bdaf53dff68cb16bf5e37a1b9845500aec8a04129a556d09/report.html)

This screen asks whether the 14 and 20 m/s targets offer enough control
authority for stock-like performance within either start family.
The action is available to the frozen approach pilot during powered
downward requests while descending above 60 m of foot clearance.
The velocity tracker, existing live native ownership gate, and settled
centering remain the same. These are flat airborne starts with the
research branch's explicitly authored starting attitude.

## Registered comparisons

Sixteen independently drawn backgrounds supply four related starts
each. Eight backgrounds are apex and eight are descending. Each of
the two replication halves has one background per pad side and speed
band within each family. The speed bands are 4–6 and 8–10 m/s. Within
a background, both distances cross with horizontal motion toward and
away from the pad at one speed magnitude. Height, vertical speed,
vehicle, fuel, cargo, attitude, pad geometry, clock and wind conditions
are matched.

| Start family | Near offset | Far offset |
| --- | ---: | ---: |
| Apex | 110–125 m | 145–158 m |
| Descending | 15–30 m | 50–65 m |

The 64 starts each fly fixed 14 m/s, fixed 20 m/s, native stock with
settled centering, and ordinary stock. The frozen offset stump and the
14-apex/20-descending schedule select from the corresponding physical
captures. Four preselected starts, one per family and replication half,
also physically replay both derived policies to qualify that projection.

Same-terminal stock is the primary reference. Ordinary stock preserves
the original comparison. On each family the screen requires preserving
every reference landing, with mean paired fuel no more than 5% higher,
time no more than 1 s higher, and absolute center error no more than
0.25 m higher. The historical comparison by net landing count is
reported separately. The hindsight search first tests whether the two
targets could preserve all stock landings, then looks for one assignment
that meets all three cost bands together. Each target must add distinct
coverage on at least three independent backgrounds within a family, with
witnesses in both halves, to justify another fit. A coverage witness is
the sole target within all per-start stock bands or the sole target
landing on a stock miss.

The scope includes two in-support offset bands per family. Earlier
shifted apex distances of about 239–262 m and later expansion factors
remain separate tests. The four starts from a given background are
paired measurements for the screen. Leave-one-background-out ranges
and diagnostics reflect that grouping.

## Results

Both stock arms verified all 32 landings in each family. The fixed
targets missed different descending cases. The 20 m/s target also
missed one apex start in the near, toward-moving cell.

| Family | Target | Verified landings | Fuel vs same-terminal stock | Time | Center error |
| --- | --- | ---: | ---: | ---: | ---: |
| Apex | 14 m/s | 32/32 | +8.58% | +2.90 s | +2.05 m |
| Apex | 20 m/s | 31/32 | −10.70% | −3.90 s | +4.48 m |
| Descending | 14 m/s | 31/32 | −28.60% | −6.73 s | +1.37 m |
| Descending | 20 m/s | 31/32 | −35.49% | −8.53 s | +1.26 m |

Cost deltas use shared verified landings. The previous offset rule
picked 20 m/s on all descending starts and lost the near,
away-moving A/east/high case. Fixed 14 m/s landed that case
1.89 m from center. Fixed 14 m/s lost the far, away-moving
B/east/low case, where 20 m/s landed 1.93 m from center. The
frozen rule also lost the same near, toward-moving apex start
as fixed 20 m/s.

Apex failed the capability screen. Keeping every stock landing and
choosing the more centered verified arm on each start still gave a
+0.99 m mean placement gap. Each of the four apex cells exceeded the
+0.25 m allowance even with hindsight.

Pooled descending passed. The minimum-placement assignment used
14 m/s on 19 starts and 20 m/s on 13. It landed all 32,
used 32.67% less fuel, finished 7.73 s sooner and landed 0.27 m
closer to center than same-terminal stock. The 14 m/s target supplied
eight coverage witnesses across five backgrounds. The 20 m/s target
supplied four across three. Each appeared in both replication halves.

| Descending cell | Best achievable mean center error delta vs same-terminal stock |
| --- | ---: |
| Near, moving toward | +0.58 m |
| Far, moving toward | +2.43 m |
| Near, moving away | −1.03 m |
| Far, moving away | −3.07 m |

The away-from-pad cases provide enough placement margin for the pooled
result. The two toward-moving cells still fail their own placement
bands. On this exposed panel, a simple 14-near/20-far schedule lands
all 16 moving-away starts and averages 1.37 m closer to center than stock.
Applied to all descending starts, the same schedule lands 32/32 with
a +0.61 m placement gap. This is a post-hoc comparison.

## Handoff evidence

All 128 mediated flights reached native ownership. Five disarmed before
takeover. On apex starts, mean distance from pad center at the first
descending observation at or below 60 m was 26.03 m for 14 m/s and
45.47 m for 20 m/s. At the warm 24 m boundary, mean distances were
12.88 m and 24.04 m. Mean speeds toward the pad were 3.94 and 11.21 m/s
at that boundary. Both the arrival trajectory and the timing of takeover
differ. The screen does not isolate their individual contributions to
touchdown error.

## Proof and follow-up

The [roster generator](../experiments/course-planner/entry_crossed_roster.py)
sealed 64 inputs with zero direct or reflected origin twins against
500 historical scenarios and the previous 80, 24 and 84 rosters.
The first create-only attempt failed its manifest readback. The sealed
retry reproduced all 64 scenario hashes. The
[study runner](../experiments/course-planner/entry_crossed_study.py)
bound the previously qualified host and frozen checkpoint. Independent
readback verified all 256 comparison captures and eight identity
replays, including integrity, complete replay, reconstruction and three
neutral replays per capture. It recomputed 3,404 actor calls and
identified the first differing request at an identical observation for
all 64 target pairs. All 64 pairs changed the pre-handoff commands.
The [scorer](../experiments/course-planner/entry_crossed_analysis.py)
and separate readback agree on the paired comparisons, zero-loss
assignments and placement bounds.

The create-only evidence lives in
`outputs/course-planner/entry-crossed.pNGtOqcV/` in the main checkout.
The complete roster is in `roster-retry/` and the unsealed attempt
remains in `roster/`. The study seal, `screen/flights.json`,
`analysis.json`, `boundary-summary.json` and `readback.json` bind
the execution and decision.

A fresh descending-away confirmation can predeclare 14 m/s in the
15–30 m band and 20 m/s in the 50–65 m band, with both constants and
both stock references. Require the stock bands in each distance cell.
All of this screen's backgrounds informed that comparison. Keep apex
and toward-moving descending as approach-authority questions and examine
the sideways state carried into terminal before opening a new fit.
