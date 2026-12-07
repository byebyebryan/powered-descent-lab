# Late coordinated braking in Terminal PDG

Removing the late centerward acceleration request recovered all seven
crashes in a targeted matched comparison and preserved all six existing
landings. The seven recoveries span five distinct mission parents. The
same change increased mean absolute center error by 2.94 m on the six
shared landings.

[Interactive matched flight report](http://starship:8787/reports/39548d2adeac5883683329d7e00908873d7d7134365e8ff01efca3adbf5d8d28/)

The [live-handoff study](live_terminal_handoff_results.md) identified a late
failure pattern across different approach histories. In all nine live
crashes, sideways speed rose from about 0.55 m/s at 8 m of foot clearance to
3.8–4.0 m/s at 3 m. The subsequent review located a coordinated-braking
command that kept accelerating toward center while adding vertical braking.
The matched intervention tests a single change to that command path.

## Results

| Stage | Ordinary target landings | Intervention target landings | Recovered | Regressed |
| --- | ---: | ---: | ---: | ---: |
| Contact anchors | 2/4 | 4/4 | 2 | 0 |
| Crossed apex and descending extension | 4/9 | 9/9 | 5 | 0 |
| All selected pairs | 6/13 | 13/13 | 7 | 0 |

The contact anchors use seed 419 and two retained histories on each parent.
Live control on nominal 006 recovered at 8.5 s, from 3.019 to 0.568 m/s
sideways at contact. Its successful stock branch was preserved. Stock
control on nominal 005 recovered at 7.5 s, from 2.870 to 0.567 m/s at
contact. Its successful live branch was also preserved.

On shifted apex 004 the earlier and later takeovers originally traded
successes between seeds 773 and 947. The change recovered the failed branch
in both seeds while preserving both successful histories. Seed 947's
successful live branch recorded a coordinated-braking command but never
needed suppression and retained the same command tape. Shifted apex 000
recovered its failed live branch and preserved its successful fixed-clock
branch. All three descending shifted 005 branches landed after the
intervention, including the stock failure that lacked the large early
centerward tilt used to identify the original pattern.

| Mean on the six shared landings | Ordinary | Intervention | Change |
| --- | ---: | ---: | ---: |
| Post-branch fuel used | 104.55 kg | 94.72 kg | −9.83 kg |
| Post-branch flight time | 4.32 s | 3.92 s | −0.41 s |
| Absolute center error | 5.28 m | 8.22 m | +2.94 m |

The recovered flights landed 8.96–10.04 m from center. The largest sideways
contact speed across the 13 modified flights was 0.89 m/s against the
2.0 m/s limit. A visible precision trade-off came from the successful
contact nominal 006 stock branch, whose center error moved from 1.67 to
9.31 m. These selected pairs support a failure diagnosis and define the
precision problem for a later design.

## Intervention and proof

The [standalone controller experiment](../pd-control/src/terminal/mod.rs)
removes centerward requested horizontal acceleration when coordinated braking
wins dispatch. It preserves the allocated upward request and uses the same
thrust and tilt conversion. The measured motion can differ while the
attitude slews. Samples record the actual selected coordinated command
separately from the existing base guidance status.

The [research host](../examples/coast-ignite-policy/examples/whole_motion.rs)
reaches the first native-owned descending half-second boundary with positive
foot clearance at or below 8 m under the original flight commands. It
applies the opt-in mode to the existing Terminal PDG instance. Ordinary
readback reproduced each retained episode, trace and controller frame
apart from wall-clock compute time. Each pair matched the scenario, full
pre-command state, held command and command/frame prefix. All 26 captures
passed integrity, reconstruction, complete replay and three neutral replays.
Incoming-contact values come from the last physical state before landing
normalization.

An independent readback verified all 26 capture hashes. In 12 pairs it
matched the state through the first altered command and confirmed equal
allocated and issued-request upward acceleration on that command. The
remaining pair reproduced its full original episode.

The create-only evidence and staged decision seal live in
`outputs/course-planner/late-terminal-braking.LUCFfRF3/` in the main
checkout, with separate `anchors/` and `extend/` input seals, summaries
and full captures. The retained `fly-sealed.py` drove both stages and
`first-command-audit.json` records the independent readback.
The [reusable study runner](../experiments/course-planner/late_braking_study.py)
then reproduced all 26 episodes, command tapes, stable controller frames
and braking samples. Its stage audits and `runner-parity.json` record that
reproduction separately from the definitive pairs.

## Decision

Retain the ablation as a diagnostic arm. The useful next design should
preserve sufficient lateral braking and attitude-settle time for a safe
footprint while moving any useful precision correction earlier. Compare
it to ordinary Terminal PDG and this intervention on fresh parents with
the existing landing, fuel, time and placement criteria. The present
results cover selected saved flat flights with the same vehicle and
actuation model. A future learned decision can target approach setup once
the terminal behavior has a qualified reference.
