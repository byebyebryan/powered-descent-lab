# Arrival planning study

The [plan](../../docs/arrival_planning_plan.md) and
[execution record](../../docs/arrival_planning_execution.md) own the October 27
allocation. This is a zero-learning comparison above a frozen native controller;
it does not promote defaults or launch work on import.

Use the pinned coast-ignite Python environment and an explicitly selected frozen
`pd_coast_native` library. Add its directory, this directory and the existing
`experiments/airborne-arrival` helpers to `PYTHONPATH`. Source-copy execution sets
`PD_ARRIVAL_REPO` to the original repository for retained input discovery.

`prepare.py pilot|comparison|broad NEW_INPUT_DIRECTORY` prepares the fixed roster.
Broader preparation performs and charges bounded native goal construction;
failed construction stays in the 108-choice inventory without replacement.
`study.py ALLOCATION.json` validates all source/input hashes and writes a new
phase directory. Every scheduled execution retains its Summary and declared
complete capture, including physical failures. The append-only event ledger
charges native/model/forecast, construction, reconstruction and neutral replay.
Time/work/artifact faults retain their receipts and stop the phase.

`audit.py ROOT NEW_RECEIPT.json` independently checks saved hashes, schedules,
arrival predicates, exact retained prefixes, native evidence and accounting
without running physics. `analyze.py ROOT NEW_ANALYSIS.json` separates local
execution, downstream landing and opportunity over the best fixed choice.
Known witness feasibility is local and does not imply controller or landing
success. Native construction cost is planner work, not free policy inference.

`test_study.py` covers failure fuel credit, constant-choice headroom, missing
construction denominators, physical-state recipes and complete proof of a failed
native landing. Those software checks are separate from campaign allocations.
Report publication, source freezes and phase releases are explicit operations;
none of these tools changes report-server lifecycle or deletes retained evidence.

`render.py ROOT NEW_REPORT` uses a separately built current presentation library,
the established study/tree/rich templates and an isolated presentation environment.
It requires the passed evidence audit, binds all source captures and checks that
native outcomes survive while an unfulfilled arrival has no fuel comparison.
The renderer executes zero native transitions. Captured zero compute fields are
explicitly described as uninstrumented rather than measured zero cost.

`delivery.py prepare ROOT REPORT NEW_PACKED NEW_EXPORT VENDOR` reuses the lossless
report packer and portable export helper. It supplements them with checked
analysis/stop records and the standalone capability SVG. `delivery.py publish
ROOT EXPORT` explicitly publishes bounded immutable bundles through the already
running shared service, checking its recorded process identity. These operations
do not reopen flights or restart the offline raw-capture archive service.

`refine` overlays the source-bound main view while verifying all rich artifacts
are byte-identical. `patch-sparse` binds an exact display-module revision across
tree, pair and rich views while leaving native payload literals untouched.
`publish-final` checks the cumulative four-snapshot / 256 MiB cap before delivery.
Sparse cohorts retain input conditions from any scheduled observation; missing
comparison arms remain unavailable and receive no fabricated outcomes or deltas.
