# Held-out lateral approach confirmation

The [development screen](terminal_entry_lateral_results.md) selected
script-assisted horizontal requests with a 20 m/s descent target for
apex starts and a 14 m/s target for descending starts moving toward
the pad. The confirmation freezes each choice on fresh backgrounds
and retains the original horizontal request at the same vertical
target, same-terminal stock, and ordinary stock on every start.

[Open the standard flight report](http://starship:8787/reports/f93f06ec8f6058fa1a529baff2b1a0e5b7652b0dc666afecf12354434c01c115/report.html)
to compare the four arms and inspect all 192 saved flights.

## Registered comparison

The panel uses 16 independent flat backgrounds and 48 starts. The
eight apex backgrounds cross two distances with motion toward and
away from the pad. The eight descending backgrounds each supply two
toward-moving distances. Apex distance bands are 110–125 and
145–158 m. Descending distance bands are 15–30 and 50–65 m. Each
half contains one background per family, target side, and 4–6 or
8–10 m/s initial horizontal speed band. The generator excludes
direct and reflected matches and normalized background overlap
with the historical and earlier experimental cohorts, including
the development flights.

Seed 419 supplies the pilot requests and still chooses whether to
coast. While the frozen descent override is eligible, the assisted
arm takes the scripted horizontal component when the script requests
power. It retains the original vertical request for that observation.
The override disarms at the first descending actor observation at
or below 60 m foot clearance. Native takeover ends actor authority.
Both pilot arms use the same velocity tracker and settled Terminal
PDG. The same-terminal stock reference uses that terminal control
throughout its flight.

## Registered decision

Each cell must preserve every original landing and improve mean
absolute touchdown error by at least 0.25 m on shared verified
landings. Both halves and every single-background omission must
show a placement improvement. At least five backgrounds must
improve with a verified command difference before either pilot
hands over to native guidance.

The assisted arm must also preserve every same-terminal stock
landing and stay within +5% fuel, +1 s flight time, and +0.25 m
absolute touchdown error on shared landings. A family confirms
only if every one of its cells passes. Ordinary stock, stock
comparisons by half, and stock comparisons with one background
omitted are diagnostic. Report touchdown errors for rescued and
lost cases, including how they change the stock comparison.
The terminal entry landmarks describe the state delivered to
native guidance. Landing counts require the physical, mission,
integrity and replay checks on the saved flight.

## Results

Both frozen settings passed every registered cell. All 48 assisted
flights and both sets of 48 stock flights recorded verified target
landings. The original pilot landed 47. Its one miss was the far
toward-moving apex start from the B/west/high background. The
assisted pilot touched down 0.094 m from center on that start,
and both stock references touched down 0.201 m from center.

| Family and descent target | Cells passed | Assisted / original landings | Placement gain vs original | Fuel vs same-terminal stock | Time vs same-terminal stock | Placement vs same-terminal stock |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Apex, 20 m/s | 4/4 | 32/32 and 31/32 | 2.874 m | −26.86% | −9.334 s | +0.010 m |
| Descending toward, 14 m/s | 2/2 | 16/16 and 16/16 | 1.929 m | −24.01% | −4.559 s | −0.144 m |

Placement gain against the original uses 31 shared apex landings
and all 16 descending landings. The same-terminal stock comparison
includes the rescued flight. All six cells also meet the stock bands
when compared with ordinary stock.

| Start cell | Original and assisted shared landings | Mean placement gain vs original | Fuel vs same-terminal stock | Time vs same-terminal stock | Placement vs same-terminal stock |
| --- | ---: | ---: | ---: | ---: | ---: |
| Apex near, toward | 8 | 2.537 m | −27.01% | −8.816 s | +0.005 m |
| Apex near, away | 8 | 2.719 m | −27.35% | −9.773 s | −0.009 m |
| Apex far, toward | 7 | 3.366 m | −26.01% | −8.790 s | +0.019 m |
| Apex far, away | 8 | 2.935 m | −27.05% | −9.956 s | +0.024 m |
| Descending near, toward | 8 | 0.679 m | −23.39% | −4.336 s | −0.156 m |
| Descending far, toward | 8 | 3.178 m | −24.62% | −4.782 s | −0.131 m |

The development far-descending result had a +0.393 m placement
gap to stock in half B. In confirmation, all eight flights in that
cell landed under both original and assisted requests. Assisted
mean absolute error was 0.131 m below same-terminal stock. Both
halves favored assistance, by 0.212 m in half A and 0.049 m in
half B. With no rescue or loss in that cell, the full stock
comparison, the shared-original subset and the rescue-excluded
comparison have the same eight pairs.

Near descending had the smallest placement gain over the original.
Its smaller half improved by 0.175 m and its least favorable
single-background omission improved by 0.208 m. The registered
half and omission checks require a gain in direction. The 0.25 m
threshold applies to the full cell, which improved by 0.679 m.

## State delivered to terminal guidance

The first differing request was isolated to the horizontal component
at an identical observed state. All 48 assisted flights changed a
command before either pilot's native takeover. The readback
reconstructed 2,447 actor requests, including 1,178 horizontal
substitutions. The 24 m arrival measurements include every pair.

| Family | Measurement | Original | Assisted |
| --- | --- | ---: | ---: |
| Apex | Mean absolute pad offset at native takeover | 42.33 m | 0.87 m |
| Apex | Mean absolute pad offset at the warm 24 m observation | 24.11 m | 0.18 m |
| Apex | Mean horizontal speed magnitude at the warm 24 m observation | 11.07 m/s | 0.15 m/s |
| Descending toward | Mean absolute pad offset at native takeover | 23.14 m | 9.22 m |
| Descending toward | Mean absolute pad offset at the warm 24 m observation | 8.37 m | 2.14 m |
| Descending toward | Mean horizontal speed magnitude at the warm 24 m observation | 4.28 m/s | 1.30 m/s |

These observations describe the trajectory effects of changing the
horizontal request. It also changes future observations. The same
native controller sees the resulting arrival state in each arm.

## Reproduction and evidence

The [roster generator](../experiments/course-planner/entry_lateral_confirm_roster.py)
checks the historical inventory and six subsequent cohorts and
reconstructs the independent input seal. The first preflight seal
and two later seals contain the same 48 scenario bytes. The final
seal binds the lint-clean generator after preflight corrections and
is the only confirmation roster flown.

The [flight runner](../experiments/course-planner/entry_lateral_confirm_study.py)
uses the retained native executable, frozen pilot and byte-matched
script. Before launch, it reproduced eight selected development
flight command tapes, outcomes, costs and arrival boundaries,
including the prior descending crash and rescue. All 192 held-out
captures passed integrity, complete replay, reconstruction and
three neutral replays per capture. The [scorer](../experiments/course-planner/entry_lateral_confirm_analysis.py)
and a separate exact-arithmetic check agreed on every criterion.
The independent review also reopened all 192 captures and matched
their outcomes, costs, source identities and substituted requests
against the saved traces. All 19 planner development checks and
22 focused entry tests passed.

The evidence is under
`outputs/course-planner/entry-lateral-confirm.lWJVHGih/` in the
main checkout. The flight inputs are in `launch-roster/`. The
study seal, `confirmation/flights.json`, `readback.json`,
`analysis.json` and `independent-scoring.json` link the flight
records and decisions.

## Next experiment

Use the frozen script as a teacher for a bounded horizontal
request policy. Collect training data on new backgrounds and keep
the candidate's vertical targets, power/coast decisions, velocity
tracker and native terminal controller fixed. Test the candidate
in closed-loop flight against the scripted teacher, original
request and both stock references on a separate panel. Retain all
six cell gates, and report near-descending sensitivity by half
and single-background omission.

The confirmation covers eight independent backgrounds per
family in the registered flat conditions. It establishes a
repeatable target for learning. Transfer to a shifted envelope
and retention of the scripted gains by a learned policy require
their own tests.
