# Transfer Suite Design

[Documentation home](README.md) · [Evaluation workflow](evaluation.md#batch-eval) · [Terminal suite](terminal_suite.md)

This document defines the first `pd-lab` transfer-guidance matrix. It is a
separate Phase 3 family, not another terminal `condition_set`.

## Scope

The first transfer slice tests point-to-point travel from a source pad to a
target pad, then safe touchdown on the target. It should reuse terminal guidance
for the final landing phase instead of mutating the terminal suite into a
route-planning benchmark.

The v1 contract is:

- launch from the source pad
- boost toward the route
- coast or hand off when inside the terminal gate
- land on the designated target pad

The maintained score is still the final `landing_on_pad` goal. Boost-cutoff and
handoff quality should show up first as controller telemetry and report
diagnostics, not as a separate `timed_checkpoint` pass/fail goal.

## Geometry

The matrix uses a one-sided signed route arc around the target:

- target pad fixed at `(0, 0)`
- source pad resolved from:
  - `source_x = -radius * cos(route_angle)`
  - `source_y = -radius * sin(route_angle)`
- positive `route_angle` means the target is uphill from the source
- negative `route_angle` means the target is downhill from the source
- left/right route duplication is intentionally omitted for v1

The initial family is `signed_route_arc_transfer_v1`:

- radius tiers: `short = 400m`, `nominal = 800m`, `long = 1200m`
- omitted `radius_tiers` selectors default to `nominal`
- smoke route angles: `r-60`, `r-30`, `r00`, `r+30`, `r+60`
- full route angles: `r-80`, `r-60`, `r-45`, `r-30`, `r-15`, `r00`, `r+15`,
  `r+30`, `r+45`, `r+60`, `r+80`

Transfer seeds are deterministic geometry perturbations, not controller
randomness. Seed `0` keeps the nominal radius. Smoke seeds cover nominal and
`+/-3%` route radius. Full seeds cover the nominal radius plus progressively
wider radius offsets up to about `9%`. The selector `radius_tier` still names
the nominal tier (`short`, `nominal`, or `long`); resolved metadata records the
actual `route_radius_m`, `route_radius_nominal_m`, `route_radius_pct`, and
`route_radius_jitter_m`.

## Terrain

Transfer v1 may generate simple monotonic source-to-target terrain for physical
miss/crash containment. That terrain is not a terrain-avoidance objective.

Generated terrain must:

- contain the full source-to-target route domain
- keep flat plateaus under both pads
- stay monotonic between the source and target elevations
- avoid introducing local obstacles that require route-level replanning

Terrain avoidance remains parked above terminal guidance. Future work should
validate approach corridors, waypoints, or collision-course warnings before
terminal handoff rather than teaching the terminal controller arbitrary terrain
navigation.

## Pack And Selector Shape

Transfer packs use a first-class pack entry:

```json
{
  "id": "transfer_guidance_clean_empty",
  "transfer_matrix": "signed_route_arc_transfer_v1",
  "base_scenario": "../scenarios/flat_terminal_descent.json",
  "lanes": [{ "id": "current", "controller": "transfer_pdg" }],
  "seed_tier": "smoke",
  "vehicle_variant": "empty",
  "expectation_tier": "reference"
}
```

Current corpus tiers:

- `transfer_bot_lab_suite`
  - 45 runs
  - 3 payload tiers: `empty`, `half`, `full`
  - smoke route angles: `r-60`, `r-30`, `r00`, `r+30`, `r+60`
  - smoke seeds: `0`, `1`, `2`
  - intended as the fast transfer controller gate
- `transfer_route_angle_suite`
  - 99 runs
  - the same 3 payload tiers and smoke seeds
  - all 11 signed route angles from `r-80` through `r+80`
  - still fixed at `radius_tier = nominal`
  - intended as the nominal-radius route-shape diagnostic pack before full
    seeds
- `transfer_radius_tier_suite`
  - 135 runs
  - the same 3 payload tiers and smoke seeds
  - smoke route angles only
  - all 3 radius tiers: `short`, `nominal`, `long`
  - intended as the fast distance-sensitivity gate
- `transfer_route_angle_radius_suite`
  - 297 runs
  - the same 3 payload tiers and smoke seeds
  - all 11 signed route angles and all 3 radius tiers
  - intended as the wide smoke distance/route-shape diagnostic
- `transfer_route_angle_radius_full_solved`
  - 1080 runs
  - the same 3 payload tiers and all 12 full seeds
  - all 3 radius tiers
  - route angles from `r-80` through `r+60`; this historical partition still
    provides the broad full-seed direct-transfer reliability gate
- `transfer_route_angle_radius_frontier_full`
  - 108 runs
  - the same 3 payload tiers and all 12 full seeds
  - all 3 radius tiers
  - `r+80` only
  - retained as the focused steep-uphill regression despite its historical
    `frontier` name; the current controller lands all `108` runs
- `transfer_waypoint_rpos80_smoke`
  - archived 27-run matrix; execution retired
  - `r+80` only, all 3 payload tiers, all 3 radius tiers, smoke seeds
  - used the `single_dogleg_v1` waypoint profile
  - historical hairpin diagnostic, not a maintained gate
- `transfer_waypoint_rpos80_full`
  - archived 108-run matrix; execution retired
  - `r+80` only, all 3 payload tiers, all 3 radius tiers, all 12 transfer seeds
  - used the `single_dogleg_v1` waypoint profile
  - retained with the smoke pack as metadata and saved evidence only
- `transfer_waypoint_contract_rpos80_smoke`
  - archived 27-run matrix; execution retired
  - same geometry as `transfer_waypoint_rpos80_smoke`
  - used `evaluation_goal = waypoint_handoff` to score the first waypoint
    contract directly
  - parked diagnostic history
- `transfer_waypoint_contract_rpos80_full`
  - archived 108-run matrix; execution retired
  - same geometry as `transfer_waypoint_rpos80_full`
  - parked diagnostic history
- `transfer_waypoint_bend_rpos80_smoke`
  - 27 runs
  - same axes as the dogleg smoke pack
  - injects the smoother `single_bend_v1` waypoint profile
  - retained as the focused smooth `r+80` waypoint regression
- `transfer_waypoint_bend_rpos80_full`
  - 108 runs
  - full-seed reliability gate for the smoother waypoint workbench
- `transfer_waypoint_bend_contract_rpos80_smoke`
  - 27 runs
  - scores the smoother waypoint profile at the first handoff
- `transfer_waypoint_bend_contract_rpos80_full`
  - 108 runs
  - full-seed contract probe for the smoother waypoint profile
- `transfer_waypoint_turn_smoke`
  - 81 landing runs over `r-30 | r00 | r+30`, nominal radius, all 3 payload
    tiers, all 3 smoke seeds, and three balanced turn profiles
  - the maintained broad waypoint-guidance workbench
- `transfer_waypoint_turn_contract_smoke`
  - the same `81` selector cells as `transfer_waypoint_turn_smoke`
  - scores `continuation_pass_through_v1` at the first waypoint handoff instead
    of allowing final-landing recovery to hide route-quality errors
- `transfer_waypoint_turn_route_angle_smoke`
  - 135 landing runs over all three balanced turn profiles,
    `r-60 | r-30 | r00 | r+30 | r+60`, all payload tiers, nominal radius, and
    smoke seeds
  - extends physical-outcome evidence without replacing the faster 81-run gate
- `transfer_waypoint_turn_contract_route_angle_smoke`
  - the same 135 selector cells and geometry as the route-wide turn landing pack
  - scores the first handoff contract independently from final-leg recovery
- `transfer_waypoint_sequence_smoke`
  - 27 final-landing runs over the maintained `double_bend_v1` profile, three
    representative route angles, all payload tiers, nominal radius, and smoke
    seeds
  - the maintained multi-waypoint physical-outcome baseline
- `transfer_waypoint_sequence_contract_smoke`
  - the same 27 selector cells and geometry as the sequence landing pack
  - scores every waypoint in order with `evaluation_goal = waypoint_sequence`
- `transfer_waypoint_sequence_route_angle_smoke`
  - 45 final-landing runs over `double_bend_v1`, the five smoke route angles,
    all payload tiers, nominal radius, and smoke seeds
- `transfer_waypoint_sequence_contract_route_angle_smoke`
  - the same 45 selector cells and geometry as the route-wide sequence landing
    pack
  - scores both waypoints in order with `evaluation_goal = waypoint_sequence`
- `transfer_waypoint_sequence_late_bend_diagnostic`
  - archived 27-run final-landing diagnostic matrix; execution retired
  - preserves physical and handoff-window evidence without making its asymmetric
    route geometry an acceptance gate

Resolved transfer runs use transfer-specific selector fields:

- `mission = transfer_guidance`
- `route_family = signed_route_arc_transfer_v1`
- `route_angle = r-60` style signed labels
- `radius_tier = nominal`
- `resolved_seed = 0` style seed labels
- `vehicle_variant = empty | half | full`
- `waypoint_profile` selects `single_gentle_bend_v1`,
  `single_medium_bend_v1`, or `single_sharp_bend_v1` for the balanced turn
  corpus; the maintained sequence corpus uses `double_bend_v1`. Historical
  `single_dogleg_v1` and `late_bend_v1` strings decode but are rejected for
  execution, even in renamed/custom packs
- `waypoint_handoff_envelope = continuation_pass_through_v1` for maintained
  single-bend and balanced-turn corpora
- `waypoint_handoff_envelope = sequence_pass_through_v1` for the ordered
  sequence corpus
- `lane = current`

For report compatibility, transfer records also populate the existing matrix
slots:

- `arrival_family = route_family`
- `arc_point = route_angle`
- `velocity_band = radius_tier`

Reports should label those levels as `route` and `radius` for transfer missions,
while terminal reports continue to label them as `arc` and `band`.

## Controller Direction

`transfer_pdg_v1` is intentionally staged:

- takeoff/bootstrap from the source pad
- boost toward the target route
- optional coast before terminal gate
- terminal handoff to `terminal_pdg_v1`

This keeps the terminal controller contract narrow: given a reachable,
terrain-valid approach corridor, handle braking, lateral cleanup, descent rate,
attitude, and touchdown.

## Waypoint Guidance Direction

Waypoint guidance was deliberately implemented before waypoint setup. The
maintained guidance contract assumes a higher-level planner has already chosen
the waypoint list and any terrain-valid spatial or energy envelopes. The
current planner and retained V1 history are described separately in
[Waypoint Planning](waypoint_planning.md). V2 owns its piecewise flight loop;
it does not feed these authored route lists to the controller. This suite remains
the authority for current preplanned guidance evidence.

The waypoint controller's job is to follow the currently active leg and keep the
vehicle in a useful state for the next leg. The controller should reason about
the previous anchor, the waypoint that ends the active leg, and the next target
that defines the outbound leg. A waypoint is a pass-through handoff surface, not
a place to stop, hover, or land. Full stop at each waypoint would collapse
waypoint guidance back into repeated transfer plus terminal landing, which is
not the intended product behavior.

Waypoint arrival should therefore be an envelope:

- position: trigger on first inbound entry into the configured capture radius,
  with the waypoint plane as the fallback when the circle is missed
- progress: approach from the active leg; the controller and evaluator share the
  same radius-entry-or-plane trigger instead of inventing separate arrival rules
- outbound state: velocity should have positive progress along the next leg and
  a bounded outbound heading error
- energy: total speed and any optional vertical-rate bounds supplied by the
  route plan should keep the next leg usable

Terrain remains outside waypoint guidance for v1. The planner may place
waypoints and envelopes so terrain clearance is valid, but the guidance
controller should not query terrain to decide avoidance behavior or branch on
terrain fixture labels. Terrain crashes and clearance margins can be reported as
evidence that a waypoint plan is bad; they should not become hidden controller
modes.

The maintained score for transfer reliability remains final landing on the
target pad. Waypoint arrival failures are guidance diagnostics that explain why
final landing failed or why a route is unsafe. The separate waypoint handoff
probe packs intentionally score only the selected waypoint contract so
controller tuning can target pass-through quality before final-landing recovery
hides the problem. Ordered sequence probes extend that rule across the complete
preplanned route: every intermediate contract must pass in order, and the first
failure terminates the probe. Useful report fields are active waypoint index,
active leg index, closest waypoint distance, cross-track miss at the waypoint
plane, waypoint capture time, outbound heading error, outbound speed, vertical
rate at capture, route passed/total, first failed index, and final-leg handoff
quality.

The static waypoint triage tables also expose the route plan itself: normalized
progress, signed source-side offset ratio, signed turn, selected handoff
envelope, maximum speed, and the worst continuation stopping-distance ratio in
the aggregated cell. This keeps corpus geometry review separate from observed
controller behavior.

Implementation checkpoint:

- `TransferRouteSpec` now carries preplanned waypoints.
- `single_dogleg_v1` is retired historical stress geometry. Its four pack
  descriptors remain readable, but neither those IDs nor reuse of the profile
  in renamed/custom packs admits execution.
- `single_bend_v1` is the first smoother waypoint profile. It places one
  pass-through waypoint at 55% of the source-to-target route plus a 20%
  route-radius source-side lateral offset, producing a roughly 44 degree
  nominal turn instead of the roughly 143 degree dogleg hairpin.
- Its distance capture radius stays tight at 10% of route radius, but its
  plane-crossing cross-track band is wider than the dogleg profile because this
  is a pass-through waypoint, not a precision stop.
- The balanced turn profiles keep progress and spatial tolerance fixed. Their
  source-side route-normal offsets are `0.12R | 0.20R | 0.30R`, producing
  signed turns of `-27.24deg | -43.95deg | -62.30deg`. Geometry is never
  lifted in world Y after placement; an unsafe fixture fails resolution.
- `single_straight_v1` was removed because its zero-offset capture volume
  intersected the monotonic route terrain. Pack-resolution tests now require
  fixed positive-normal placement, capture-volume clearance, forward ordered
  legs, and valid explicit multi-waypoint centerlines.
- `pass_through_v1` remains supported for historical artifacts. Maintained
  single-bend packs use `continuation_pass_through_v1`: maximum outbound
  heading error `0.35rad`, minimum outbound progress `8m/s`, maximum outbound
  cross speed `20m/s`, minimum total speed `10m/s`, and maximum total speed
  `52.5 | 65 | 75m/s` for short, nominal, and long radius tiers. Vertical
  speed remains unbounded so the route-relative contract does not encode
  world-frame climb/descent policy.
- `double_bend_v1` places two waypoints at nominal route progress
  `0.33 | 0.67`, each with a `0.20R` source-side offset. The resulting signed
  turns are `-31.22deg | -31.22deg`; waypoint speed caps are
  `55m/s | 65m/s`. Each waypoint's handoff tangent is the normalized bisector
  of its inbound and outbound leg directions.
- The retired diagnostic-only `late_bend_v1` used the same nominal progress
  with offsets `0.13R | 0.26R`. The resulting signed turns were
  `-0.58deg | -59.16deg`, so the first bend no longer reverses direction;
  speed caps are `45m/s | 65m/s`.
- `sequence_pass_through_v1` uses the same `0.35rad` heading, `8m/s` progress,
  `20m/s` cross-speed, and `10m/s` minimum-speed bounds as the maintained
  continuation envelope, but preserves each waypoint's profile-specific
  maximum speed.
- One generic maintained-geometry validator requires exact route-frame
  progress/offset contracts, positive source-side offsets, strictly forward
  ordered segments, monotonically decreasing route-relative headings, expected
  signed turns, non-overlapping capture regions, capture-volume terrain
  clearance, and terrain-valid sampled inter-waypoint centerlines. Endpoint
  launch and landing legs remain dynamically shaped controller trajectories,
  not assumed straight segments.
- Every maintained waypoint also passes a continuation sanity bound. Available
  distance is the outbound center distance minus the current capture radius;
  optimistic stopping distance is `vmax^2 / (2 * max_thrust / initial_mass)`.
  Resolution rejects a stopping-distance ratio above `0.75`.
- `TransferWaypointSpec::assess_handoff` is the single source of truth for
  spatial triggering and outbound-envelope classification in `pd-core`,
  `pd-control`, and `pd-eval`.
- `transfer_waypoint_pdg_v1` is the maintained terrain-blind waypoint controller
  variant. While a waypoint is active, it keeps the leg under powered guidance,
  blocks direct-transfer coast/terminal handoff, and guides to the fixed
  waypoint endpoint with a target velocity aligned to the outbound leg. After
  capture, the existing direct-transfer and terminal logic solve the final leg.
- Fixed acceptance geometry and moving steering geometry are separate. The
  state-target solve always uses the configured waypoint endpoint; the active-leg
  lookahead contributes only a bounded L1-style path correction that fades near
  the handoff and may use at most 15% of current thrust authority.
- Candidate target speeds come from the configured outbound envelope, current
  outbound progress, and transfer cruise speed. Candidate horizons come from
  remaining leg distance and those speeds, not from the mission timeout. The
  controller prefers the shortest authority-feasible candidate and retains that
  per-leg plan until it expires or becomes dynamically infeasible.
- The waypoint solve reuses the same state-target acceleration and thrust/tilt
  allocation primitives as terminal guidance. Telemetry exposes endpoint and
  steering coordinates, target velocity, time to go, required acceleration
  ratio, feasibility, path-correction magnitude, and replan count.
- Active waypoint guidance does not query terrain. Source-pad clearance remains
  a separate launch guard; waypoint placement and terrain-valid arrival
  envelopes remain planner responsibilities.
- V1 capture status remains deliberately spatial and independent from contract
  resolution. Reaching the configured radius opens the handoff window. The
  active leg remains authoritative while heading, progress, cross-speed,
  total-speed, and optional vertical-speed are assessed against the planned
  handoff tangent; a passing state resolves the handoff, while reaching the
  waypoint plane without one resolves it as `plane_deadline`.
- `evaluation_goal = waypoint_handoff` is the first waypoint contract probe. It
  evaluates at controller observation boundaries, opens at capture-radius entry,
  and stops at contract pass or waypoint-plane deadline. This keeps paired
  landing/contract status aligned with what the controller could actually
  observe without treating a recoverable entry state as final.
- `evaluation_goal = waypoint_sequence` owns ordered progress in `pd-core`.
  Intermediate window resolutions advance the active evaluation index without
  ending the run; a `plane_deadline` failure ends with `failed_checkpoint`; the
  final contract pass ends with `checkpoint_satisfied`. Run summaries preserve
  passed, total, and first-failed index.
- Controller route transitions emit one `waypoint/handoff` marker. Batch review
  preserves the ordered marker history and synthesizes the terminal handoff
  from the authoritative final sample because checkpoint evaluation ends before
  another controller update can occur.
- Waypoint-profile transfer runs use a `130s` simulation cap to leave route and
  final-landing headroom. The cap is an evaluation bound, not a controller
  input; candidate horizons and control transitions do not depend on remaining
  mission time.
- Waypoint misses and outbound-out-of-envelope captures are route-contract
  warnings in reports, not mission failures by themselves. The maintained
  score remains final landing, but capture/contract warnings keep route quality
  visible.
- Waypoint turn-feasibility telemetry now reports remaining distance to the
  waypoint plane, estimated time to plane, required turn distance, shaping-start
  distance, and turn margin. Earlier local target blending, boost-score
  tie-breakers, and active-waypoint coast previews did not create a corrective
  arrival objective and have been removed. The retained state-target mechanism
  is route-frame and envelope driven; it does not branch on profile or route
  labels.
- Waypoint-profile report rows now include the profile, resolved handoff
  envelope, turn angle, and outbound cross speed. Multi-profile review trees add
  a profile level before route; single-profile reports retain their compact
  route-first hierarchy.
- Multi-waypoint batch reports add a collapsed route summary and one aggregate
  row per expected waypoint. Existing scalar waypoint fields remain aliases for
  waypoint zero, so single-waypoint report behavior is unchanged.

Transfer reports derive handoff review metrics from controller telemetry without
changing controller behavior:

- `transfer_final_phase`
- `transfer_terminal_entry_kind`
- `transfer_terminal_handoff_time_s`
- `transfer_terminal_handoff_dx_m`
- `transfer_terminal_handoff_height_m`
- `transfer_terminal_handoff_speed_mps`
- `transfer_terminal_handoff_gate_mode`
- `transfer_terminal_handoff_projected_dx_m`
- `transfer_terminal_handoff_impact_angle_deg`
- `transfer_terminal_handoff_boost_quality`
- `transfer_terminal_handoff_latest_safe_margin_s`
- `transfer_terminal_handoff_required_accel_ratio`
- `transfer_terminal_post_handoff_apex_gain_m`
- `transfer_terminal_post_handoff_time_to_apex_s`
- `transfer_terminal_post_handoff_apex_dx_abs_m`
- `transfer_terminal_low_altitude_rebound_gain_m`
- `transfer_terminal_low_altitude_rebound_origin_dx_abs_m`
- `transfer_terminal_low_altitude_rebound_near_pad`
- `transfer_boost_projected_dx_m`
- `transfer_boost_impact_angle_deg`
- `transfer_boost_apex_over_target_m`
- `transfer_boost_quality`
- `transfer_boost_settled_quality`
- `transfer_boost_settled_projected_dx_m`
- `transfer_boost_cutoff_time_s`
- `transfer_boost_cutoff_projected_dx_m`
- `transfer_boost_cutoff_impact_angle_deg`
- `transfer_boost_cutoff_apex_over_target_m`
- `transfer_boost_cutoff_quality`
- `transfer_shape_curve_rmse_m`
- `transfer_shape_apex_error_m`
- `transfer_shape_projected_dx_abs_mean_m`
- `transfer_shape_projected_dx_abs_max_m`
- `transfer_shape_shortfall_ratio`
- `transfer_boost_burn_duration_s`
- `transfer_boost_burn_fuel_used_kg`
- `transfer_boost_burn_avg_throttle`
- `transfer_terminal_gate_mode`
- `transfer_terminal_gate_latest_safe_margin_s`
- `transfer_terminal_gate_required_accel_ratio`
- `transfer_corridor_mode`
- `transfer_corridor_min_margin_m`

These appear in `summary.json` per-run review records and in seed-row details
for transfer batch reports. The shape fields are Pylander-inspired diagnostics:
they freeze the first boost-window route to the target, compare the actual path
against a parabolic reference, and keep final touchdown as the scored goal.
The rebound diagnostic arms only after terminal handoff, below `25m`, and while
descending. It measures later altitude gain from the running low point and
classifies the origin as near-pad only within three target-pad half-widths, so
distant recovery climbs do not masquerade as touchdown chatter.

Terminal guidance telemetry separates the fresh selector result from an active
retained plan with `guidance.candidate_burn_time_s`, `guidance.plan_active`,
`guidance.plan_arrival_time_s`, and `guidance.plan_replan_count`. It also emits
`guidance.vertical_braking_margin_m` continuously and records one
`guidance/plan_release` marker with `guidance.plan_release_reason` when a
retained plan ends.

Batch reports render transfer-specific triage sections before the Review Tree:

- `Transfer Handoff Triage` is the primary controller-tuning view. It groups
  current-lane runs by condition, route, radius, and vehicle, then sorts by
  failed/frontier status and near-pad terminal rebound before handoff height,
  speed, projected `dx`, and boost-cutoff projected `dx`. The rebound cell
  retains its origin `dx`; distant low-altitude recovery climbs remain visible
  without receiving the near-pad risk treatment.
- `Waypoint Handoff Triage` appears for waypoint packs and keeps profile plus
  envelope provenance beside spatial status, outbound heading/progress/cross
  speed, and the worst seed.
- `Transfer Shape Triage` remains a visual-shape diagnostic sorted by worst
  successful shape RMSE. It should explain "landed but ugly" transfer paths,
  not replace the handoff gate/cutoff read.

The current staged controller uses the transfer diagnostics directly:

- boost continues until the ballistic target-y crossing is in-band instead of
  stopping on along-track speed alone
- uphill boost tilt is limited by route steepness and current touchdown
  clearance so source-slope climbs stay more vertical
- when the target-y crossing is reachable but the projected `dx` misses, boost
  steers by projected miss direction rather than current `dx` alone
- boost-quality and apex-target calculations use the first boost-window route
  anchor so the intended shape does not shrink as the vehicle approaches the
  target
- terminal handoff is gated by the terminal controller's read-only
  recoverability estimate rather than just route distance/height
- uphill boost samples a local source-to-target terrain corridor and caps tilt
  near vertical until the craft has clearance over the immediate ramp
- while that steep corridor is tilt-limited, targetward lateral speed above
  `3m/s` selects bounded opposite-tilt braking candidates. This is a generic
  geometry/velocity rule, not an `r+80` branch.
- coast pre-aligns upright retrograde without commanding max tilt during
  ascent
- once the target-y crossing is reachable, boost steering and candidate scoring
  penalize both shortfall and overshoot around the projected landing `dx`
- uphill coast may enter terminal control just before crossing target height,
  but only when the crossing is imminent, the projected terminal miss is
  centered, and the latest-safe gate is already close
- an active waypoint stays under powered state-target guidance; generic
  boost/coast/terminal staging resumes only after spatial capture
- after waypoint capture, long-horizon terminal entries retain an absolute
  arrival time instead of selecting a fresh time-to-go every update. Short
  candidates remain receding; an ascending short candidate can still enter the
  retained plan if it reaches the long-capture ceiling before apex.
- the retained horizon counts down against simulation time, targets the upright
  touchdown-center height, and releases permanently to the existing terminal
  recovery either at the captured latest-safe braking boundary or when its
  attitude-aware vertical braking margin reaches zero. The safety release uses
  clearance, sink rate, current attitude, current thrust-to-weight, and gravity;
  it does not use route/profile labels or the scenario timeout.
- retained terminal plans are enabled only for waypoint transfer. Standalone
  terminal and direct-transfer entries preserve their existing receding-horizon
  behavior.

The corridor guard is still route-local, not broad terrain avoidance. It is
intended to protect near-source uphill climbs from terrain collision without
turning transfer guidance into a full route planner.

## Current Checkpoint

### Deterministic direct-transfer baseline

Run the ordinary `transfer_pdg` controller on a routed mission. Transfer guidance
flies the takeoff, boost and coast. At terminal entry it delegates approach and
touchdown to its embedded Terminal PDG. Source-clearance protection can still
intervene. The baseline uses deterministic guidance throughout.

On the canonical empty-vehicle 800 m level route, transfer hands off 10.78 s
after launch at 214.46 m above the destination. Takeoff ended at 1.00 s
and boost ended at 8.68 s. The vehicle then coasted for 2.10 s with zero
throttle on all 126 coast updates. At handoff it was still climbing at
6.94 m/s with 441.24 m remaining. All 647 commands before the handoff match
the previous controller exactly. The late climb came from the
terminal command. At entry the old allocator requested 42.67% of maximum thrust.
Passing this fraction straight to the engine, which has a 25% minimum, produced
57.00% thrust. Ordinary routed direct-terminal guidance now translates the
requested thrust through the engine's throttle curve. It also critically damps
horizontal position tracking for the selected time-to-go and reserves thrust
for the vertical request before assigning lateral thrust. Throttle conversion
alone fixed the climb but carried the vehicle 3.5 m past the far pad edge on
this flight. The paired correction approaches the pad without reversing.

| Flat 800 m, measured from launch | Before correction | Corrected |
| --- | ---: | ---: |
| Apex altitude | 318.9 m | 222.0 m |
| Distance remaining at apex | 3.8 m | 327.7 m |
| Time at apex | 46.2 s | 13.3 s |
| Touchdown time | 69.48 s | 55.00 s |
| Fuel used | 1,827.40 kg | 1,483.88 kg |
| Distance from pad center at touchdown | 0.03 m | 5.65 m |

Both revisions landed on target and reproduced the complete flight from the
command log on all 1,188 inputs in the two maintained full-seed packs. Every
terminal gate opened on the same physics tick as before. Across all 108 level
cases, the corrected controller used less fuel, landed sooner and gained no
altitude once terminal descent exceeded 0.1 m/s. Two full-payload level runs
passed the far pad edge by 1.5 m and 4.4 m before settling. Previously 16
level runs crossed the far edge, including these two by 8.4 m and 11.3 m. The
separate 16-run flat distance check, including the mirrored 800 m route, had zero
far-edge crossings or horizontal reversals.

All 36 full-payload, steep-downhill cases landed with lower fuel and flight
time. Across the full 1,188 inputs, mean fuel use fell from 1,929.23 to
1,650.93 kg and mean flight time from 63.74 to 53.44 s. Two long, full-payload
−15° flights used more fuel (up to 21.06 kg) and one took 0.44 s longer.
On the steep-uphill frontier the largest measured altitude regain after
terminal descent was 0.23 m. The 22 s transfer horizon, coast-to-terminal gate,
terminal mode-release rule and contact recovery continue to use their established
settings. All 108 level flights stayed in the terminal phase after the gate.
The 800 m regression case stayed in one terminal guidance mode. One other
level flight switched modes twice. Across all slopes, 99 flights briefly
returned to a transfer phase after first terminal entry, versus 96 before
the correction. Across the full panel the maximum number of changes between
terminal guidance modes was three, down from four.

Paired full-seed records, input hashes and the flat-distance comparison are
in `outputs/course-planner/deterministic-transfer.imdF6NEC` in the main
checkout. Read `paired-final.json` and `flat-final.json` for the accepted
correction. The separate 297-case smoke suite samples the same route, radius
and vehicle combinations. Median absolute touchdown distance from pad center
increased from 0.14 m to 4.51 m across that suite, and the maximum increased
from 7.40 m to 11.92 m on pads with an 18 m half-width. All 297 still landed
on target and passed the independent replay and integrity audit. Paired
smoke results are in `outputs/course-planner/transfer-default-paired-20261123/comparison`.
The [baseline report](http://starship:8787/reports/4f3048b0126dfe6de4a50942a2317e0925447b31c9722378627f5a30d4c9110b/)
includes the three 800 m flight traces, the paired route matrix and replay records.

### Earlier direct-transfer checkpoint

The July 22, 2026 direct-transfer checkpoint used a fresh cache
with `8` workers and no comparison basis:

- `transfer_route_angle_radius_suite`: `297 / 297` successes, `0` crashes, and
  `0` invalidations across every route angle, radius, payload, and smoke seed;
  wall clock is `49.11s`
- `transfer_route_angle_radius_frontier_full`: `108 / 108` successes and `0`
  invalidations across the full-seed `r+80` partition
- the focused uphill-corridor brake closes the former direct `r+80` failure
  without regressing the wider matrix
- `near_vertical_transfer_route` remains useful as a stress annotation, but it
  no longer describes a failing direct-transfer region

Wall-clock values are local efficiency signals, not deterministic acceptance
thresholds.

Current maintained waypoint checkpoint; nominal full-seed closure was captured
on 2026-07-15 and the all-radius primary packs were recaptured on 2026-07-22:

- `transfer_waypoint_turn_contract_smoke`: `81 / 81` handoff successes; worst
  continuation ratio `0.529`
- `transfer_waypoint_turn_smoke`: `81 / 81` landings. The braking-reserve
  release closes all six former sharp `r+30` half/full post-handoff crashes
  without changing waypoint contracts or transfer-shape metrics.
- `transfer_waypoint_sequence_smoke`: `27 / 27` maintained double-bend landings
- `transfer_waypoint_sequence_contract_smoke`: `27 / 27` complete routes; all
  `54` handoffs pass at window entry and resolve as `contract_pass`
- `transfer_waypoint_turn_contract_route_angle_smoke`: `135 / 135` handoff
  successes, `0` invalidations, and `11.35s` wall clock
- `transfer_waypoint_turn_route_angle_smoke`: `135 / 135` landings, `0`
  invalidations, and `32.20s` wall clock
- `transfer_waypoint_sequence_contract_route_angle_smoke`: `45 / 45` complete
  routes, `0` invalidations, and `3.29s` wall clock
- `transfer_waypoint_sequence_route_angle_smoke`: `45 / 45` landings, `0`
  invalidations, and `10.69s` wall clock
- `transfer_waypoint_turn_contract_route_angle_full`: `540 / 540` handoff
  successes; paired landing is also `540 / 540`
- `transfer_waypoint_sequence_contract_route_angle_full`: `180 / 180` complete
  routes; paired landing is also `180 / 180`
- `transfer_waypoint_turn_contract_route_angle_radius_smoke`: `405 / 405`
  handoff successes across all three radius tiers
- `transfer_waypoint_sequence_contract_route_angle_radius_smoke`: `135 / 135`
  complete routes; paired all-radius landing is also `135 / 135`
- `transfer_waypoint_turn_route_angle_radius_smoke`: `405 / 405` landings with
  `0` invalidations. The former
  `single_gentle_bend_v1/full/r-30/short/seed 02` residual now reaches a
  terminal-recoverable handoff and lands on target.
- The visually pathological but successful
  `single_gentle_bend_v1/half/r-30/short/seed 02` now lands in `33.77s` using
  `1067.88kg` of fuel with `0m` measured low-altitude rebound. Continuous
  closing-speed targeting removes the old bang-bang terminal climb, while an
  explicit vertical-authority tilt cap preserves the existing frontier cases.
- final-waypoint candidate ranking uses only the planned handoff contract and
  terrain-blind terminal dynamics. It prefers states within terminal thrust
  authority, then lower required acceleration, before the existing actuated
  rollout ordering. An unrecoverable final plan created by authority recovery
  retries that search only after regaining control authority and making
  another material reduction in predicted time to the waypoint. Initial and
  intermediate waypoint selection remains unchanged.
- completed waypoint routes retain terminal ownership; direct routes can still
  reacquire source clearance. Reserve-aware zero-throttle admission is scoped
  to waypoint guidance, while an active local corridor forbids a cut for every
  transfer controller.
- `transfer_waypoint_sequence_late_bend_diagnostic`: `27 / 27` landings and
  complete route telemetry; `27 / 54` handoffs enter outside the contract and
  recover before the waypoint plane (archived capture, execution now retired)
- Batch schema `34` separates the immutable planned tangent, first window-entry
  snapshot, final resolution reason, and window duration. It also reports the
  final-handoff required acceleration ratio, recoverable-run count, and
  low-altitude rebound diagnostics. Detailed plots render entry and resolution
  as different events.
- The prior guidance-cleanup capture recorded `271.18us` mean and `719us` p99
  across `1,368,932` updates. In the refreshed former-failure run, sparse final
  recovery retries record `243us` mean and `848us` p99, remaining below the
  maintained `1ms` p99 budget.
- every maintained scenario resolves with `0` invalidations. The fixed
  route-frame geometry is therefore a valid corpus baseline; these outcome
  changes are controller evidence, not hidden waypoint movement.
- `single_dogleg_v1`, its four packs, and the `late_bend_v1` diagnostic pack
  are retired execution paths. Their metadata and captured results remain
  readable history rather than acceptance gates.
- Maintained waypoint geometry now expands across all three route-radius tiers.
  Capture radii scale with route geometry, and double-bend speed caps scale with
  the square root of radius. Resolver tests require paired landing/contract
  parity so radius coverage cannot silently gain asymmetric holes.
- Waypoint source clearance regulates initial vertical speed from planned
  inbound-leg length. This closes the short-radius handoff failures without
  route, profile, payload, seed, terrain, or mission-time branches.
- Terrain-blind waypoint guidance v1 is closed over the preplanned maintained
  corpus, including all-radius landing and contract parity at `405 / 405`.
  Future route quality and terrain clearance belong to waypoint planning.
- Generalized terrain avoidance remains out of scope; waypoint planning still
  owns terrain-valid placement.

The following checkpoints are retained as historical tuning evidence.

Initial `transfer_route_angle_suite` baseline:

- generated at commit `b32eb2f` with `8` workers
- `57 / 99` successes
- `42` crashes
- `0` invalidations
- `4.05s` wall clock
- `33.22s` mean sim time
- `72.33s` max sim time

Route-shape read:

- all downhill and flat cells from `r-80` through `r00` solve across all
  payload tiers
- `empty/r+15` solves
- `half/full r+15` fail after reaching terminal handoff
- `empty/r+30` reaches terminal handoff but fails; `half/full r+30` crash
  before handoff
- `r+45` and `r+60` crash during boost across all payload tiers
- `r+80` reaches terminal handoff but fails across all payload tiers
- all failing route/payload cells failed all three smoke seeds, so the current
  signal is route-shape and payload dependent rather than seed-noise dependent

Handoff read:

- `75 / 99` runs reached terminal handoff
- `24 / 99` runs ended while still in boost

Historical transfer tuning checkpoint:

- generated locally after the source-clearance hold and transfer-scoped terminal
  gate horizon pass with `8` workers
- `transfer_bot_lab_suite`: `45 / 45` successes, `0` invalidations, `60.44s`
  mean sim time, `76.60s` max sim time
- `transfer_route_angle_suite`: `90 / 99` successes, `9` crashes, `0`
  invalidations, `56.24s` mean sim time, `76.60s` max sim time
- latest schema-23 handoff diagnostics report the same outcomes:
  - `transfer_bot_lab_suite`: all `45` runs enter through handoff; `42` use
    `latest_safe` gates and `3` use the narrow pre-target `pending` gate
  - `transfer_route_angle_suite`: `81` handoff entries, `9` direct entries,
    and `9` records without terminal-entry diagnostics; the no-entry records
    are the `r+80` frontier failures
- the overshoot-aware boost pass reduced representative uphill handoff
  projected misses without adding route-specific branches:
  - `full/r+30/seed0`: projected handoff `dx` moved from about `-136m` to
    `-110m`
  - `full/r+45/seed0`: projected handoff `dx` moved from about `-171m` to
    `-86m`
- all `r-80` through `r+60` cells solve across `empty`, `half`, and `full`
- only `r+80` remains failed across all payload tiers. At the nominal `800m`
  radius it is a near-vertical route: about `139m` horizontal for `788m` of
  climb.
- `r+80` should stay in `transfer_route_angle_suite`, but it is classified as
  the scored `near_vertical_transfer_route` frontier. It is waypoint/corridor
  debt, not terminal guidance debt, and it must not be invalidated.

Historical radius-tier expansion checkpoint:

- latest clean-cache refresh was generated from commit `673954f` with `8`
  workers
- `transfer_radius_tier_suite`: `135 / 135` successes, `0` invalidations,
  `59.58s` mean sim time, `79.35s` max sim time
- `transfer_route_angle_radius_suite`: `270 / 297` successes, `27` crashes,
  `0` invalidations, `55.39s` mean sim time, `83.24s` max sim time
- `transfer_radius_tier_suite` keeps the smoke route set fully solved across
  `short`, `nominal`, and `long`, so distance variation alone does not break
  the currently gated transfer slice
- `transfer_route_angle_radius_suite` preserves the known `r+80` frontier
  pattern across all payload and radius tiers: `27` crashes, all annotated as
  `near_vertical_transfer_route`
- the previous non-frontier `full/r-80` short/long radius failures are resolved
  by the focused handoff pass; the wide matrix now has no non-frontier transfer
  failures

Historical full-seed transfer coverage checkpoint:

- generated locally after the full-seed pack split with `8` workers
- `transfer_route_angle_radius_full_solved`: `1080 / 1080` successes, `0`
  invalidations, `59.24s` mean sim time, `83.24s` max sim time
- `transfer_route_angle_radius_frontier_full`: `0 / 108` successes, `108`
  crashes, `0` invalidations, `16.83s` mean sim time, `21.70s` max sim time
- the solved-region full-seed pack covers every non-`r+80` route/radius/payload
  cell and confirms that no smoke-only success is hiding a seed outlier
- the frontier pack keeps the known `r+80` near-vertical route failure visible
  without polluting the solved-region reliability gate

Legacy dogleg waypoint `r+80` checkpoint:

- generated locally after adding `single_dogleg_v1`, `transfer_waypoint_pdg_v1`,
  contract diagnostics, and the first outbound-velocity blend pass with `8`
  workers and `--no-reuse`
- `transfer_waypoint_rpos80_smoke`: `27 / 27` successes, `0` timeouts, `0`
  invalidations, `103.86s` mean sim time, `124.99s` max sim time, `15` spatial
  waypoint misses, `12` outbound-unviable captures, and `0` contract-passing
  handoffs
- `transfer_waypoint_rpos80_full`: `108 / 108` successes, `0` timeouts, `0`
  invalidations, `103.63s` mean sim time, `126.54s` max sim time, `56` spatial
  waypoint misses, `52` outbound-unviable captures, and `0` contract-passing
  handoffs
- `transfer_waypoint_contract_rpos80_smoke`: `0 / 27` contract successes, `0`
  invalidations, `22.37s` mean sim time, `30.72s` max sim time, `15` spatial
  waypoint misses, and `12` outbound-unviable captures
- `transfer_waypoint_contract_rpos80_full`: `0 / 108` contract successes, `0`
  invalidations, `22.31s` mean sim time, `31.19s` max sim time, `56` spatial
  waypoint misses, and `52` outbound-unviable captures
- all waypoint `r+80` payload/radius/seed cases now land, including the
  previous `full/long/r+80` timeout cluster
- remaining debt is pass-through route quality: the controller can still land
  after the dogleg, but it does not yet produce viable waypoint handoffs

Focused `full/r-80` radius triage:

- earlier artifacts were deterministic across smoke seeds because transfer
  seeds did not perturb geometry after route resolution; current transfer seeds
  perturb route radius within the selected radius tier
- all three radius tiers enter direct terminal capture from the source pad; there
  is no boost/cutoff phase for these steep downhill routes
- `short` fails while still near the elevated source pad: final position is about
  `47.6m` from target, vertical speed is about `-6.9 m/s`, and hull clearance
  first goes negative against the source-pad/plateau terrain
- `nominal` succeeds with the same direct-terminal pattern and lands on target
- `long` reaches the target laterally but impacts at about `-14.1 m/s`, so the
  miss is terminal vertical-speed control after a very high direct descent, not
  source-terrain clearance
- focused pack `transfer_rneg80_radius_focus_suite` was added to keep this
  evidence cheap and explicit:
  - baseline before the controller fix: `3 / 9` successes
  - after source-clearance hold only: `6 / 9` successes; all `short` runs solved
  - after the transfer-scoped terminal gate horizon tune: `9 / 9` successes
- the implemented controller slice avoided route-label branching:
  - short-radius source-pad crashes are covered by a route-local source
    clearance hold before direct terminal capture
  - long-radius high direct descents are covered by transfer-scoped terminal
    gate horizon tuning, leaving standalone terminal defaults unchanged

Frozen pathwise boost-scoring diagnostic:

- added gated `transfer_pdg_pathwise` as a Pylander-lite candidate scorer that
  keeps the current Rust candidate grid but scores simulated boost samples
  across the candidate horizon
- the archived compare packs intentionally keep legacy endpoint scoring as
  `baseline` and pathwise scoring as `current`:
  - `transfer_bot_lab_pathwise_compare`
  - `transfer_route_angle_pathwise_compare`
- the first broad check is not promotable:
  - bot-lab compare: both lanes landed `45 / 45`, but pathwise worsened mean
    shape RMSE and full-payload touchdown offset
  - route-angle compare: both lanes landed `90 / 99`, with only the existing
    `r+80` frontier crashes, but pathwise worsened aggregate shape for `empty`
    and `half` and only helped scattered full-payload downhill cells
- keep `transfer_pdg` on endpoint scoring. The pathwise alias is retained only
  to reproduce this result; reopen it only with a new objective and hypothesis
  that address the measured shape regressions

Frozen recoverability boost-scoring diagnostic:

- added gated `transfer_pdg_recoverability` as a safer follow-up to pathwise
  scoring. It preserves the legacy endpoint objective and only uses terminal
  gate recoverability as a weak tie-breaker.
- compare packs:
  - `transfer_bot_lab_recoverability_compare`
  - `transfer_route_angle_recoverability_compare`
- broad check after reducing recoverability to a tie-breaker:
  - bot-lab compare: both lanes landed `45 / 45`; successful-run mean shape
    RMSE was effectively neutral at `93.42m` baseline vs `93.45m` current, and
    mean touchdown offset improved slightly from `0.403m` to `0.400m`
  - route-angle compare: both lanes landed `90 / 99`, with only the existing
    `r+80` frontier crashes; successful-run mean shape RMSE stayed neutral at
    `94.48m` baseline vs `94.60m` current, and mean touchdown offset improved
    slightly from `0.486m` to `0.484m`
- this is retained as a diagnostic, not a promotion candidate. The original
  strong recoverability weighting preserved landings but badly distorted
  uphill shapes, which reinforces that recoverable terminal handoff cannot
  replace the boost shape objective.

## Implementation Boundary

The direct-transfer and waypoint update loop remains in
`pd-control/src/transfer/mod.rs`. Serialized configuration lives in
`transfer/config.rs`; lifecycle state and internal DTOs live in
`transfer/state.rs`; shared ballistic and command-conversion helpers live in
`transfer/math.rs`; and pure waypoint geometry and capture prediction live in
`transfer/waypoint.rs`. Metric and marker assembly lives in
`transfer/telemetry.rs`, maintained endpoint scoring remains in
`transfer/mod.rs`, and controller tests live in `transfer/tests.rs`.
Rejected pathwise/recoverability scorers and their comparison commands are
retired. Historical configuration flags remain readable but enabling either
fails before execution. Normal controller IDs, configuration JSON, telemetry
and phase strings remain unchanged; saved experimental results above remain
historical evidence.

## Deferred Work

- terminal climbing-arrival suite extension
- aggregate handoff quality thresholds in batch summaries
- choose broader planner terrain validation or game-host integration separately;
  the current [Waypoint Planning](waypoint_planning.md) V2 lab path is implemented,
  and the earlier V1 search is retired
