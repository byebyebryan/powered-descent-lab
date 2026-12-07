# Descending-away descent-target confirmation

The [crossed capability screen](terminal_entry_crossed_results.md)
found complementary 14 and 20 m/s targets on descending starts moving
away from the pad. The near/far schedule landed all 16 exposed starts
in that group and averaged 1.37 m closer to center than stock with the
same terminal control. Both replication halves informed the proposed
choice. This separate experiment measures its performance on new
backgrounds.

[Standard flight report for the descending-away confirmation](http://starship:8787/reports/9d1d5c24947d2330d1c46e0b878a38eb9efaaa81d770abc8a9a9522ebbb1b768/report.html)

## Registered design

The schedule selects 14 m/s at an initial absolute pad offset of 15–30 m
and 20 m/s at 50–65 m. The starting motion is descending and away from
the pad. These are the tested flat vehicle and two distance intervals.
The 30–50 m gap, toward-moving starts and apex starts are outside the
confirmation roster.

Sixteen independent backgrounds each provide one near and one far
start. Two replication halves each contain two backgrounds for every
east/west and 4–6/8–10 m/s initial horizontal speed combination. The
two starts on one background preserve the same velocity, attitude,
height, mass, fuel, world and target. Their initial horizontal position
differs. The roster is sealed before execution and excludes direct and
reflected historical origins and prior experiment backgrounds.

Each start flies the schedule, both constants, ordinary stock and stock
with the same settled terminal control. The schedule makes its decision
from the first observation. The previously qualified frozen actor,
velocity tracker, native take-over and terminal mode carry the request
to touchdown. The live actor-correction window remains the same as in
the previous screen.

The primary comparison requires zero lost same-terminal stock landings
in each distance interval and at least one shared verified landing for
paired costs. The additional fuel, time and absolute center-error bands
are +5%, +1 s and +0.25 m against that reference, in each interval.
The ordinary-stock results retain the zero-loss and historical net-count
comparisons. Value over the fixed targets is evaluated separately
under the same competence criterion. Each matched pair contributes one
independent background to sensitivity checks.

## Results

All five arms verified all 32 target landings. The frozen schedule met
the stock bands in both distance intervals against both references.
Each cell below contains 16 shared verified landings.

| Reference | Distance | Fuel | Time | Mean absolute center error |
| --- | --- | ---: | ---: | ---: |
| Same-terminal stock | Near | −26.54% | −6.19 s | −0.59 m |
| Same-terminal stock | Far | −35.16% | −9.19 s | −1.25 m |
| Ordinary stock | Near | −25.61% | −5.92 s | −1.26 m |
| Ordinary stock | Far | −34.91% | −9.08 s | −0.54 m |

Both fixed targets also met the primary bands in both distance intervals.
Fixed 20 m/s met both intervals against ordinary stock. Fixed 14 m/s
exceeded the ordinary-stock far placement allowance with +0.69 m.
The opposing misses seen on the exposed capability panel did not recur.
The registered test for added value from distance selection therefore
did not pass. On the near starts, fixed 20 m/s used 22.63% less fuel and
finished 3.43 s sooner than the schedule, with 0.18 m less mean absolute
center error. On the far starts, the schedule chose the same 20 m/s
target and reproduced its trajectory exactly.

The schedule passed both primary distance gates in each replication
half and after omitting each of the 16 backgrounds in turn. Near
placement deltas by half were −1.10 and −0.08 m, while far deltas
were −0.17 and −2.32 m. Omitting the near start where stock landed
9.93 m off center moves the near mean delta to +0.02 m, within
the +0.25 m band. Fixed 14 m/s passed the far primary gate
when pooled and missed the placement band in far half A (+0.72 m).
The independent sample size is 16 backgrounds. Transfer to the
two tested intervals is evidence for this descending-away slice.

## Proof and next experiment

The [roster generator](../experiments/course-planner/entry_away_roster.py)
sealed 32 starts and verified 16 distinct matched backgrounds.
No direct or reflected origin twins were found in the 500 historical
inputs or the previous 80, 24, 84 and 64 rosters. An early preflight
hit a contact-family constraint in the older sampler. The generator
now calls the maintained sampler only for descending candidates,
using the same predeclared seeds, and completed readback before flight.

The [runner](../experiments/course-planner/entry_away_study.py) bound
the predecessor evaluation, roster, frozen actor and native host
through their receipts. All 128 comparison captures and 32
schedule captures passed integrity, complete replay, reconstruction
and three neutral replays per capture. Each scheduled capture
reproduced the selected constant's protocol, commands, state trace,
episode, handoff and nonprofiling controller frames. Separate
readback reconstructed 877 actor calls and found a changed pre-entry
command tape on all 32 pairs of fixed targets. The
[scorer](../experiments/course-planner/entry_away_analysis.py)
and independent readback agree on the per-band verdicts.

The create-only evidence lives in
`outputs/course-planner/entry-away-confirm.NYl1OqBn/` in the main checkout.
Its roster seal, study seal, flight ledger, analysis and readback bind
the result.

Keep fixed 20 m/s as a reference for these descending-away starts.
For apex and toward-moving descending starts, the next development
test crosses the 14 and 20 m/s vertical targets with two lateral
requests on the same starts. Compare the unchanged pilot's horizontal
request with the scripted pilot's horizontal request. Substitute the
scripted component only when both request power above the existing
scope boundary. Keep the original coast choice, vertical target,
tracker, native handoff and settled terminal mode fixed across the
lateral comparison. Measure lateral offset and targetward speed at
60 m, native takeover and the warm 24 m observation. Require preserved
landings, improved placement within the affected cells and the stock
competence bands before independent confirmation. The
[earlier near-contact intervention](whole_motion_reflection_results.md)
provides a precedent for an x-only comparison on another population.
