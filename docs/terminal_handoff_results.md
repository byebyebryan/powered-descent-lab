# Matched terminal handoff on learned approaches

On 59 eligible recorded learner arrivals, transferring to corrected standalone
Terminal PDG recovered all 12 learner misses and preserved all 47 learner
landings. The scripted continuation on the same tracker also recovered all 12
misses and lost one prior landing. This experiment locates recoverable error
after the recorded approach state on the development panel. The source cases
reuse 20 mission parents across three frozen imitation checkpoints.
[Interactive handoff report](http://starship:8787/reports/6aa25d8525c5727af0941dcde919efd0163939e8286e54980c3ba81068539ec7/) ·
[Control ownership and closeout](learned_guidance_closeout.md) ·
[Earlier full-flight comparison](http://starship:8787/reports/99853b1998580a4c42ab7e157a0dad8e9f5c48b3f79ca290c350306e1c59fa52/report.html)

| Handoff timing | Frozen learner | Script on the tracker | Corrected Terminal PDG |
| --- | ---: | ---: | ---: |
| Before native flare | 29/36 | 36/36 | 36/36 |
| In native flare | 18/23 | 22/23 | 23/23 |
| All matched arrivals | 47/59 | 58/59 | 59/59 |

One of the 60 scheduled learner runs, seed 947 on `pad-003`, never
entered either window. It kept the frozen learner and reproduced its verified
landing. It remains in the coverage ledger and outside the table of paired
outcomes. All 60 unchanged learners reproduced their saved results.

## Where the loss was recovered

The changes below are alternative minus frozen learner on pairwise shared
verified landings. Flight time and fuel are measured from the shared handoff.
The command prefix is identical, so absolute changes equal the changes in
whole-flight totals. Handoff rescues and losses stay in the outcome table.

| Timing and continuation | Shared landings | Fuel change | Time change | Absolute pad-center error change |
| --- | ---: | ---: | ---: | ---: |
| Pre-flare script | 29 | −458.0 kg | −17.14 s | −4.74 m |
| Pre-flare Terminal PDG | 29 | −594.3 kg | −22.50 s | −4.43 m |
| In-flare script | 17 | −519.3 kg | −20.82 s | −3.88 m |
| In-flare Terminal PDG | 18 | −455.9 kg | −19.04 s | −1.16 m |
| All script pairs | 46 | −480.6 kg | −18.50 s | −4.42 m |
| All Terminal PDG pairs | 47 | −541.3 kg | −21.17 s | −3.17 m |

On all 46 runs that landed in every arm, Terminal PDG used 61.2 kg less
post-handoff fuel and 2.67 s less time than the script on average, with
1.40 m more absolute center error. Before flare, it saved 136.3 kg and
5.36 s on the 29 common flights. In flare, the script used 66.8 kg less
fuel and 1.90 s less time on the 17 common flights. This split matters
when choosing where to hand over.

- **Seed 419, `rising-002`.** At 25.5 s the learner handed over
  the same state to both continuations. Terminal PDG landed at 34.64 s
  with 0.40 m center error. The script landed at 40.02 s with 0.02 m error.
  The frozen learner touched down off target.
- **Seed 419, `pad-000`.** The low arc supplied an in-flare state at
  23.0 s. The learner used 2,111 kg in 69.86 s, Terminal PDG used 1,632 kg
  in 52.86 s, and the script used 1,139 kg in 35.93 s. Even from the same
  low arrival, the choice of terminal guidance materially changed the cost.
- **Seed 947, `pad-002`.** The script touched down off target after a
  21.5 s in-flare handoff. Terminal PDG landed 3.30 m from center and
  the unchanged learner landed 13.45 m from center.

## Flight and proof contract

The prior roster and command evidence came from the saved ordinary flights
of seeds 419, 773 and 947. Each possible switch was on the original half-second
decision grid, after at least one learned request. To enter the diagnostic
window, the ship had to be descending with 12–60 m of foot clearance
and no more than 60 m of horizontal offset. The sealed case manifest
picked the first eligible saved observation with body altitude above the
native 40 m flare threshold. For runs with no such observation, it used the
first eligible observation in the 8–40 m body-altitude band. This timing
selection is defined over saved traces. A live handoff rule and its behavior
under unseen conditions require a separate evaluation.

Every arm starts from the original scenario with the original clock and
budget. Tracker requests reproduce the historical observations and controls
before the switch. At the selected command boundary, the script receives
the actual new observation or a freshly reset standalone Terminal PDG
produces the first native frame. Native frames then run at 60 Hz and stop
soliciting motion requests.

The 178 complete captures passed integrity, controller reconstruction and
three exact neutral command replays each. Readback independently recomputed
command digests, matched the common prefix and full pre-command state for
all 59 paired arrivals, and checked fuel and outcome accounting from the
captured states. The adapter matched every command and controller frame
on 16 retained tick-zero stock Terminal PDG flights. The original two-argument
tracker invocation also reproduced its retained command log, trace and episode.

The create-only evidence is under
`outputs/course-planner/terminal-handoff.Q5ODFbPc/` in the main checkout.
`full/input-seal.json` binds the sources, frozen checkpoints and branch
ticks. `full/cases/` holds native captures, request logs and case receipts.
`run_panel.py` drove the published panel, and
`independent_audit.py` reproduced the reported numbers.
The stock native parity cases and the four qualifying smoke cases retain
separate receipts. The repository [runner](../experiments/course-planner/terminal_handoff_study.py)
and [audit](../experiments/course-planner/terminal_handoff_audit.py) reproduce
the four smoke cases and the full readback. The runner takes the panel name
followed by the binary, evidence root, and a new output directory.

## Decision

Use corrected Terminal PDG as the terminal baseline for the next phased
experiment. The paired script recovery also shows how much of the problem
was in the learned requests. The low-arc cases make it worth testing where
to switch. On fresh locked mission parents, compare an observable live
handoff with native from start and a fixed or scheduled handoff. Keep coverage,
misses, fuel, time, and touchdown placement visible by family. Validate a
useful handoff decision before fitting a bounded learned correction.
