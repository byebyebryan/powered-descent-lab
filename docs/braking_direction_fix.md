# Braking-study direction and execution-status correction

The November 16 bug report identifies two distinct problems in the
[closed study](braking_goal_execution.md): index parity couples rightward travel
to 800 m and leftward travel to 1,600 m; ordinary crash labels fail to distinguish
a rejected landing plan from an activated burn. The raw trajectories are genuine.
No-plan causes the experimental wrapper to hold zero thrust, not to run Poly.

## Correction

The `paired_v2` generator emits right/left executions for every combination of
height 450/900 m, lateral speed 100/140/180 m/s, descent speed 20/50 m/s and
distance 800/1,600 m. Its 48 versioned inputs share 24 condition identities and
seeds. Mirrors are not extra independent originals. Frozen v1 inputs, source
snapshots, captures and reports remain unchanged.

The renderer derives landing-execution text from saved selection/activation
facts. Compact single and comparison rows retain their physical outcome badge
and add a short status note. Rich detail shows the same distinction. Missing
historical metadata remains absent; it is not inferred from fuel or crash alone.
There is no actuator, search-bank, fallback, physics or native phase change.

## Bounded validation

`experiments/braking-goals/paired_check.py` freezes the corrected generator and
all 48 direct cases before execution. The unchanged retained timing runtime
uses the same native 132-pair bank, original clocks, mass, fuel and rotation.
Every case receives complete capture, native physical replay, Summary equality
and controller reconstruction. An independent saved-data audit checks exact
reflection of every native sample and command, selection, outcome and fuel.
Preservation hashes protect all earlier captures/inputs and foreign changes.

This re-executes exposed physical magnitudes and adds their mirrors; it is not
fresh statistical confirmation or another decision-value study. No goal recipes,
model fits, RL updates, old outcomes or learning-stop decisions are changed.
The corrected population cannot inherit the closed v1 learning gate.

Bounds are declared in the new create-only allocation: one native worker,
60 million native/model/forecast/replay steps, 48 complete captures, one hour
including delivery, 768 MiB new output/publication bytes and 40 GiB free space.
The maintained tree and rich views are reused in a new immutable single-run
report. Publication reuses the existing shared service; no service lifecycle
changes, cleanup, default promotion or push is included.

Source and focused software checks precede execution. Final acceptance requires
all matched traces, proof/inventory/accounting, the maintained developer gate,
browser review, served bytes and preserved original evidence. Results and the
corrected report link are recorded below.

## Verified result

Source fix `d601e53` precedes the new allocation at
`outputs/braking-direction-fix/20261116T190324Z`. All 48 scheduled direct runs
have complete captured physical/mission/integrity/replay evidence, Summary
equality and 96 controller reconstructions. All 24 mirror pairs have exactly
reflected native samples and commands, equal fuel and equal timing selections.

| Initial distance | Rightward landing | Leftward landing | No-plan / no-burn per direction |
| --- | ---: | ---: | ---: |
| 800 m | 4/12 | 4/12 | 8/12 |
| 1,600 m | 12/12 | 12/12 | 0/12 |

The apparent left/right difference disappears when distance is controlled.
This fixes the test-set confound; it does not add a recovery controller.
All sixteen no-plan executions retain zero commanded thrust and their actual
coast-to-impact failure. The remaining thirty-two activate Poly and verify
target landing. Neither the search bank nor controller behavior is changed.

[Open the corrected report](http://starship:8787/reports/d4aa49d0be50fdafd01d04496dc01955add8a9b372dcebe9897f9cab6341b359/report.html).
It uses the maintained single-run tree and all 48 rich detail views. Optional
execution notes also work in comparison rows; older records without those facts
remain unchanged. Single-run transport no longer requires study/comparison
metadata, while navigation and projection remain mandatory. Lossless packing
reconstructs the rich HTML exactly.

The accepted edition corrects a generic procedural-transfer hierarchy caption
with a checked display-only patch. All packed scientific files remain identical.
Two immutable editions total 16,693,510 published bytes; the accepted edition
contains 8,346,990 bytes in 24 files, each checked against its served bytes.
The existing 8787 server PID 14569 is reused; no server lifecycle changes occur.

Browser acceptance traverses all six groups and 48 compact rows, verifies
approximately 125 px collapsed desktop rows, and checks no-plan status in both
the tree and rich detail. Phone review at 390 px has no page overflow. Native
plots and saved failure proof load; there are no application warnings/errors.
Temporary viewport changes are reset and owned review tabs are closed.

The maintained developer gate passes all nineteen checks, including 133
JavaScript tests. Seven focused braking checks, three packing checks and the
native execution-status regression pass. External 44-case parity is not selected.
Independent audits verify 192 protected earlier capture/input files, the old
closure and learning-stop hashes, all pre-existing foreign work and complete
new accounting. Campaign work is 19,854,392 charged steps, under the declared
60-million-step, 48-capture and 768 MiB output/publication bounds. No RL updates
or new learning/confirmation allocation occur. Changes are committed locally;
push, cleanup, fallback-control changes and default promotion are outside this fix.

The subsequent [Poly search recovery](poly_search_recovery.md) addresses finite
reference/search limitations as a separate, explicitly named controller mode.
Its results do not replace this unchanged-controller baseline.
