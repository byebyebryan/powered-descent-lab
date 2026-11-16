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
corrected report link are recorded below after those checks complete.
