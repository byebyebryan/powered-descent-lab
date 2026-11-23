# Late steep-undershoot recovery

The [airborne selection study](airborne_selection_results.md) exposed a shared
miss on the late start of `heldout-steep-undershoot-21`. Its early start
landed with all nine programs. This follow-up uses the original scenarios,
exposure clocks, landing bank and six policy checkpoints.
The [flight report](http://starship:8787/reports/008b31d087e526fd3d64e4f0412308254474ca1aca88da000f4251b94ef5c8a3/)
includes the repaired flight and the remaining development miss.

## How the landing was lost

Direct Poly arrested the descent 15.5 m above the pad surface. The vehicle
was already about 635 m past the target and still moving sideways at 139 m/s.
All four horizontal braking forecasts failed. The earlier repair had worked on
Mission 68 at about 325 m altitude, where there was room to turn sideways.
Here the fallback held the vehicle upright through the original deadline.
It finished about 11.55 km from the pad.

The primary sequential policy failed earlier. It requested a crossing-time
correction eight times. Each rejection consumed another half-second of the
live flight. The engine stayed off and the vehicle crashed 3.96 s after the
late exposure, with all its fuel still aboard.

## What changed

After its existing post-arrest horizontal options fail, Poly forecasts a
braking burn at 45 degrees that retains upward thrust. It tries the same
four durations as the horizontal search. A candidate needs ground clearance,
fuel for an upright arrest and a complete forecast of landing on the pad.
At the end of an admitted burn the controller searches again from the live
state. If the landing search still fails, Poly can brake lateral drift while
holding altitude, provided the native forecast keeps ground clearance and
fuel through the original deadline and brings lateral speed to at most 1 m/s.
A timeout remains a failed mission.

The sequential executor checks whether coasting through a rejected request
would lose an immediately available landing. It compares handing off to Poly
now with holding the actual coast command for one decision interval and then
handing off. Both forecasts start from the current physical state and share
the flight's work budget. The policy can make another decision if the delayed
handoff still lands. When immediate handoff lands and the delay loses that
landing, the executor hands off now.

## The repaired flight

All nine programs landed both exposures with complete native mission and
replay evidence. On the late exposure they flew the same engine commands.
Direct Poly took over at tick 300. The primary PPO's first crossing-time
request qualified for a one-second correction, then PPO chose direct at tick
420. Those first 120 ticks produced the same commands as the beginning of
direct Poly's arrest. The primary spent 1,037,984 charged steps to fly the
trajectory that took direct Poly 339,694 steps.

Both reached the low-altitude arrest at tick 1400. Half a second of inclined
braking still yielded no landing. A one-second burn gave a verified handoff
18.16 m above the surface at tick 1520. The vehicle returned to the pad,
landing 0.78 mm from center at tick 9500. It used 2,290.20 kg and flew for
76.67 s after the late exposure. Its furthest excursion was 1.54 km beyond
the pad edge.

A separate capture on the same tick-300 exposure asked for an impossible
1,000-second crossing-time gain. Its shortlist was empty. The guard forecast
a crash if Poly began at tick 360, handed off at tick 300 and reproduced the
direct landing. Independent initialization at tick 360 also crashed. The
forced-rejection capture passed integrity, controller and planner
reconstruction, and three neutral replays.

## Regression results

On the original 144 held-out starts, all nine programs landed 144/144.
The engine command tapes for the 1,287 previous successes matched exactly.
All nine new successes came from the late steep undershoot. The repaired
primary PPO saved 17.92 kg and 0.86 s per landing against direct Poly. Fixed
lateral saved 60.78 kg and 2.68 s. The primary used 2.43 times the work of
direct Poly, and fixed lateral used 3.90 times. The repair closes the shared
miss. The earlier conclusion about the cost of choosing a request still holds.

On the older airborne panel, all eight programs retained all 102 landings
apiece. All 816 engine command tapes matched the earlier captures, including
the Mission 68 recovery.

On the development schedules, 383/384 landed, up from 379/384. Every earlier
success kept its command tape. Four previously unsuccessful delayed
corrections landed. On `development-lateral-overshoot-04` late, both the
delayed lateral and delayed combined requests triggered the guard. Immediate
handoff landed and another rejection interval would have lost it.
The remaining miss was the late exposure of
`development-high-energy-crossing-04` with two explicit waits before direct
Poly. At the 90 s deadline it was hovering 200.5 m above the surface, 4.16 km
from the pad, with effectively zero lateral speed and 3,880 kg of fuel. This
is a failed mission.

## Reproducing the comparison

The create-only capture directory under the main checkout is
`outputs/course-planner/airborne-recovery-repair.t29VOLFE/`.
Commit `876a565` preserves the 187 native source files identified by the build
and all 19 Python files in the frozen comparison runner.
`candidate-source/` retains the native build inputs and
`runtime-source-identity.json` records the extension digest separately from
the Python interpreter digest. The release extension has SHA-256
`b90223ae7b896aecdbe5eb2d40bec102f5e1c9bd67ebd1f4c147740a2ef44e4b`.

The comparison ran from `comparison/source/` against
`comparison/protocol.json`, SHA-256
`271c1964092e61739225f82408cd017b1d4e270ea5eea47ee9e1f8da4c190bc9`.
The first declaration stopped while binding the identity path, before any
flights ran. `comparison-declaration-correction.json` records the one-line
driver correction and both source hashes. The original flight study is intact.

The three comparison result files contain per-arm retention and command-tape
counts. `development-regression/result.json` covers the separate delayed
schedules and `rejected-request/result.json` binds the forced-rejection
capture. `one-interval-{original,candidate}.json` records the independent
tick-300 and tick-360 direct continuations.

To recheck the saved comparison, set `repair_root` to the capture directory
above and `study_python` to the Coast Ignite Python interpreter. Run from the
experiment worktree. The current verifier checks the two-exposure repair case,
all 1,296 held-out flights and all 816 older-panel flights against their own
archives. The development schedules have a separate result.

```sh
rtk proxy "$study_python" -B experiments/course-planner/airborne_repair_check.py verify \
  --output "$repair_root/comparison" --stage repaired-panel \
  --protocol-sha256 271c1964092e61739225f82408cd017b1d4e270ea5eea47ee9e1f8da4c190bc9
```
