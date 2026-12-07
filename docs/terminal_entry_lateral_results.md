# Lateral request authority before terminal entry

The [crossed descent-target study](terminal_entry_crossed_results.md)
found that even hindsight selection between 14 and 20 m/s could not
meet the placement band on apex and toward-moving descending starts.
The [descending-away confirmation](terminal_entry_away_confirmation_results.md)
established stock competence on its two tested distance intervals.
This separate development screen tests whether a different horizontal
request can improve the state carried into terminal guidance.

[Open the standard flight report](http://starship:8787/reports/717fdaa37ad85fdec95b44c0df073adf95603855381dd09e243b27fe4793a6ce/report.html)
to compare all six arms and inspect the saved flight details.

## Registered intervention

The starting population is flat, with the previously qualified game
vehicle and an explicitly authored starting attitude. Sixteen
independent backgrounds provide 48 starts. The eight apex
backgrounds each cross near and far with motion toward and away
from the pad. The eight descending backgrounds provide near and far
toward-moving starts. The distance intervals are 110–125 and
145–158 m for apex, and 15–30 and 50–65 m for descending. Each half
contains one background per family, pad side, and 4–6 or 8–10 m/s
horizontal speed band. Siblings share all other physical inputs.

Each start flies six arms. Both 14 and 20 m/s downward targets have
a control and a script-assisted lateral arm. Ordinary stock and stock
with the same settled terminal control serve as references.

At an eligible powered downward request, the assisted arm asks the
byte-matched [scripted pilot](../experiments/course-planner/whole_motion_pilot.py)
for its current request. If the script requests power, the assisted
arm uses its horizontal component and keeps the same vertical
request as the original arm would issue at that observation. The
frozen pilot still makes the coast decision. For each arm the
existing scope stops at native takeover or disarms on the first
descending actor observation at or below 60 m foot clearance.
The velocity tracker, native ownership gate and settled terminal
control use the same logic. A changed horizontal input changes the
succeeding trajectory and therefore the states observed by the pilot.

## Registered decision

For each of the six start cells and each vertical target, the
assisted arm must preserve all matched original landings, improve
mean paired absolute center error by at least 0.25 m, improve
placement on at least five independent backgrounds with an actual
pre-entry command change, and improve in both halves and after
omitting each background in turn. It must also preserve all
same-terminal stock landings and meet the +5% fuel, +1 s time
and +0.25 m placement limits on paired landings. Ordinary stock
is a secondary comparison.

A single assisted target must pass every cell of its family to
advance to an independent confirmation. Individual cell passes
remain developmental findings. The study reports lateral offset
and actual targetward speed at the descending 60 m observation,
native entry, and the warm 24 m observation, with boundary coverage
and touchdown proof.

## Results

Script-assisted horizontal requests improved placement in every
matched target-by-cell comparison. They preserved every original
landing. Nine of the 12 comparisons passed the complete cell gate.
Two fixed combinations passed every affected cell in their family.

| Family | Combination | Passing cells | Verified landings | Mean placement gain vs original | Fuel vs same-terminal stock | Time vs same-terminal stock |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Apex | Assisted 20 m/s | 4/4 | 32/32 | 2.76 m | −23.25% | −7.85 s |
| Descending, toward | Assisted 14 m/s | 2/2 | 16/16 | 1.22 m | −22.77% | −4.40 s |

Placement gains against the original request use shared verified
landings. There were 32 such apex landings and 15 descending
landings. Both combinations also passed the stock bands in each
cell against ordinary stock. Same-terminal stock landed all 48
starts. The only miss among the six arms occurred under original
14 m/s on descending B/east/high/far/toward. The matching assisted
14 m/s flight landed.

Assisted 14 m/s passed the two apex away-moving cells. Both
toward-moving apex cells exceeded stock fuel and time limits,
even as placement improved. Assisted 20 m/s passed the near
descending cell. Its far descending touchdown error averaged
0.52 m more than same-terminal stock, beyond the 0.25 m band.

Far descending at assisted 14 m/s averaged 0.13 m more absolute
touchdown error than same-terminal stock across the full cell.
The full cell passed the stock placement band after omitting each
background in turn. Half B averaged 0.39 m more error than stock.
The rescued flight touched down 2.25 m from center and contributed
82% of the assisted arm's total absolute error in the descending family.

## Arrival state and authority

The first differing request in each pair occurred at an identical
observed state and differed only in the horizontal component.
Both assisted arms changed an actual pre-entry command tape on
every start. Across 96 assisted flights, the adapter changed 2,858
horizontal requests, including 965 strict sign reversals.

| Combination | Landmark | Mean distance from center, original to assisted | Mean horizontal speed magnitude, original to assisted |
| --- | --- | ---: | ---: |
| Apex, 20 m/s | Native takeover | 44.46 → 0.41 m | 5.31 → 0.35 m/s |
| Apex, 20 m/s | Warm 24 m boundary | 23.23 → 0.12 m | 11.25 → 0.06 m/s |
| Descending-toward, 14 m/s | Native takeover | 23.98 → 9.23 m | 3.35 → 3.48 m/s |
| Descending-toward, 14 m/s | Warm 24 m boundary | 9.57 → 2.01 m | 4.44 → 1.23 m/s |

All paired flights represented in this table reached both boundaries.
The horizontal request had substantial authority over the state
handed to terminal guidance. Descending-toward arrivals were already
closer at takeover, while their mean horizontal speed magnitude
increased slightly there and fell by the warm 24 m boundary. These
paired measurements capture the total effect of changing the request,
including changes to later states and their subsequent observations.

## Proof and next experiment

The [roster generator](../experiments/course-planner/entry_lateral_roster.py)
verified 48 fresh starts and 16 distinct backgrounds with zero direct
or reflected origin and background matches across all six predecessor
inventories. The preflight resolved two receipt field mismatches and
added the latest 32-case confirmation to the exclusion checks before
the seal and before flight. The seal binds the exact roster generator
source used to produce and verify the cases.

The [runner](../experiments/course-planner/entry_lateral_study.py) binds
the scripted source to the retained teacher bytes and verifies the
same native host, pilot and terminal control. All 288 captures passed
integrity, complete replay, reconstruction and three neutral replays
per capture. Separate readback recomputed 5,875 actor requests,
reconstructed every assisted change at its actual observed state and
checked the first differing request and command of each pair. The
[scorer](../experiments/course-planner/entry_lateral_analysis.py) and
separate paired readback agree on all 12 cell decisions.

The create-only evidence is at
`outputs/course-planner/entry-lateral.9V4KO1JL/` in the main checkout.
The roster seal, study seal, `screen/flights.json`, `analysis.json`
and `readback.json` bind the result.

Freeze assisted 20 m/s for apex and assisted 14 m/s for
descending-toward. Confirm each on independent backgrounds with
its same-target original request and both stock references. Keep the
cell-by-cell landing, placement and cost checks. These combinations
were selected on exposed developmental flights, so that comparison
will test whether the observed gains transfer before any selection
or policy fitting.
