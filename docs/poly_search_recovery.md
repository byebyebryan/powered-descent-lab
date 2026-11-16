# Poly search recovery — November 16

[Direction-paired baseline](braking_direction_fix.md) ·
[Controller interface](poly_landing_controller_plan.md)

## Failure and scope

The corrected 48-execution baseline has 32 target landings and 16 no-plan
failures. A rejection belongs to a reference in the finite timing bank; it is
not proof that the mission is impossible. The bank's longest burn is 36 seconds.
Its quadratic horizontal acceleration and affine vertical acceleration also
restrict the paths that can be represented. Some longer, thrust-admissible
references contact the ground before their scheduled endpoint; others miss
touchdown because native rotation cannot track the requested direction.

This fix adds an explicit experimental recovery mode. It does not change the
accepted planner, existing selectors, old captures or the closed RL decision
study. The work is deterministic controller/search development, with zero RL
updates. The retained 24 conditions and their mirrors are exposed regressions,
not fresh statistical qualification.

## Execution contract

`ArrivalLandingController::use_recovery_timing()` and Python
`timing_selection="extended_grid_with_recovery_v2"` select the new mode.

1. Execute the existing complete 132-pair search, preserving order, fuel ranking
   and tie breaking. If it finds a landing, use that exact flight.
2. Otherwise try an explicit fallback: vertical shape `none, 0.5, 1, 2, 4 m/s²`,
   preparation coasts `0.5, 0.75, 1, 1.25, 1.5, 2, 3 s`, then integer burn
   durations `6..89 s`, in that order. Omit candidates that exceed the original
   deadline plus the existing four-tick allowance.
3. Keep full paired thrust/fuel admission. For recovery candidates, require
   sufficient coast time to reach their initial requested attitude. Run the
   existing native prepared-coast and burn forecast, including rotation,
   gravity, fuel depletion and body contact.
4. Accept the first predicted stable target touchdown. Execute the same coast,
   shape, duration and finite burn against the retained live episode. A resource
   limit closes execution with an error; it never returns a partial optimum.

Recovery is first feasible within this bank, not fuel optimal. Its longer burns
can use substantially more fuel. A surviving no-plan remains a finite-search
limitation; no clipping, guard relaxation, emergency controller or reachability
claim is introduced.

## Reference shape and compatibility

An optional quadratic term is added to vertical acceleration. Its discrete sum
and position-weighted sum are both zero, so it preserves the original touchdown
position and velocity exactly in reference arithmetic. A positive initial term
adds clearance during the burn. The horizontal reference, including zero final
horizontal acceleration, is unchanged. Native validation still decides whether
the resulting path is flyable and upright at actual contact.

`PolynomialLandingController::new_checked_shaped` has a separate backend identity.
Its accepted reference records all three additional coefficients. Existing
references omit the optional field, decode unchanged and retain their original
arithmetic and serialized shape. The maintained planner explicitly uses no
vertical shape. Historical readers are not promised support for new shaped
records.

Search feedback records whether recovery ran, the chosen shape and each recovery
candidate's family. These are search facts; the saved actual trajectory and
native physical/mission/integrity/replay tuple remain outcome evidence.

## Validation

The new pure regression independently integrates shaped acceleration and checks
both endpoint constraints, the closed-form state, clearance increase, terminal
horizontal acceleration and legacy serialization. Native tests exercise the
reported high-energy entry in both directions, exact forecast/live touchdown,
unchanged successful selection, and resource-limit closure.

`experiments/braking-goals/search_recovery.py` checks all 48 retained inputs using
a source-frozen runtime. All 32 previously successful finalized feedback records
must match exactly after removing only selector/profile names. Each previously
failed case receives a new complete capture, independent physical replay,
Summary equality and joint controller/selection reconstruction. Every new
left/right pair must have exact reflected samples and commands. Foreign source
and all earlier paired inputs/captures are hash protected.

The create-only evidence root is
`outputs/poly-search-fix/20261116T204837Z`. Its probe/regression allocation bounds the work to
100 million native/model/forecast/replay steps, 48 captures, two hours, 512 MiB
new evidence and at least 40 GiB free space. Query prototypes and harness stops
remain retained and charged; the initial prototype's 30-million-step reserve is
conservatively charged in full after its boundary-alignment stop. The completed
regression lives in the separate `validation/` child, with its own runtime and
source identity. No historical result is overwritten or republished.

## Measured result

| Retained population | Existing selector | Recovery mode |
| --- | ---: | ---: |
| Original conditions, one direction | 16/24 | 22/24 |
| Both directional executions | 32/48 | 44/48 |
| Earlier successful flights changed | — | 0/32 |

All 32 earlier successful finalized records match exactly, including command
fingerprints, fuel, timing decisions and native outcome, after removing only
selector/profile names. The 16 previously failed executions have complete new
captures: 12 verified recoveries and four retained no-plan crashes. All eight
new capture pairs have exact reflected samples and commands, with equal fuel,
timing and outcomes. Physical replay, Summary equality and joint controller/
selection reconstruction pass. Every recovery has one continuous powered burn.

| Recovered original condition, mirrored in both directions | Burn | Vertical shape | Fuel used |
| --- | ---: | ---: | ---: |
| 450 m high, 140 m/s across, −20 m/s vertical, 800 m away | 66 s | none | 1,852.88 kg |
| 450 m high, 180 m/s across, −20 m/s vertical, 800 m away | 89 s | 0.5 m/s² | 2,421.78 kg |
| 900 m high, 140 m/s across, −20 m/s vertical, 800 m away | 71 s | none | 1,969.23 kg |
| 900 m high, 140 m/s across, −50 m/s vertical, 800 m away | 57 s | none | 1,711.42 kg |
| 900 m high, 180 m/s across, −20 m/s vertical, 800 m away | 67 s | none | 1,958.20 kg |
| 900 m high, 180 m/s across, −50 m/s vertical, 800 m away | 79 s | 1 m/s² | 2,264.72 kg |

The reported old `braking-008-direct` corresponds to paired cases 016/017. They
now ignite after 0.5 seconds and land after the 89-second shaped burn. This is a
reachability witness with a substantial detour: the rightward execution passes
1,187 m beyond pad center before returning. It is not a solution to efficient
high-energy braking or overshoot avoidance.

Cases 012/013 and 020/021 remain no-plan: 450 m altitude, −50 m/s vertical,
800 m distance and horizontal speed 140 or 180 m/s. They retain their complete
unpowered crash evidence. This bank has not established how to land them or
whether those starts are physically infeasible.

The regression runs 80 native episodes with 23,332,022 forecast steps, 397,076
live physics steps and 319,440 neutral replay steps. Including retained probes,
conservatively charged prototype work and the stopped harness, total charged
work is at most 84,858,348 steps, below 100 million. The authoritative machine
records are `validation/result.json` and `validation/burn-audit.json` beneath the
evidence root. Software gates are separate from these measured-flight counters.

The next capability question is a shorter, fuel-efficient trajectory family for
these exposed entries. This recovery result does not reopen the closed RL gate,
establish a learning advantage or promote the recovery mode to any default.

The maintained developer gate passes all 19 checks, including workspace/native
tests, strict Clippy, CLI/dependency boundaries and 133 JavaScript tests. The
seven existing braking-study checks and the final documentation/whitespace
checks also pass. The optional external 44-case parity capture was not selected.
All 174 compiled source identities match the retained frozen source and the
corresponding final implementation files. Earlier evidence and foreign work
remain hash-identical.

## Updated HTML comparison

[Open the recovery comparison report](http://starship:8787/reports/36a94e7cf3031a973d0c722e5d1648ba358c3d89bc46ae99dde4e0f8a370d253/report.html).
The maintained tree shows both runs inline for all 48 directional inputs, with
96 rich detail views over 64 unique native captures. The 32 unchanged candidate
views explicitly reuse prior capture evidence after exact finalized Summary
equality; their original source identities remain visible. The overview adds
an independent-condition outcome matrix, recovery fuel/burn costs and the
reported case's actual flyback trajectory. Failed zero-burn flights are excluded
from fuel-efficiency comparisons.

This presentation reads saved data only. A bound adapter preserves the new
proof's one joint controller/selection reconstruction rather than inventing
additional passes. Packed rich HTML round-trips exactly; all 35 served files
match the 23,938,833-byte accepted export. Browser checks cover all six mission groups,
paired previews, recovered/reused rich charts, optional pair inspection and
phone-width navigation. Existing captures, earlier reports and the shared server
remain preserved. Delivery evidence and both exact renderer source epochs live
under `outputs/poly-recovery-report/20261116T212349Z`.
