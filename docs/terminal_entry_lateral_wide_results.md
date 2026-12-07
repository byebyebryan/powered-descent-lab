# Wide flat evaluation of the frozen learned approach

The frozen horizontal-request student landed all 96 scored starts and met
the same-terminal stock competence criterion in all 12 groups. It retained
the scripted teacher's flight outcomes through fresh variation in pad offset,
clearance, speed, and load. The evaluation used the prior checkpoint, including
actor 419, with its original tracker, native handoff, and settled terminal
controller. The initial start family supplied the 20 m/s apex or 14 m/s
descending downward preset. [Frozen student experiment](terminal_entry_lateral_student_results.md)

[Open the standard flight report](http://starship:8787/reports/9df58f059d9e05f51ab1ccc92a86c43ecc42ef1fa5b404d4a38241181ac5bdfe/report.html)
to compare the 528 saved flights, including the native-fallback pairs.

## Sealed evaluation

The roster contains 120 independent flat scenarios. Six approach groups
cross apex near/far and toward/away motion, and descending near/far with
toward motion. Each group has eight nominal and eight shifted starts, balanced
by direction. Each shifted group has two distance-only, two clearance and
speed, two cargo load, and two combined cases. Starting fuel varies within
the source-family ranges. The combined cases carry 4,500 kg of cargo and span
76.881–296.156 m of foot clearance and 10.880–17.367 m/s of horizontal speed
across the two start families.

The 96 core starts each flew the student, scripted teacher, original actor
with the same downward preset, stock with the same terminal controller, and
ordinary stock. The 24 coverage probes each flew the configured native
fallback and its direct native reference, six apiece from pad, rising,
contact, and descending-away starts. The fallback selects ordinary Terminal
PDG from the initial frame on these probes. No student requests are issued.

Each of the 12 scored groups had to preserve every verified same-terminal
stock landing. On shared landings the student had to stay within +5% fuel
used, +1 s flight time, and +0.25 m mean absolute touchdown error. Fuel
percentage compares the paired arm totals on shared landings. The roster,
checkpoint, simulator and scoring rules were sealed before launch. The
verified roster has zero direct or reflected origin overlaps and zero checked
normalized-background overlaps with the predecessor cohorts.

## Results

| Arm | Verified landings | Shared with student | Student fuel delta | Student time delta | Student mean absolute center error delta |
| --- | ---: | ---: | ---: | ---: | ---: |
| Student | 96/96 | | | | |
| Scripted teacher | 96/96 | 96 | <0.01% | 0.00 s | <0.001 m |
| Original actor, same preset | 94/96 | 94 | −14.20% | −3.14 s | −2.695 m |
| Stock, same terminal | 95/96 | 95 | −26.21% | −7.64 s | −0.123 m |
| Ordinary stock | 95/96 | 95 | −25.88% | −7.53 s | −0.238 m |

All six nominal and all six shifted groups passed. The student recovered both
original-actor misses and the single start missed by both stock arms. The
student model changed actuator commands before native takeover on 96/96
starts relative to the original actor. The teacher shared every one of these
landing outcomes. All teacher and student handoff and disarm ticks matched.
The maximum teacher/student horizontal request difference was 3.10 m/s. The
maximum applied differences were 1.08 × 10⁻¹⁴ in throttle fraction and
6.11 × 10⁻¹⁵ rad in target attitude. At the largest request difference,
both flights issued zero throttle and a 0.75 rad attitude target. The student
retained the teacher's flight behavior under the current tracker to numerical
precision. The fuel and time savings characterize the hybrid approach with
either request source.

### Far-descending precision

Far-descending mean absolute placement passed against same-terminal stock in
both panels. Two shifted starts still overshot after the warm 24 m boundary.
The student and teacher landed 3.77 m and 2.06 m from center on those two,
compared with 0.80 m and 0.61 m for same-terminal stock. On another shifted
far-descending start the student and teacher landed 4.37 m from center, while
same-terminal stock landed 10.20 m away. The shifted far-descending group mean
favored the student by 0.20 m. The other seven starts averaged 0.60 m worse
than stock when that last pair is omitted as a descriptive sensitivity check.
These are useful regression cases for the approach and terminal handoff.

### Native fallback

All 24 fallback flights reproduced their reference's command tape, mission
outcome and flight metrics. Both branches landed 18/24. The six pad starts
crashed on their first physics tick with Terminal PDG from the ground. A
flat start-to-target mission from a pad needs to be compared with the working
phased launch and transfer controller when measuring end-to-end competence.

## Evidence and scope

The create-only evidence is under
`outputs/course-planner/entry-lateral-wide.jyoDxLwi/` in the main checkout.
`sealed-roster/input-seal.json` binds the 120 cases and their selection audit.
The earlier `launch-roster/` attempt stopped at input readback and is retained.
`study-seal.json` binds the runner and scoring contract. `test/flights.json`,
`readback.json`, `analysis.json`, `independent-scoring.json`, and
`teacher-parity.json` retain the matched comparison and checks.
The [roster generator](../experiments/course-planner/entry_lateral_wide_roster.py)
and [study runner](../experiments/course-planner/entry_lateral_wide_study.py)
provide the `generate`, `verify`, `register`, `fly`, `readback`, and `analyze`
commands. All 528 captures passed integrity, reconstruction, complete replay,
and three neutral replays per capture. Independent arithmetic agreed with all
12 registered gates. The prior 160-flight clearance readback reproduced its
existing receipt byte for byte.

This establishes transfer across the sampled flat start conditions with fixed
descent presets and the existing tracker and vehicle model. Each group has
eight starts, which is a limited sample for estimating rare failures.

### December 1 proposal and December 7 follow-up

The proposed scope expansion was a matched flight from the working phased native
launch and coast into eligible observed approach states. Check whether the
flown state reaches the student's approach window above the 60 m cutoff.
Freeze the current student and compare with ordinary native on level routes
before adding one geometry shift such as a difference in source and
destination elevation.

The [December 7 readback](learned_guidance_thread_handoff.md#what-the-real-transfer-handoff-looks-like)
checked that proposed handoff against 40 saved native flights. All 40 reached
the student's four observed ranges later in terminal control. This led to
the proposed boost comparison in the thread handoff.
