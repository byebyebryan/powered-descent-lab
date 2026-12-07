# Live terminal handoff on fresh mixed-start flights

Live terminal handoff landed 231 of 240 flights across 80 fresh parents. It
recovered 51 learner misses and lost seven learner landings. The fixed clock
landed 230 of 240. Stock guidance landed 78 of the 80 parents and set the
stronger fuel, time and placement reference on shared landings.

[Interactive flight comparison](http://starship:8787/reports/14454751ffe561945dbbc87f99d38e558f5121c4057ae8aadbe4e2bc77107e8f/)

This checkpoint tests whether a frozen learned approach can hand over to
standalone Terminal PDG across different starts. The
[retained matched study](terminal_handoff_results.md) found that Terminal PDG
recovered every missed landing among 59 eligible saved approaches. The live
experiment checks for that same arrival condition during the flight.

## Fresh outcomes

| Start family | Frozen learner | Live gate | Fixed clock | Guarded clock | Stock PDG |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pad | 40/48 | 48/48 | 48/48 | 43/48 | 16/16 |
| Rising | 37/48 | 47/48 | 47/48 | 43/48 | 16/16 |
| Apex | 32/48 | 45/48 | 47/48 | 38/48 | 16/16 |
| Descending | 41/48 | 48/48 | 45/48 | 44/48 | 15/16 |
| Contact | 37/48 | 43/48 | 43/48 | 43/48 | 15/16 |
| All | 187/240 | 231/240 | 230/240 | 211/240 | 78/80 |

The gate fired in 236 of 240 trials. All four no-switch trials were
pad starts that the frozen learner landed. The 51 learner misses recovered
by live handoff involved 44 distinct parents. The seven lost landings
involved five. Relative to the unconditional clock, live recovered five
landings across four parents and lost four across four parents.
Frozen-to-live landing counts were 78 to 79 for seed 419, 51 to 76 for
seed 773, and 58 to 76 for seed 947, each on the same 80 parents.

| Panel | Frozen learner | Live gate | Fixed clock | Guarded clock | Stock PDG |
| --- | ---: | ---: | ---: | ---: | ---: |
| Nominal | 98/120 | 116/120 | 114/120 | 106/120 | 39/40 |
| Shifted | 89/120 | 115/120 | 116/120 | 105/120 | 39/40 |

The guarded clock found an eligible state in 156 of 240 trials. In the
80 trials where live found a switch and the guarded clock kept the learner,
live switched after the scheduled look in 75 trials and before it in five.
All 19 gains and one loss in this group came from the later switches.
Where both switched at different
eligible times, live switched earlier and gained three landings and lost one
across 96 trials. The other 64 trials used the same switch or kept the learner
in both comparisons.

### Fuel, time and touchdown placement

Each delta is live minus the named comparison on paired verified landings.
The stock result for a parent is reused for each seed only for pairwise
comparison.

| Comparator | Shared landings | Mean fuel | Mean time | Mean absolute center error |
| --- | ---: | ---: | ---: | ---: |
| Frozen learner | 180 | −444.6 kg (−33.71%) | −17.17 s | −1.25 m |
| Fixed clock | 226 | −1.2 kg (−0.14%) | −0.03 s | +0.18 m |
| Guarded clock | 209 | −95.8 kg (−10.13%) | −3.65 s | −0.61 m |
| Stock PDG | 225 | +57.6 kg (+7.06%) | +2.24 s | +2.36 m |

Five of 30 family, shift and seed cells matched or exceeded the stock
landing count and stayed inside all three cost bands. Those were the three
nominal descending cells and nominal contact at seeds 419 and 773. The
paired costs describe the shared successful flights.

- On `handoff-contact-nominal-006`, stock and all three frozen learners
  landed. A takeover at 0.5 s crashed in every seed with both live and fixed
  clock. In seed 419 the learner interval changed the lateral offset from
  15.48 to 16.88 m and the downward speed from 3.82 to 4.52 m/s.
- On `handoff-apex-shifted-004` in seed 773, both branch states passed the
  gate. Native takeover at 26.5 s crashed. Takeover at 27.5 s landed, after
  horizontal offset fell from 41.27 to 36.73 m and foot clearance fell from
  58.57 to 48.61 m.
- Live landed all three seeds on `handoff-descending-shifted-005` and
  `handoff-contact-nominal-005`, the two stock misses. On descending shifted
  005 in seed 419, the 7.0 s clock switched at 87.02 m of foot clearance and
  crashed. The gate switched at 9.5 s with 59.23 m of clearance and landed.

## Flight contract

The learned pilot requests coast or an absolute world-velocity target every
0.5 s. Its deterministic tracker commands the simulated ship at 60 Hz. Starting
at 0.5 s, the live gate inspects the pre-command observation at each request
boundary. It switches on the first descending observation with 12–60 m of foot
clearance, at most 60 m of horizontal target offset, and body altitude above
target greater than 8 m. A freshly reset Terminal PDG issues the command at
that tick and owns every subsequent command. The frozen learner continues
for the full flight when the window is never reached.

The comparison flew 80 fresh independent mission parents. Each of pad, rising,
apex, descending, and contact has eight nominal and eight shifted parents.
Shifted starts place the ship at 105–115% of the historical maximum absolute
horizontal displacement for its family while preserving that family's other
initial-state ranges. Three frozen imitation seeds (419, 773, 947) flew the learned, live,
and fixed-clock arms on every parent. Stock PDG flew each parent once. On
grounded starts it uses the same physical mission with a native transfer-route
declaration. Airborne starts use standalone Terminal PDG.

| Start family | Fixed clock | Physics step |
| --- | ---: | ---: |
| Pad | 24.5 s | 2940 |
| Rising | 25.5 s | 3060 |
| Apex | 27.5 s | 3300 |
| Descending | 7.0 s | 840 |
| Contact | 0.5 s | 60 |

The derived guarded clock uses the fixed-clock outcome when the learned
observation at that step passes the gate. Otherwise it uses the unchanged
learner outcome. It isolates the effect of checking again later from the
effect of a one-time state veto. The derivation uses matched prefixes on the
executed arms. The clock was chosen on development flights and passed the
gate at its scheduled observation in 53 of those 60 flights.

Landing requires a target touchdown, mission success, integrity, and complete
replay. Compare costs on verified landings shared by the paired arms. The
reference for competence against stock is +5% mean fuel, +1 s mean flight
time, and +0.25 m mean absolute pad-center error within each start-family,
shift, and seed cell. The three seeds reuse the same parent, so comparisons
report the number of distinct parents behind repeated outcomes.

## Qualification

The research host reproduced all 59 prior switch ticks and the single
no-switch flight. Each switched run reproduced the matched Terminal PDG
continuation, including the complete action log, trace, and pre-command
state. The original tracker invocation reproduced its retained episode and
trace. Five tick-zero native checks matched stock CLI commands, controller
frames, and mission outcomes across all five families, excluding wall-clock
controller timing from frame equality.

The definitive panel contains 800 complete captures with integrity,
reconstruction, complete command replay and three neutral replays apiece.
The [whole-motion example](../examples/coast-ignite-policy/examples/whole_motion.rs)
hosts the opt-in handoff. The
[roster generator](../experiments/course-planner/live_handoff_roster.py)
inventoried 500 unique prior scenarios and excluded direct and reflected
origin twins. The
[study runner](../experiments/course-planner/live_handoff_study.py) seals the
scenario hashes, native source identities, actor checkpoints, clock schedule
and scoring. The
[results audit](../experiments/course-planner/live_handoff_results.py) reads
back the complete roster, raw captures and command tapes.

The create-only evidence lives in
`outputs/course-planner/live-terminal-handoff.qFhoIkRj/` in the main
checkout. Use `qualification-sealed/qualification.json`,
`fresh-final/input-seal.json`, `fresh-final/flight-complete.json` and
`audit-final.json` for the definitive results. The first fresh launch
stopped on a pad-route path conversion. The completed panel used the same
sealed roster after the harness correction and requalification.

## Decision

Retain live handoff as an experimental arm and stock PDG as the competence
reference. The main benefit of live over guarded clock was finding a switch
the one-look guard missed. The unconditional clock and live had similar
aggregate outcomes and traded individual successes. This panel shows useful
state feedback and a remaining approach and terminal-entry problem.

Use the retained contact and shifted-apex failures for a bounded matched
diagnostic. Compare native ownership at the start, the current gate, a later
eligible state and continued tracker control where each fits the flight.
Inspect lateral braking, vertical speed and attitude at the boundary and
through flare. A learned timing correction would need a repeatable
observable choice across distinct parents and costs within the stock reference
bands. The panel varies horizontal displacement on flat ground, with the
existing vehicle geometry and thrust model and all three checkpoints frozen.
