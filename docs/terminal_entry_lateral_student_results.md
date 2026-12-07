# Learned horizontal requests before terminal entry

The [held-out lateral confirmation](terminal_entry_lateral_confirmation_results.md)
qualified a scripted horizontal request at 20 m/s downward for
apex starts and 14 m/s for descending starts moving toward the pad.
This experiment asks whether a learned horizontal request can
retain that behavior on independently sealed starts.

[Open the standard flight report](http://starship:8787/reports/f7dd049941ded4fd7b5a31c44e53a5512be10a11eb2cb645e5366493ab6382fc/report.html)
to compare all five arms and inspect the 240 saved test flights.

## Registered training and comparison

Two balanced, disjoint training panels each have 48 starts from
16 backgrounds. Only the scripted teacher flies these starts.
At every eligible observation, the dataset records the actual
horizontal request delivered to the tracker, including the
original request when the teacher passes it through. An
independent readback reconstructs the labels from the frozen
actor, script and flight trace.

The student fits a class-balanced decision tree of maximum depth
three to distinguish the teacher's two choices. Its inputs are
absolute pad offset, targetward velocity, vertical velocity and
foot clearance. It learns a reflected interpolation of powered
horizontal requests against pad offset. One branch uses the
interpolation. The other uses the original actor's horizontal
request. Both reciprocal panel fits supply action-error
diagnostics. One final checkpoint is fitted on both panels
before the test flights.

The student runs only where the original 20 or 14 m/s descent
override is eligible. Seed 419 still supplies the power or coast
decision. The vertical target, velocity tracker and settled
terminal controller are shared with the scripted and original
pilot arms. The original adapter still disarms at its first
descending observation at or below 60 m foot clearance, or
yields to native ownership.

The independent test uses another 48 starts on 16 flat backgrounds
with the same six distance and motion cells. The student, scripted
teacher, original pilot, same-terminal stock and ordinary stock
each fly every start. Counts require verified touchdown, mission
success, capture integrity and complete replay.

## Registered decision

The teacher must replicate the previous six cell gates. The
student must preserve every original landing, improve mean
absolute center error by at least 0.25 m on shared landings, and
improve in both halves and after each single-background omission.
At least five backgrounds must improve with a command difference
before either pilot gives native guidance ownership. It must
preserve all same-terminal stock landings and meet the +5% fuel,
+1 s flight time and +0.25 m placement bands.

Teacher retention has its own margins. The student must preserve
every teacher landing and stay within +5% fuel, +1 s flight time
and +0.10 m absolute touchdown error on shared landings. These
checks apply separately in every cell. Ordinary stock comparisons
and teacher and stock margins by half and omission are diagnostic.

## Training evidence

The three sealed panels use 144 starts on 48 distinct backgrounds.
The roster found zero direct, reflected or normalized physical
overlaps among them and the eight historical or preceding cohorts.
The first disk verification rejected tuple/list differences after
JSON serialization. After switching that check to byte equality,
all 144 scenario hashes matched the first preflight roster. The
completed seal is the only one used for flights.

The 96 teacher flights supplied 2,371 eligible requests, including
18 pass-through examples. The fitted tree uses two splits and the
reflected interpolation contains 2,354 knots, including the origin.
One reciprocal held panel matched all the branch decisions. On
the other panel, two of eight pass-through decisions used the
curve, with a maximum 5.58 m/s action error. The powered requests
were close in both folds. These diagnostics describe the learned
branches and their sparse boundary examples. The fixed final
checkpoint uses both panels. Collection took about 2 seconds and
the final fit plus both reciprocal diagnostics took about 0.04
seconds on the local simulator host.

## Held-out results

The student retained the teacher in all six cells and landed all
48 test starts. The teacher and both stock references also landed
48. The original pilot landed 46. Both teacher and student
recovered the two original apex misses.

| Start group | Student / original landings | Teacher retention cells | Full gate cells | Placement gain vs original | Fuel vs same-terminal stock | Time vs same-terminal stock |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Apex | 32/32 and 30/32 | 4/4 | 4/4 | 3.279 m | −23.52% | −8.223 s |
| Descending near, toward | 8/8 and 8/8 | 1/1 | 1/1 | 0.903 m | −22.92% | −4.355 s |
| Descending far, toward | 8/8 and 8/8 | 1/1 | 0/1 | −0.158 m | −24.63% | −5.058 s |

The apex placement comparison uses 30 shared original landings.
Each descending cell uses eight shared landings. Same-terminal
stock placement deltas were +0.021 m at apex, +0.074 m for near
descending and +1.017 m for far descending. The far-descending
cell also missed the original placement improvement, both-half
improvement and omission criteria. Removing either of the two
large misses still leaves the stock placement gap above 0.25 m.

The two large far-descending errors came from half A. The
east/low start entered the warm 24 m observation 6.37 m from
center at 6.71 m/s toward it, crossed center and landed 6.00 m
away. The west/high start reached that observation 4.02 m from
center at 3.96 m/s toward it, crossed center and landed 3.75 m
away. Same-terminal stock touched down 1.59 m and 0.028 m from
center on those starts. The teacher and student share those
arrival states and touchdown results. The traces establish
overshoot after those observations. Identifying which earlier
request or terminal decision drove it takes a further matched
intervention.

The two overshoots also had the lowest initial clearance, 91.5
and 96.1 m, and the highest mass in this cell. Their native
takeovers occurred at 2.5 and 3.0 s. The other six began at
129.9 m or higher and reached native takeover after 5.5–7.0 s.
The two starts span both ends of the cell's downward-speed
range. Clearance, mass and the available approach time are
associated with these outcomes in this sample.

On all 48 test pairs, student and teacher retained the same
native takeover and touchdown times. At matched actor requests,
the largest horizontal difference was 6.44 × 10⁻¹⁵ m/s
and the vertical requests agreed. The largest touchdown error
difference was 2.85 × 10⁻¹⁴ m. Five pairs had exactly
matching recorded command tapes. The reproduced landing
quality reflects the limited imitation task on the flat test
support.

The independent review queried the same trained classifier on
all 1,250 eligible teacher states and all 1,250 eligible student
states. Each set had six true teacher pass-through requests
and zero classifier disagreements. This complements the
reciprocal training-panel diagnostics, which exposed errors
near the sparse pass-through boundary.

## Reproduction and evidence

The [roster](../experiments/course-planner/entry_lateral_student_roster.py),
[runner](../experiments/course-planner/entry_lateral_student_study.py),
[model](../experiments/course-planner/entry_lateral_student_model.py)
and [scorer](../experiments/course-planner/entry_lateral_student_analysis.py)
are bound to the registration. A retained-case smoke test
reproduced eight reference command tapes and checked two
student adapters before launch. The independent readback verified
96 training and 240 test captures, reconstructed every training
label, refitted the exact checkpoint, and checked the student
requests against their visited states. On all 48 test starts a
student request changed an actual command before native takeover.
The student evaluated 1,250 eligible requests and changed the
horizontal component on 1,244. Exact-arithmetic scoring agreed
on all six cells. All 19 development checks and 31 focused
entry tests passed.

The create-only evidence lives under
`outputs/course-planner/entry-lateral-student.6Xnhbzm2/` in the
main checkout. The registration, `train/checkpoint.json`,
`test/study-seal.json`, `test/flights.json`, `readback.json`
and `analysis.json` bind the experiment and verdict.

## Next experiment

Freeze the student and teacher. Test fresh matched far-descending
starts with two initial foot clearances on each background.
Vary only the initial height. Keep mass, fuel, attitude, offset,
pad side, velocities and controller settings paired. Compare
touchdown precision against same-terminal stock and the original
pilot at each height. Use measured time to native takeover and
the 24 m arrival velocity to trace the outcome. This tests
whether the shared far-descending weakness depends on initial
clearance before changing training or the approach controller.
