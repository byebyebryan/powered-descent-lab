# Airborne request selection on fresh approach families

**The three frozen sequential policies each preserved all 143 direct-Poly
landings across 144 held-out starts. The declared primary missed the adaptive
value criterion.** On the 143 shared landings, sequential PPO 419 saved 18.0 kg
and 0.86 s per start against direct Poly. Always requesting the development-selected
lateral correction saved 61.2 kg and 2.70 s. The primary used less forecast
work than that fixed request. The [protocol](airborne_selection_protocol.md)
declared work a diagnostic.

## What was flown

The input-only declaration fixed four development strata, three distinct
held-out families, both exposure offsets, thresholds and the previous six PPO
weights. Each of 96 unique physical arcs had an early and late exposure.
The declaration checked the 96 original anchors against the 250 prior PPO
anchors including reflections. Every arm at one exposure used the same native
scenario, original clock, executor, repaired Poly binary and mission.
These are bounded flat, retrograde airborne results.

On development, all four immediate actions landed 48/48. Fixed lateral won the
declared ranking. The cheapest immediate action at each start would have saved
a further 57.26 kg-equivalent on average. An alternative materially beat the
fixed request on 30 starts across 21 arcs. Lateral materially beat at least one
of those alternatives on 27 starts across 20 arcs. Both patterns occurred in
all four families. They can occur at different exposures of the same arc.
There were zero immediate landing rescues. This opened the held-out comparison.

Waiting one second materially improved the best immediate course on two arcs
in the near-crossing family, below the requirement of four arcs in two
families. All five development failures occurred in delayed schedules: two
crashes and three timeouts. All 384 development flights passed integrity and
replay. A paired, observable decision about which correction to request was
available on this panel. Evidence for choosing a useful delay remained scarce.

## Confirmation

Each family below contains 24 physical arcs at two exposures. All nine arms
landed the same 48/48 high-fast overshoot starts, 48/48 slow crossings and
47/48 steep undershoots. No arm gained or lost a direct landing. On the shared
miss, `heldout-steep-undershoot-21` late, direct Poly timed out. Fixed lateral,
fixed time, sequential 419 and sequential 773 crashed. The other four policies
timed out. The early exposure of this arc landed with all arms.
The subsequent [recovery study](airborne_late_recovery.md) explains the shared
miss and records the repair on the same inputs.

Differences are per shared target landing against direct Poly. Work is the
ratio of mean charged simulation steps across all starts, including forecasts.
Applied counts are executed corrections; a rejected request is recorded separately.

| Strategy | Landings | Fuel difference (kg) | Time difference (s) | Work relative to direct | Corrections applied |
| --- | ---: | ---: | ---: | ---: | ---: |
| Direct repaired Poly | 143/144 | 0 | 0 | 1.00 | 0 |
| Historical fixed crossing-time request | 143/144 | −41.60 | −1.93 | 3.82 | 142 |
| Development-selected fixed lateral request | 143/144 | −61.21 | −2.70 | 3.90 | 143 |
| Sequential PPO 419, primary | 143/144 | −18.05 | −0.86 | 2.45 | 78 |
| Sequential PPO 773 | 143/144 | −42.40 | −1.96 | 3.69 | 133 |
| Sequential PPO 947 | 143/144 | +0.11 | +0.01 | 1.16 | 10 |
| One-decision PPO 419 | 143/144 | −47.31 | −2.07 | 4.00 | 142 |
| One-decision PPO 773 | 143/144 | −55.27 | −2.47 | 4.04 | 142 |
| One-decision PPO 947 | 143/144 | −5.57 | −0.30 | 2.01 | 65 |

The primary met the landing floor and the separate fuel, time and pad-error
margins against direct Poly in each family. The other two sequential seeds did
as well. Its mean fuel difference was −56.04 kg on high-fast overshoots,
+0.38 kg on slow crossings and +1.94 kg on steep undershoots. It never waited.
Across shared landings direct, primary and fixed lateral averaged 365.1, 346.3
and 286.0 m of pad-edge overshoot, respectively. Native touchdown error averaged
about 2 mm for each.

Against fixed lateral, the primary's mean **saving was −61.51 kg-equivalent**.
The one-sided 95% lower bound was −83.42 using the declared origin-clustered,
family-stratified resampling. The required mean saving was at least +5 with a
positive lower bound. The physical comparability and sequential seed-consistency
criteria passed. Adaptive value on held-out starts failed. Ninety-six physical
arcs across both stages and three seeds per planning mode constrain broader
claims. The 5,040 neutral replay passes measure reproducibility.

## Follow-up

A post-hoc diagnostic applied frozen primary 419 to the saved first observations
of the development starts. It requested lateral on 28 and direct on 20.
Comparing the matching immediate fixed program with the cheapest immediate
program found a material gap on 31/48 starts, spanning 21/24 arcs. The cheaper
request varied across starts. This comparison uses a fixed handoff after the
chosen request and cannot reconstruct subsequent sequential choices. The
diagnostic used neither additional flights nor optimizer updates.

Close this airborne allocation. Use repaired Poly as a baseline for the
[flat transfer study](airborne_and_transfer_research.md#following-experiment-flat-pad-to-pad-transfer).
If request learning is reopened, investigate which information in the first
observation predicts the cost of choosing lateral, time, combined or direct.
The exposed families from this pass are regression cases for a future refit.
The pad-transfer hypothesis can proceed independently.

## Evidence

On Starship, the create-only study directory under the main checkout is
`outputs/course-planner/airborne-selection-20261122T035943Z/`.
`protocol.json` has SHA-256
`cf91609f9a4955b3f147c53455f7c2a7bb2e67aaa79e88979fb12be7b51e7a3e`.
It binds the native binary, original frozen weights, scenario template, Python
study sources and declarations. The run used the source snapshot inside that
directory. The development-result hash is also bound into held-out captures.

- `development-result.json` and `heldout-result.json` contain the release and
  acceptance decisions, group metrics and audit counts. Their outcome tables
  retain actions, complete outcomes and archive references. `closeout.json`
  binds both results. All 384 development and 1,296 held-out archives passed
  native integrity, reconstruction and three neutral replays apiece.
- `verification/` holds the subsequent archive and per-arm provenance checks.
  Its checker identifies the stage manifest, request or policy seed, frozen
  weights, native command tape, physical result and mission result.
- `development-first-choice/` holds the supplementary observation-only diagnostic,
  script and input hashes. Its results played no part in releasing the panel.
