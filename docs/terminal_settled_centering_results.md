# Settled centering before terminal braking

The [late braking experiment](late_terminal_braking_results.md) recovered
seven matched crashes by removing the final centerward acceleration request.
It increased mean absolute center error from 5.28 m to 8.22 m on six shared
landings. The follow-up adds an earlier centering correction and retains
that same late braking protection.

Settled centering landed all 13 retained comparisons and all 48 fresh
matched histories. It reduced mean absolute center error by 0.50 m
against late suppression on the fresh panel while keeping all landings.

[Interactive retained and fresh comparison](http://starship:8787/reports/d10443e7d15588d435fcad3a51460adfa38946ddedc19d3be5e961577d62f10e/)

## Design

The controller applies the early correction only when standalone Terminal PDG
already selects a powered settled descent. It considers foot clearance above
8 m and at or below 24 m, a target offset inside the upright footprint
limit, inward motion at no more than the safe tangential speed, and attitude
inside the touchdown tilt limit. A quarter of the upright footprint limit
defines the center region.

The calculation reserves the existing rescue clearance, enough time for
tilting, reversing and leveling at the configured slew rate, and two
controller updates. It limits the desired inward speed using available
horizontal authority, time to brake, and distance to the center region.
It preserves the ordinary command's requested upward acceleration and
checks that the issued throttle and tilt represent it. At its own first
descending half-second boundary with positive foot clearance at or below
8 m, the candidate ends the early correction and latches suppression of
centerward acceleration when coordinated braking wins. The native
controller keeps its state across both boundaries.

The [controller implementation](../pd-control/src/terminal/mod.rs) and
[whole-motion research host](../examples/coast-ignite-policy/examples/whole_motion.rs)
carry the opt-in mode for flat terrain.

## Retained comparisons

The sealed test includes the same 13 matched continuations across five
selected parents. All three arms replayed the same original scenario and
warm-controller state to the first native-owned descending request
boundary with positive foot clearance at or below 24 m. The two controls
reproduced the ordinary and late-suppression captures. Readback compared
command and frame prefixes, the full pre-command state, and the first
actual changed command at an identical observation.

| Arm | Verified landings | Mean absolute center error on six shared landings | Mean fuel | Mean time |
| --- | ---: | ---: | ---: | ---: |
| Ordinary | 6/13 | 5.28 m | 681.73 kg | 28.66 s |
| Late suppression | 13/13 | 8.22 m | 671.89 kg | 28.25 s |
| Settled centering | 13/13 | 6.03 m | 676.14 kg | 28.45 s |

Settled centering recovered 2.19 m of mean placement versus late
suppression, above the registered 0.75 m advance threshold. It preserved the
entire apex 004 seed 947 live control tape. All 13 landings passed the full
proof tuple, and fuel and time stayed inside the +5% and +1 s limits on the
fixed shared six.

## Fresh comparison

The sealed panel uses 24 independent airborne parents across apex,
descending and contact starts, with four per family and shift. It excludes
direct and reflected origin twins in the prior inventory and live handoff
panel. Each parent contributes a stock history and one preassigned frozen
pilot history using live or fixed-clock handoff. Each history flies the ordinary,
late-suppression and settled-centering arms. The original episode defines the
first warm 24 m boundary and the ablation's original 8 m boundary. The
candidate latches late suppression on its own trajectory.

| Original history | Ordinary | Late suppression | Settled centering | Candidate center error vs suppression |
| --- | ---: | ---: | ---: | ---: |
| Stock | 23/24 | 24/24 | 24/24 | −0.38 m |
| Live handoff | 12/12 | 12/12 | 12/12 | −0.81 m |
| Fixed-clock handoff | 12/12 | 12/12 | 12/12 | −0.42 m |
| All histories | 47/48 | 48/48 | 48/48 | −0.50 m |

The registered gate required zero landing losses against either comparator
and at least 0.25 m of parent-balanced placement improvement against late
suppression, with no more than 5% extra fuel or 1 s extra time. The candidate
used 0.49% more fuel and took 0.13 s longer than late suppression on shared
landings. Both variants recovered the same ordinary stock contact miss.
Early centering changed 13 histories. Against suppression, 12 improved in
placement, one worsened, and 35 stayed equal. The paired mean gain was
1.16 m on contact, 0.31 m on descending and 0.01 m on apex. On nominal
contact 002, the stock history gave up 1.65 m while the clock history
improved by 4.76 m.

The learned-prefix candidate landed 24/24 while original stock landed 23/24.
On the 23 shared landings it used 7.91% more fuel, took 1.72 s longer,
and had 0.48 m more center error. Four of 12 family, shift and history groups
met the ordinary stock count and cost bands. Giving both sides settled
centering kept a similar gap across 24 shared landings, with +7.12% fuel,
+1.49 s and +0.64 m mean center error on the learned-prefix history.

## Proof and next decision

All 183 captures passed integrity, reconstruction and complete replay,
including 549 neutral replays. Independent retained readback verified the
issued upward request for all 1,852 early updates. The fresh run and
independent readback bound captured bytes, scenarios, actor and binary
identities, pre-command prefixes, and outcome tuples.

Create-only evidence lives in
`outputs/course-planner/settled-centering.JzqExtZa/` in the main checkout.
The retained and fresh seal and summary files bind their evidence. The
fresh roster, retained and fresh drivers, independent command readback,
and paired stock reference are stored beside those stages.
The [retained study runner](../experiments/course-planner/terminal_centering_study.py)
reproduced all 39 episodes, command tapes, activation records and controller
frames apart from wall-clock profiling. The `runner-parity.json` receipt
records that comparison.

Use the candidate as an opt-in terminal baseline on the tested flat
airborne envelope. The learned approach remains the larger end-to-end
cost opportunity. The next learned comparison can test one bounded entry
state target, with an unchanged terminal controller and matched fixed or
scheduled and stock approaches.
