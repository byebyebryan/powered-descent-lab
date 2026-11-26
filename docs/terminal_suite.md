# Terminal Suite Design

[Documentation home](README.md) · [Evaluation workflow](evaluation.md#batch-eval) · [Transfer suite](transfer_suite.md)

This document is the maintained design reference for the terminal-guidance
evaluation suite.

It is intentionally not an implementation checklist. The point is to keep the
suite model, coverage philosophy, and selector structure explicit as the lab
evolves, because scenario and eval design directly shape controller
development.

## Purpose

The terminal suite is the main controller workbench in `pd-lab`.

It should answer:

- can a controller land reliably across the intended terminal arrival space?
- where inside that space does it become fragile?
- how much spread exists between seeds within the same physical case?
- how does the latest current result pack compare against the chosen historical
  result pack on the exact same resolved runs?

This is why suite design is a first-class artifact, not just a byproduct of
implementation.

## Design Principles

### Physical case first, controller lane separate

The physical test case and the controller under test should not be the same
selector axis.

The suite should separate:

- physical-case selector
- controller lane

That way the same resolved case can be run through:

- `baseline`
- `current`
- future controller lanes

without inventing different scenario identities for each controller.

The maintained clean and trajectory-error packs currently execute only
`current`. Multiple execution lanes remain useful for explicit controller
comparison fixtures, but normal progress comparison reuses cached result packs.

The compare target shown in reports is separate again:

- a report may compare the latest `current` lane against a cached prior
  `current` baseline
- or against the internal heuristic `baseline` lane

but that compare basis is report provenance, not part of the physical-case
selector model.

### Matrix for arrival space, hierarchy for scenario class

Terminal guidance is not a pure tree and not a pure flat list.

Use hierarchy for the class of case:

- `mission`
- `arrival_family`
- `condition_set`
- `vehicle_variant`

Use a dense matrix for the arrival space inside that class:

- `arc_point`
- `velocity_band`

Use `seed` only for small local variation inside a matrix cell.

### Seed variation must stay small

Inter-seed variation is itself a core metric.

That means seed jitter should be strong enough to perturb the control sequence,
but weak enough that the controller is still solving the same physical case.

If a perturbation changes the qualitative reaction too much, it does not belong
in the seed policy. It belongs in:

- a different `condition_set`
- a different `vehicle_variant`
- or a different arrival matrix cell

## Selector Model

The intended resolved selector shape is:

- `mission=terminal_guidance`
- `arrival_family=half_arc_terminal_v1`
- `condition_set=clean`
- `vehicle_variant=half`
- `arc_point=a30`
- `velocity_band=mid`
- `seed=0006`
- `controller=terminal_pdg_v1`

Interpretation:

- hierarchy axes tell you what class of terminal case this is
- matrix axes tell you where inside the arrival space the case sits
- seed tells you which small local variation was applied
- controller tells you which lane ran that case

## Arrival Family

The maintained arrival family is:

- `half_arc_terminal_v1`

It replaced the provisional seeded perturbation families.

Reference geometry preview:

![Half Arc Terminal V1](assets/terminal_suite/half_arc_terminal_v1.svg)

Regenerate with:

```bash
rtk proxy uv run scripts/render_terminal_suite.py
```

### Arc points

For symmetric clean terminal cases, top-level matrix cells should not duplicate
both left and right sides.

Instead:

- define one-sided unsigned arc magnitudes
- resolve side deterministically from the seed
- record the resolved side in per-run parameters

Maintained arc-point set:

- `a00`
- `a15`
- `a30`
- `a45`
- `a60`
- `a70`
- `a80`

This intentionally reduces the clean half-arc suite to seven one-sided points.
That is dense enough to expose controller shape without turning the first matrix
into a needlessly fine grid.

These represent angle-from-vertical magnitudes, not full signed left/right
positions.

Exact `90°` is omitted because it behaves more like a pathological edge than a
useful core coverage point. The maintained set stops at `a80` rather than
`a84`, which keeps the shallow end in a more practical range while still
covering very flat arrivals.

`a00` is a deliberate vertical reference case. It should remain in the first
suite, but it is the one cell where side resolution is ignored because left and
right are not physically distinct there.

### Radial distance

The half-arc terminal suite uses one family-level nominal radius, not radius as
another top-level matrix axis.

Maintained policy:

- `radius_nominal = 800m`
- `gravity_mps2 = 9.81`

Rationale:

- old `pylander` terminal scenarios typically started fairly far out:
  - `700..900m` radius
  - about `10..12s` time-to-go
- that gave the controller enough room to react, which is still the right
  design lesson
- but carrying radius as another primary matrix axis in `pd-lab` would make the
  first terminal matrix noisier and harder to interpret

The maintained `half_arc_terminal_v1` family:

- keep radius fixed at the family level
- define velocity bands around that nominal radius
- reserve radius variation for small seed-level radial jitter in the clean case

That keeps `arc_point x velocity_band` readable while still leaving enough
reaction room for the controller.

### Gravity families

For comparison, it is useful to think about terminal guidance in three gravity
families:

- `earth`
  - `gravity_mps2 = 9.81`
  - used for the maintained family
  - more interesting and decision-dense as the default terminal workbench
  - aligns better with prior `pylander` intuition once practical flight-time
    tuning is restored
- `mars`
  - `gravity_mps2 = 3.71`
  - useful as a softer comparison against the Earth baseline
  - should reuse the same selector model but with its own tuned
    `nominal_ttg_by_arc_point` table
- `lunar`
  - `gravity_mps2 = 1.62`
  - useful as a wide-margin low-gravity reference
  - should remain available for comparison, not as the maintained default

The maintained family remains:

- `half_arc_terminal_v1`
  - earth gravity baseline

Later comparison families can include:

- `half_arc_terminal_mars_v1`
- `half_arc_terminal_lunar_v1`

but each should be tuned as its own family rather than inheriting the Earth
`ttg` table unchanged.

Reference comparison charts:

Earth baseline:

![Half Arc Terminal V1 Earth](assets/terminal_suite/half_arc_terminal_v1.svg)

Mars comparison reference:

![Half Arc Terminal Mars Reference](assets/terminal_suite/half_arc_terminal_mars_reference.svg)

Lunar comparison reference:

![Half Arc Terminal Lunar Reference](assets/terminal_suite/half_arc_terminal_lunar_reference.svg)

The Mars and Lunar charts are comparison references only. They are useful for
visualizing how the same broad half-arc geometry changes across gravity
families, but they should not yet be treated as locked maintained family specs.

The maintained Earth baseline intentionally leans more toward the older
`pylander` philosophy of practical/stable flight time, especially at the
shallow end, instead of forcing every shallow entry back into a descending-only
shape.

### Velocity bands

The maintained suite uses three velocity bands:

- `low`
- `mid`
- `high`

These should be defined relative to a nominal feasible arrival for the chosen
arc point, not as arbitrary independent `vx`/`vy` bins or simple raw speed
multipliers.

The preferred definition is:

1. choose the start point from `arc_point` at the family nominal radius
2. choose a target time-to-go band for that point
3. solve the initial velocity that reaches the target under gravity in that
   time

So the bands are really arrival-style bands, not just scalar speed buckets.

Recommended interpretation:

- `low`: longer time-to-go, lower-energy arrival
- `mid`: nominal time-to-go
- `high`: shorter time-to-go, more aggressive arrival

Maintained policy:

- `mid`: the exact nominal time-to-go from the family table for that arc point
- `low`: `+25%` time-to-go from nominal
- `high`: `-25%` time-to-go from nominal

To keep the family implementation unambiguous, `half_arc_terminal_v1` carries
an explicit `nominal_ttg_by_arc_point` table. `mid` means that exact table entry,
not an implementation-specific heuristic.

Maintained `nominal_ttg_by_arc_point` table:

- `a00 = 9.00s`
- `a15 = 9.00s`
- `a30 = 8.75s`
- `a45 = 8.50s`
- `a60 = 8.25s`
- `a70 = 8.00s`
- `a80 = 8.00s`

These values are deliberately tuned for a more practical and stable flight
shape, especially at the shallow end, so the baseline family keeps a steadier
and more readable terminal arc instead of collapsing into a flat dash.

Band derivation rule:

- compute the cell start point from:
  - `x = radius_nominal * sin(angle_from_vertical)`
  - `y = radius_nominal * cos(angle_from_vertical)`
- let `t_flat = sqrt(2 * y / g)` be the zero-initial-vertical-speed flight time
  to the target height under gravity
- derive:
  - `mid = nominal_ttg_by_arc_point[arc_point]`
  - `low = mid * 1.25`
  - `high = mid * 0.75`

The key is that the band should preserve the same arrival geometry while
changing the margin.

## Side Handling

For `clean` and other symmetric early conditions:

- side should not be a top-level matrix axis
- side should be resolved deterministically from the seed
- both controller lanes must see the same resolved side for the same seed

The one exception is `a00`, where side resolution should be ignored because the
case is vertically centered.

This keeps the matrix dense without wasting half the cells on mirrored cases.

For later asymmetric conditions, such as terrain or obstacle cases:

- side may need to become explicit
- or the condition itself may encode a directional asymmetry

## Seed Policy

Seed is for small local variation within a cell, not for defining the cell.

### Clean-case seed policy

For the maintained `clean` terminal suite:

- always resolve `side_sign` from seed
- then apply exactly one of:
  - `radial_jitter`
  - `speed_jitter`
- never apply both in the same clean seed
- do not add:
  - heading jitter
  - fuel jitter
  - mass jitter

This keeps inter-seed standard deviation meaningful instead of inflating it with
stacked disturbances.

### Clean seed schedule

The full tier does not repeat a five-state cycle. It uses a
canonical twelve-seed schedule so the spread metric is based on a balanced set
of small but distinct nuisance variations.

For non-vertical cells, the canonical side rule should be:

- even seed index: `left`
- odd seed index: `right`

That makes side resolution deterministic and portable across implementations
without introducing a separate randomization policy. For `a00`, the resolved
side should be ignored.

Maintained deterministic full schedule:

- `seed 0`: left, radial `r1` positive
- `seed 1`: right, radial `r1` negative
- `seed 2`: left, radial `r2` positive
- `seed 3`: right, radial `r2` negative
- `seed 4`: left, radial `r3` positive
- `seed 5`: right, radial `r3` negative
- `seed 6`: left, speed `s1` positive
- `seed 7`: right, speed `s1` negative
- `seed 8`: left, speed `s2` positive
- `seed 9`: right, speed `s2` negative
- `seed 10`: left, speed `s3` positive
- `seed 11`: right, speed `s3` negative

Smoke uses a small representative subset of that canonical schedule. It is
intentionally a fast sanity tier, not a symmetry-complete spread probe.

Maintained smoke subset:

- `seed 0`
- `seed 1`
- `seed 6`

### Magnitude guidance

Keep clean-case magnitudes intentionally weak:

- radial amplitude levels:
  - `r1 = 1.5%`
  - `r2 = 3.0%`
  - `r3 = 4.5%`
  - with a hard cap of about `30m`
- speed amplitude levels:
  - `s1 = 1.0%`
  - `s2 = 2.0%`
  - `s3 = 3.0%`
  - of nominal speed for that band

These implemented values preserve the intended narrow-variation philosophy.

## Coverage Tiers

The terminal suite supports two practical seed tiers:

- `smoke`
  - small seed count for quick controller iteration
  - count: `3`
- `full`
  - broader seed count for meaningful spread measurement
  - count: `12`

The same physical matrix should support both.

For the clean matrix, that gives:

- `7 arc_points`
- `3 velocity_bands`
- `3 seeds` for smoke
- `12 seeds` for full

## Condition Sets

The maintained condition sets are:

- `clean`
- `traj_undershoot_small`
- `traj_undershoot_large`
- `traj_overshoot_small`
- `traj_overshoot_large`

These belong above seed in the hierarchy because they intentionally change the
kind of problem being solved.

Undershoot and overshoot should stay split at the condition-set level instead
of being aggregated under a shared `traj_error` bucket. They tend to fail for
different reasons and are hard to interpret as one aggregate.

The maintained trajectory-error policy is projected miss distance:

- solve the clean ballistic initial velocity for the cell
- replace only the lateral velocity so the engine-off impact point would miss
  the target by the configured projected amount
- keep vertical velocity on the clean ballistic solution
- do not apply clean-case speed jitter afterward, so the projected miss remains
  exact

The maintained magnitudes are:

- `small`: `30m`, `45m`, `60m`
- `large`: `75m`, `90m`, `105m`

For non-vertical cells:

- `undershoot` means the engine-off impact remains short on the approach side
- `overshoot` means the engine-off impact crosses past the target to the far
  side

For `a00`, approach side is only a deterministic seed-derived pseudo-side so
the condition can still exercise lateral correction without introducing a new
axis.

The review tree therefore keeps the same depth but orders the dense arrival
cell before payload:

- `condition_set -> arc_point -> velocity_band -> vehicle_variant -> lane -> seed`

That keeps `empty / half / full` comparisons local to the exact same arrival
cell, which is easier to scan once multiple trajectory-error conditions are in
the same report.

### Terrain Diagnostics

Terrain is no longer a maintained terminal guidance objective. The controller's
core contract is: given a reachable, terrain-valid approach corridor or target,
land safely. General terrain navigation belongs above terminal guidance as
target selection, approach-corridor validation, waypoint planning, or
collision-course warning.

The parked diagnostic condition sets are:

- `terrain_backstop_wall`
- `terrain_backstop_slanted`

These names are intentionally behavior-specific instead of generic
`terrain_obstacle_*` labels:

- `terrain_backstop_wall` places a `400m` steep target-side face beyond the pad.
  The same landing target remains valid; the useful failure mode is overshoot or
  lateral containment into terrain.
- `terrain_backstop_slanted` keeps the same `400m` rise, but presents it as a
  longer sloped face instead of a wall.

`terrain_clip` is parked for redesign. The latest version could make a
terrain-blind controller fail, but it did so by blocking enough of the path to
force route-level trajectory changes. Experimental terrain diagnostics should
only restore clip once it exercises localized clearance without changing the
primary landing route.

The terrain diagnostic contract is still generalized:

- full immutable terrain is setup-time run context
- per-tick observations stay compact
- any future terrain response should reason about terrain clearance constraints,
  not branch on `backstop` metadata
- fixture metadata such as `hazard_driver=containment_backstop` is for reports
  and review, not controller behavior

The retained terrain packs are experimental and non-blocking:

- `experimental_terrain_backstop_suite`
- `experimental_terrain_backstop_full`

They keep terrain cases current-lane-only and limited to `empty` and `half`
payload tiers. Entries use the `diagnostic` expectation tier and
`terrain_diagnostic` tag so they do not look like core bot-lab scorecard rows.

They also restrict the terminal arc cells to terrain-relevant shallow cases:

- backstop: `a70/a80`

Full payload stays out of the experimental terrain corpus because it would mix
terrain response with the existing low-thrust/high-energy authority frontier.

## Vehicle Variants

The maintained Earth baseline uses the same core vehicle and nominal
engine envelope as `pylander`'s `SimpleLander`:

- geometry:
  - width `8.0m`
  - height `10.0m`
- dry mass:
  - `7200kg`
- max fuel:
  - `6300kg`
- nominal max thrust:
  - `240000N`
- ignited minimum throttle:
  - `25%`
- max rotation rate:
  - `90 deg/s`

One intentional simplification for `pd-lab` right now:

- do not model `pylander` overdrive or the nonlinear burn curve above nominal
  thrust
- instead, use a single max thrust and scale fuel burn linearly between:
  - engine off
  - ignited minimum throttle
  - full thrust

That keeps the suite easier to reason about while still matching the basic
mass, thrust, and control-authority picture from `pylander`.

The maintained vehicle variants are:

- `empty`
- `half`
- `full`

These are modeled as fixed payload-style dry-mass additions, not as fuel cuts.
The maintained payload tiers follow the useful `pylander` `plunge` precedent:

- `empty`
  - no payload dry-mass adjustment
- `half`
  - `vehicle.dry_mass_kg += 2250`
- `full`
  - `vehicle.dry_mass_kg += 4500`

Rationale:

- it directly reduces thrust-to-weight and control authority
- it maps more cleanly to the older `pylander` terminal/plunge weight-tier
  intuition than `low_margin`
- it keeps the mission energy budget the same, so the suite is testing
  authority margin rather than just shortened burn duration

Later variants can include:

- `low_fuel`

Again, these are distinct case classes, not seed jitter.

## Expectation Tiers

Each suite bucket should carry an explicit expectation tier:

- `core`
  - should normally succeed
- `stress`
  - hard but intended to be informative
- `frontier`
  - may be infeasible; crash avoidance matters more than 100% success
- `reference`
  - not part of the main landing lane comparison

This keeps the suite honest about what counts as regression versus difficult but
expected variation.

## Reporting Expectations

The batch report presents the terminal suite as:

- scenario class:
  - `mission`
  - `arrival_family`
  - `condition_set`
- then matrix structure:
  - `arc_point`
  - `velocity_band`
- then payload / vehicle:
  - `vehicle_variant`
- then report lane:
  - `current`
  - `baseline` only when a comparison result pack is rendered
- then seed detail

The current selector-aware review tree is the maintained matrix UI. A separate
matrix-specific frontend is unnecessary unless a future corpus creates concrete
inspection pressure.

## Current Status

The terminal suite is now real in the evaluator, reports, and cache workflow.

Current implementation:

- `pd-eval` expands a first-class terminal matrix entry type
- `half_arc_terminal_v1` is implemented as the maintained Earth baseline family
- `terminal_bot_lab_suite` is the smoke-tier matrix pack
- `terminal_bot_lab_full` is the full-tier matrix pack
- both clean packs contain only the current controller lane; historical lanes
  are supplied by cached result-pack comparison rather than by running a
  separate baseline controller
- `terminal_traj_err_suite` is the smoke-tier projected trajectory-error pack
- `terminal_traj_err_full` is the full-tier projected trajectory-error pack
- the maintained clean payload tiers are:
  - `empty`
  - `half`
  - `full`
- `pd-eval` now supports:
  - cache reuse and promotion
  - default current-lane history compare against cached clean checkpoints
  - analytic impossible-run classification for clearly unrecoverable terminal
    cells
  - scored authority-frontier annotations for low-thrust/high-energy cells
  - low-altitude dwell and low-altitude unsafe-recovery review metrics for
    landing-time tuning analysis
  - default thresholded regression policy over compare runs, scoped to the
    preferred current controller lane when both reports contain one
- the batch report tree surfaces:
  - `mission`
  - `arrival_family`
  - `condition_set`
  - `arc_point`
  - `velocity_band`
  - `vehicle_variant`
  - `lane`
  - `seed`

This means the suite is no longer a provisional seeded approximation of the
intended selector model. The selector model is now the execution model.

## Standalone Terminal PDG throttle correction

Terminal PDG converts the allocator’s applied-thrust request to the engine’s
minimum-to-full command scale. During an airborne approach, it keeps lateral
guidance active above the low-altitude guard while the ship is outside the
pad’s central window and still moving sideways. It reuses coordinated braking
when tilted thrust cannot slow an unsafe descent.

On the matched mixed-start development panel, the corrected controller landed
20/20 ordinary starts and their 20 reflections. All eight grounded transfers
matched the prior commands, states, and phase timing exactly. The standalone
airborne fix removed the 17.7 m climb on descending-000 and recovered the prior
near-contact timeout. Each corrected flight matched an exact repeat and three
command replays.

Across all 756 resolved inputs from `terminal_bot_lab_full`, the correction
preserved 686 verified landings and added 22. This count includes every resolved
input and uses the physical outcome, mission result, and exact command replay
from each run. The historical scorecard below uses its original classified
denominator.

The standard browser view uses the recorded paths and destination pad to frame
the thumbnails and trajectory details. Flights from the same start share
bounds. The **Full terrain** control shows the entire terrain extent in the
detail chart. The report was rendered from the saved captures. [Matched flight
browser](http://starship:8787/reports/40a5ea964f9889bfaaa495de3bfd1a2f036e94f2c928ffd35cd009051fb47988/report.html).

## Historical matrix checkpoint

The current controller behavior includes lateral-cushion preservation when
projected touchdown is outside the safe touchdown-footprint center. The report
metrics below use the authority-frontier annotation classification:
analytically impossible cells are non-scored warnings, while
low-thrust/high-energy frontier cells stay scored and carry a separate
annotation.

Clean matrix report entrypoints:

- `outputs/eval/terminal_bot_lab_suite/summary.json`
- `outputs/eval/terminal_bot_lab_full/summary.json`

Current report-artifact wall-clock signal with `8` workers:

- `terminal_bot_lab_suite`: `6.80s`
- `terminal_bot_lab_full`: `28.28s`

Wall-clock values are local efficiency signals, not deterministic acceptance
thresholds.

Current-lane clean results:

- smoke tier:
  - `171 / 180` scored successes
  - `9` scored failures
  - `9` impossible warnings
  - `12` frontier annotations
- full pack:
  - `686 / 720` scored successes
  - `34` scored failures
  - `36` impossible warnings
  - `48` frontier annotations

`terminal_bot_lab_full` current-lane clean split:

- `empty`: `252 / 252`
- `half`: `252 / 252`
- `full`: `182 / 216` scored, `34` scored failures,
  `36` impossible warnings, `48` frontier annotations

Trajectory-error report entrypoints:

- `outputs/eval/terminal_traj_err_suite/summary.json`
- `outputs/eval/terminal_traj_err_full/summary.json`

The checkpoints below are from fresh schema-34 local captures. Regenerate
ignored `outputs/eval` entrypoints after schema/report changes before treating
the files in this checkout as authoritative.

Current schema-34 report-artifact wall-clock signal:

- `terminal_traj_err_suite`: `28.34s` with `8` workers
- `terminal_traj_err_full`: `114.17s` with `8` workers

Current-lane trajectory-error results:

- smoke tier:
  - `694 / 720` scored successes
  - `26` frontier failures and `0` core failures
  - `36` impossible warnings
  - `48` frontier annotations
- full pack:
  - `2772 / 2880` scored successes
  - `107` frontier failures and `1` core failure
  - `144` impossible warnings
  - `192` frontier annotations

`terminal_traj_err_full` current-lane trajectory-error split:

- by payload:
  - `empty`: `1008 / 1008`
  - `half`: `1007 / 1008`, `1` core failure
  - `full`: `757 / 864` scored, `107` frontier failures,
    `144` impossible warnings, `192` frontier annotations
- by condition:
  - `traj_undershoot_small`: `698 / 720` scored, `22` frontier failures,
    `36` impossible warnings, `48` frontier annotations
  - `traj_undershoot_large`: `708 / 720` scored, `12` frontier failures,
    `36` impossible warnings, `48` frontier annotations
  - `traj_overshoot_small`: `684 / 720` scored, `36` frontier failures,
    `36` impossible warnings, `48` frontier annotations
  - `traj_overshoot_large`: `682 / 720` scored, `37` frontier failures and
    `1` core failure,
    `36` impossible warnings, `48` frontier annotations

The current interpretation is:

- clean `empty` and `half` are solved on the maintained Earth corpus
- clean `full` is the low-thrust/high-energy frontier tier; failed frontier
  cells remain scored failures
- trajectory-error `empty` is solved
- trajectory-error `half` has one high-energy overshoot-large core outlier
- trajectory-error `full` is the main scored low-thrust/high-energy frontier
  stress tier

Parked terrain diagnostic snapshot:

- `experimental_terrain_backstop_suite`
  - current lane only
  - `57 / 72` scored successes
  - `15` scored crashes
  - `0` invalidations
  - `3.24s` wall clock with `8` workers
- `experimental_terrain_backstop_full`
  - current lane only
  - `228 / 288` scored successes
  - `60` scored crashes
  - `0` invalidations
  - `12.73s` wall clock with `8` workers
- terrain-blind high-arc cells are pruned from this pack:
  - backstop keeps `a70/a80`
- backstop cases expose the first useful terrain-clearance gap:
  - smoke `terrain_backstop_wall`: `28 / 36`
  - smoke `terrain_backstop_slanted`: `29 / 36`
  - full `terrain_backstop_wall`: `113 / 144`
  - full `terrain_backstop_slanted`: `115 / 144`
- the first generic terrain-clearance candidate constraint is now in place:
  it samples planned hull clearance against elevated terrain geometry and
  keeps low-relief target-surface contact out of the obstacle constraint
- the pack remains available for diagnostics, but it is no longer part of the
  maintained terminal guidance scorecard

The standing sparse trajectory-error core outlier is:

- `traj_overshoot_large / half / a60 / high / seed 2`

This should be treated as a controller robustness probe, not as evidence that
the selector model or report hierarchy needs another structural change.

The latest landing-time pass also suggests the current controller is near the
practical tuning plateau for this corpus. Broad final-touchdown and
settled-descent shortcuts either did not move outcomes or added scored crashes.
More terminal-controller tuning should be hypothesis-driven and gated by the
smoke suite; it should no longer block the next corpus or evaluation-policy
slice.

## Next Expansion Targets

Now that the core matrix and guidance ownership are stable, the next terminal
milestones are:

1. preserve the schema-34 smoke packs as the terminal no-regression gate while
   waypoint planning is developed above guidance
2. deepen feasibility/frontier semantics when a concrete authority-bound
   hypothesis warrants it:
   - authority-limited full-payload annotations
   - broader coupled stop bounds beyond the current invalidation rules
3. keep the terrain boundary above terminal guidance:
   - approach-corridor validity checks
   - collision-course warnings for co-pilot use
   - waypoint/path planning for pure bots
4. keep additional controller tuning optional and narrow:
   - pinned failing runs
   - general mechanism
   - no scored smoke-suite regressions
5. keep transfer-guidance geometry in the separate
   [Transfer Suite Design](transfer_suite.md) doc:
   - transfer route angle and radius are source-to-target axes, not terminal
     arrival axes
   - transfer terrain is for containment, not terminal terrain avoidance
6. note a later terminal-arrival extension for climbing arrivals:
   - the current maintained terminal suite is effectively a one-sided
     quarter-arc after side normalization: from near-overhead to shallow
     above-target arrivals
   - a future signed terminal family should extend that quarter-arc into a
     half-arc around the target so terminal guidance also sees below-target
     climbing arrival cases
7. later terrain diagnostics only after that higher-level boundary exists

More specialized matrix-review UI should wait until the planner or a later
higher-level route layer creates real report pressure. Terminal policy and
frontier semantics are optional, evidence-driven follow-ups; the project-level
next slice is waypoint planning.
