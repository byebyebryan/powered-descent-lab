# Documentation home

Start with the current contracts and workflows. The many protocols and result
files are retained development records, not a list of unfinished prerequisites.
The accepted flight evidence remains the October 5 session/CLI replacement;
later code and documentation housekeeping does not create a new flight capture.

## Daily workflows

| Task | Entry point |
| --- | --- |
| Project overview and quick start | [Root README](../README.md) |
| Build, validate and make safe changes | [Development workflow](development.md) |
| Planner flights, batch evaluation and controller caches | [Evaluation workflow](evaluation.md) |
| Browse, serve, refresh and check saved reports | [Report workflow](reports.md) |
| Refine and inspect saved procedural campaign editions | [Presentation workflow](report_presentations.md) |
| Identify maintained scripts and their side effects | [Tooling inventory](../scripts/README.md) |
| Understand frozen inputs and archived pack metadata | [Fixture ownership](../fixtures/README.md) |
| Generate independent procedural inputs and immutable collections | [Procedural missions](procedural_missions.md) |
| Inspect neutral geometry or configurable V2 proposals | [Geometry contract](procedural_geometry.md), [V2 generation](procedural_generation_v2.md) |
| Declare broad challenging, stress or shift input populations | [V2 challenge/collections](procedural_collections_v2.md) |
| Audit declared procedural coverage without flights | [Native input audit](procedural_input_audit.md) |
| Implement an independent agent and verify its saved commands | [Independent agents](independent_agents.md) |
| Review proposed planner/controller interfaces, harness and qualification work | [Planner and controller design](maneuver_execution_design.md) |
| Inspect primary research, source review and bounded contract validation | [Design review](planner_controller_design_review.md) |
| Define controller characterization and confirmation before RL | [Controller evaluation design](controller_evaluation_design.md) |
| Implement and run an unattended controller characterization pass | [Controller characterization plan](controller_evaluation_implementation_plan.md) |
| Inspect controller coverage, activation value and qualification limits | [Controller characterization results](controller_evaluation_results.md) |
| Review the accepted finite-burn interface and qualified flat timed-entry task | [Poly Landing plan](poly_landing_controller_plan.md) |
| Plan a bounded learned coast-or-ignite policy over the fixed landing controller | [RL coast and ignition plan](rl_coast_ignite_plan.md) |

<a id="current-airborne-rl-checkpoint"></a>

## Current transfer and airborne RL checkpoint

Start a new thread with the [December 7 handoff](learned_guidance_thread_handoff.md#start-a-new-thread-here).
The [October–December retrospective](learned_guidance_retrospective.md) records what PPO,
supervised imitation and native guidance each contributed. The handoff locates the frozen
policies and 40 native transfers, and gives the first decision for the proposed boost comparison. The
[November 26 closeout](learned_guidance_closeout.md) records the earlier
whole-flight checkpoint and the conditions for reopening its PPO experiment.

The [matched terminal handoff results](terminal_handoff_results.md) measure what
scripted and native continuations recover from saved learned arrival states.
The [live terminal handoff](live_terminal_handoff_results.md) follows up on
fresh mixed starts against learned, clock-based, and stock PDG guidance.
The [late coordinated braking experiment](late_terminal_braking_results.md)
tests the final-metre crash pattern on matched retained flights.
The [settled centering follow-up](terminal_settled_centering_results.md)
tests earlier placement corrections on retained and fresh airborne starts.
The [terminal approach target study](terminal_entry_approach_results.md)
tests whether the initial state predicts a useful descent speed with
the same settled terminal controller.
The [crossed terminal approach screen](terminal_entry_crossed_results.md)
tests what the descent-speed choices can achieve across near and far
starts moving toward or away from the pad.
The [descending-away confirmation](terminal_entry_away_confirmation_results.md)
compares the frozen near/far rule and both constants on independent starts.
The [lateral authority screen](terminal_entry_lateral_results.md)
tests a paired horizontal request intervention on apex and
toward-moving descending starts.
The [held-out lateral confirmation](terminal_entry_lateral_confirmation_results.md)
tests the two frozen settings on independent matched starts.
The [learned horizontal request experiment](terminal_entry_lateral_student_results.md)
tests whether a student retains the scripted gains on a separate panel.
The [paired starting-clearance experiment](terminal_entry_lateral_clearance_results.md)
varies height on matched far-descending starts.
The [wide frozen-approach evaluation](terminal_entry_lateral_wide_results.md)
tests fresh flat approach conditions and audits the native fallback separately.

The [whole-flight motion experiment](whole_flight_motion_results.md) established a scripted pilot that flies from pad and airborne starts through touchdown. The [mixed-start PPO comparison](mixed_motion_ppo_results.md) measures how much of that capability one learned policy retained and whether live corrections helped after a forced coast. The [whole-flight imitation follow-up](whole_motion_imitation_results.md) measures lift-off tolerance and shows which training changes restored target landings. The [near-pad training comparison](whole_motion_reflection_results.md) measures placement and qualifies three checkpoints for stochastic flight.

Start with the [learned-guidance research objective](guidance.md#research-objective-for-learned-guidance) and the [physical-target transfer study design](transfer_guidance_generalization_plan.md). In the repaired native study, all nine learned policies landed on all 24 scored flat routes. The [first independent physical-reference fit](physical_reference_development_results.md) landed the registered 800 m development route. The [mixed-elevation comparison](physical_reference_mixed_results.md) found that all nine fits and all three untrained actors qualified on flat, uphill and downhill routes. Short uphill transfers exposed a repeatable precision gap. The [cargo feedback pilot](cargo_transfer_feedback_results.md) replicated a load-dependent choice on uphill routes and exposed two full-cargo level departures that defeated all tested arms.

The [boost velocity experiment](boost_velocity_feasibility.md) found that the useful midflight maneuver changed with the observed climb at the same cargo and geometry. The state-informed rule and its scheduled comparison both landed all 24 fresh cases.

The [boost velocity PPO comparison](boost_velocity_ppo_results.md) trained four planning schedules. All twelve fits landed the 72 held-out missions. Flight time and center error exceeded the registered margins, and releasing late boost control improved all three physical means in a separate paired diagnostic.

All nine strategies landed the same 143/144 fresh starts in the
[airborne selection study](airborne_selection_results.md). The fixed lateral
request saved more fuel and time than the primary PPO. After the
[late steep-undershoot repair](airborne_late_recovery.md), all nine landed
144/144 on the exposed panel. One development flight still timed out after two
deliberate waits. The [flat transfer experiment](flat_transfer_feedback_results.md)
qualified the handoff to repaired Poly. Live and scheduled PPO produced the
same held-out flight commands for all three seeds. Fixed 0.75 matched the
primary live policy on all 12 held-out distances. In the [repaired native transfer
comparison](native_transfer_feedback_results.md), live and scheduled PPO produced
identical actuator commands on all 72 matched seed–distance pairs across two panels.

The [November 21 checkpoint](airborne_rl_checkpoint.md) records the earlier
training runs, six frozen policies and retained reports. The
[research decision](airborne_and_transfer_research.md) and
[selection protocol](airborne_selection_protocol.md) record the rationale and
criteria for the fresh comparison.

## Current controller checkpoint

The [Poly Landing pass](poly_landing_controller_plan.md) is complete. Its timed
adapter preserves all 38 historical finite burns exactly. The checked adapter
lands 600/600 fresh flat, prepared, explicitly timed entries with zero shape
failures; its one-sided 95% lower bound is 99.502%, passing the declared 99%
criterion for that conditional task. The [execution record](poly_landing_execution.md)
links the full HTML tree and retains both source epochs. The subsequent
[coast and ignition study](rl_coast_ignite_execution.md) completes the first
bounded RL/controller hybrid: 589/600 verified fresh target landings versus
446/600 for the validation-selected fixed-delay heuristic, with the burn backend
unchanged. The mission supplies the target-directed arc, prepared attitude and
absolute touchdown time; RL chooses when to ignite. The execution record links
the complete HTML mission tree, paired comparison and retained misses.
The completed results below belong to the standalone terminal PDG backend,
which the existing maneuver interface wraps; they do not measure Poly Landing.

The [completed characterization](controller_evaluation_results.md) verifies
945/945 exact adapter comparisons. Fresh local-reference landing is 598/600,
but the one-sided 95% bound is 98.954%, so the predeclared 99% criterion fails.
Immediate activation lands 61/64 versus a 62/64 hindsight timing-grid union.
The harness is implemented. Whole-mission handoffs remain unqualified; the
later coast study owns its separate conditional RL result. The result and
[execution ledger](controller_evaluation_execution.md)
own the measured controller status.

## Report presentation refinement

The [refinement plan](report_presentation_refinement_plan.md) repairs missing
procedural mission previews and restores direct mission review through
the maintained tree and rich detail templates. Mission structure and previews
lead; outcomes, comparison, coverage and evidence stay accessible. This
is the completed usability pass; its
[run record](report_presentation_refinement_results.md) links the full rendered
edition and desktop/phone browser acceptance. Existing report/navigation/server work remains separately owned.
The owner's follow-up [mission hierarchy correction](report_mission_hierarchy_results.md)
restores mission structure as the primary navigation in report trees and the
report home/library; controller comparisons remain secondary.
The [bounded browsing follow-up](report_bounded_browsing_results.md) replaces
bulk mission expansion with one stratum and twelve occurrences per page,
while retaining full summary counts and viewport preview loading.
The [direction filter correction](report_direction_facets_results.md) merges
left/right missions within each terrain stratum, retaining direction as metadata
and an optional filter rather than a navigation branch.
The [focused browsing refinement](report_mission_browsing_qol_results.md) clarifies
start/resume, separates group and page navigation, and keeps the active hierarchy
beside sticky controls while retaining the full group tree on demand.
The [unified procedural review](report_unified_procedural_results.md) now brings
Layered Perlin and Value noise into one mission tree, keeping backend counts,
rates and provenance separate and preserving cross-family detail navigation.

## Independent approach platform

The [platform restructure plan](platform_restructure_plan.md) and
[review record](platform_restructure_review.md) established the direction:
independent approaches on a shared plant, neutral execution/evaluation/reporting,
and versioned procedural mission generation and collection management.
The implementation is complete and validated; controller tuning remains parked
at the combined-safety checkpoint below. Accepted physical and evidence
contracts remain in force.

The [implementation run record](platform_restructure_results.md) records the
completed migration slices and their preservation checks. The
[execution contract](platform_restructure_execution.md) retains the run scope and
acceptance conditions. [Independent agents](independent_agents.md) and
[procedural missions](procedural_missions.md) provide the runnable new workflow.
The checkpoint example demonstrates integration; the launched learning loop
below now owns training/reward experiments.

## Procedural learning

The owner launched the [procedural learning loop](procedural_learning_plan.md)
on October 10. Complete procedural missions are the primary experiment;
terminal/simple-transfer tasks remain synthetic diagnostics and authored
waypoint/planner probes remain approach-specific. The loop includes native
mission families, common comparisons, actual independent RL training and frozen
checkpoint evaluation. Controller tuning remains parked.
The [completed run record](procedural_learning_results.md) reports nine actual
training allocations, frozen held-out comparison and independent native replay:
each selected PPO seed lands 0/2,048; the reflected incumbent lands 1,973/2,048.
The [next experiment recommendation](procedural_learning_next.md) separates a
physical coverage audit, complete-mission curriculum and control-interface
investigation; it is not another launched allocation.
The October 11 [challenging procedural benchmark plan](procedural_challenge_plan.md)
now owns the mission-platform prerequisite. Its [review and research](procedural_challenge_review.md)
audit 4,048 saved inputs. The owner's coverage review replaces equal category
quotas with broad challenging evaluation, separate stress/shift populations and
joint coverage audits. The [completed execution record](procedural_challenge_execution.md)
tracks the authorized staged mission-platform loop before another flight/learning campaign.
The [20,000-input calibration](procedural_challenge_calibration.md) now records
the V2 distributions, resolution warnings, bounded rich previews and coverage
limits. The [freeze/unchanged-incumbent proposal](procedural_challenge_comparison_plan.md)
defines a separately scoped budget; no new flight or learning allocation occurred.
The subsequent [existing-input controller baseline](procedural_challenge_baseline.md)
now measures the unchanged incumbent on predeclared V2 calibration inputs,
with raw/reflected adapters and separate backend rates. It is development
evidence; fresh-input qualification and stress populations remain separate.
The October 12 [shared preparation plan](controller_rl_preparation_plan.md) and
[source-backed review](controller_rl_preparation_review.md) now define the next
bounded step before independent controller/RL development: fixed task/cohorts,
V2 application interoperability, an integration smoke and a common branch
checkpoint. The owner has launched its default allocation under the
[execution declaration](controller_rl_preparation_execution.md). The
[completed run record](controller_rl_preparation_results.md) and
[branch handoff](controller_rl_development_handoff.md) now bind verified cohorts,
V2 interoperability, rich integration review and two isolated worktrees at
`51c143c`. The subsequent training studies used their own experiment contracts.
The [overnight RL experiment](rl_overnight_experiment_plan.md) compared curriculum and
uniform sampling with direct and velocity control. All 12 fits completed. Zero target
successes on the recurring panels kept the broad validation and stress sets closed.
The [retrospective](learned_guidance_retrospective.md) locates the result alongside the
[archived procedural PPO package](../studies/rl_procedural_ppo/README.md).
[Evaluation](evaluation.md#independent-agents-on-procedural-missions) documents the
common raw and reflected incumbent comparisons.

## Current contracts and ownership

- [Architecture](architecture.md): plant, scenario, controller and persisted
  artifact boundaries.
- [Guidance](guidance.md): terminal, direct-transfer, authored-waypoint and V2
  planning/execution ownership; supported envelope and source layout.
- [Waypoint planning](waypoint_planning.md): current V2 status first, followed
  by explicitly historical V1 and research checkpoints.
- [Terminal suite](terminal_suite.md) and [transfer suite](transfer_suite.md):
  maintained corpus shape, selectors and controller evidence interpretation.
- [Roadmap current status](roadmap.md#11-current-status) and
  [next product decision](roadmap.md#7-recommended-immediate-next-step): closed
  work versus procedural-terrain or host-integration choices.
- [Project direction and scope](project_direction.md): lab/game split and reboot
  rationale.

## Accepted checkpoints and completed housekeeping

- [Session/CLI replacement results](waypoint_v2_session_repair_results.md): the
  accepted native, CLI and repeat checkpoint; 36 core landings, eight separate
  diagnostics and 42 saved-source replays.
- [Common report templates](planner_v2_common_report_templates_results.md):
  shared batch/detail templates and actual handoff visualization.
- [Core-loop cleanup](waypoint_v2_core_cleanup_results.md): completed structural
  work and its preservation gates.
- [Retirement and housekeeping](planner_retirement_cleanup_results.md): sole
  current policy, removed experiments, historical decoding boundaries and final
  cleanup validation. Its [plan](planner_retirement_cleanup_plan.md) is closed.
- [Documentation/repository hygiene review](docs_repo_hygiene_results.md): current
  workflow reconciliation, output-free validation and intentionally preserved
  worktrees/history; reviewed docs/tooling checkpoint, not a new flight capture.

These are measured or completed records, not commands to generate new evidence.
For current developer validation, use the development workflow above.

## Terrain source study

The latest [combined safety and fresh terrain pass](ballistic_combined_validation_results.md)
lands **866/1000 (86.6%)** on the original worlds versus acquisition-only's 863,
and **824/1000 (82.4%)** on fresh seed-disjoint worlds versus 818: three and six
gains respectively, with no losses. Every prior successful flight and all paired
preterminal commands remain exact. All 3,130 attempts, repeats, proof tuples and
independent inventories verify under the [frozen plan](ballistic_combined_validation_plan.md).
Use the combined mode as the opt-in development reference, not default promotion.
The fresh rate is the more useful coverage expectation; 153 of its 176 remaining
stops precede terminal control, including 88 recovery-command failures. That
mechanism investigation is parked while the platform restructure is reviewed;
its original-development-corpus boundary remains recorded in the result. The
three inherited deadline losses remain explicit.

The preceding [independent acquisition and terminal-safety pass](ballistic_acquisition_safety_results.md)
lands **863/1000 (86.3%)** with acquisition-only: 37 gains, three protected
deadline losses and every recipe improved versus 829. Terminal-only lands
**833/1000**, with four gains and no losses. All 2,328 records, exact controls,
repeats, overlaps and independent full inventories verify. The ordinary developer
gate and later-source 44-case exact parity pass; the older published-capture
clearance discrepancy stays explicit. The [frozen pass](ballistic_acquisition_safety_plan.md)
is complete, not promoted. Its separately authorized combination and fresh
validation are completed above. Acquisition-only remains the paired comparator;
existing navigation work and server lifecycle remain unchanged.

The preceding [bounded recovery probe, controls and paired 1k](ballistic_recovery_consistency_results.md)
lands **829/1000 (82.9%)**, versus 797: 33 gains and one loss (138), with every
recipe improving. The 48-case diagnostic probe preserves complete reference
flights; all final records, repeats, focused overlap and rich report data verify.
Recovery commands/goals/guards stay bounded and unchanged in family; earlier
response and common-horizon selection bring 33 more worlds into terminal control.
The ordinary developer gate passes, but a separate exact retained-parity failure
also reproduces on untouched HEAD and remains explicit. The
[bounded pass](ballistic_recovery_consistency_plan.md) is complete, not promoted.

Its destination-acquisition diagnostic and authorized independent changes are
completed above. Mathematical fits are not safe terrain prefixes. 407, 715 and
small resume-churn cases remain separate. Defaults and accepted site are unchanged.

The preceding [phase-transition probe, ablations and paired 1k](ballistic_phase_transition_results.md)
lands **797/1000 (79.7%)**, versus 786: twelve gains and one loss. Every recipe
improves; 407 is the routing regression. All final records, repeats, focused
overlap and rich controller metrics authenticate. Recovery remains the largest
failure group; common-window native queries support an earlier-response experiment,
not a claim that those failures can already land. The
[bounded pass](ballistic_phase_transition_plan.md) is complete, not promoted.

The preceding [finite-correction native probe and paired 1k](ballistic_finite_correction_results.md)
lands **786/1000 (78.6%)**, versus 706: 109 gains, 29 losses, every recipe
improved. The probe confirms that the instantaneous ideal arc can reject a safe
finite acquisition. All final records, repeats and focused overlap verify.
The [bounded pass](ballistic_finite_correction_plan.md) is complete, not promoted.

Its recommended bounded recovery experiment is completed above; the earlier
warning counts were finite diagnostics, not promised landing gains. Pad recentering
and 715's distinct aim-admission boundary remain separate; waypoint-energy ranking
stays deferred. Defaults/site/navigation are unchanged.

The separately authorized [unchanged exit-check 1k](ballistic_exit_diagnostic_results.md)
lands **706/1000 (70.6%)**, versus V13's 639: 78 gains, eleven losses and all four
recipes improved. All 1,005 records, five repeats and 45 panel overlaps verify;
46 of the original 70 exit failures now land. The failed local admission stays
failed; this is a diagnostic, not promotion. The
[ownership/waypoint-energy design](ballistic_correction_ownership_design.md)
preceded the native finite-correction pass above. Its softer waypoint-ranking
proposal is deferred; slower-fit screens are mathematical, not landing proof.
Defaults/site/navigation remain unchanged.

The [isolated V14 mechanics result](ballistic_mechanics_results.md) closes the
[bounded pass](ballistic_mechanics_plan.md): exit consistency is 26/45 versus
25 (three gains, two losses), early piecewise planning is 24/45 and recovery
lead remains 25/45. All 192 native records/repeats prove; separate reader-only
captures repair collector identity recognition without another flight. All
admissions fail, so no combination or new 1k ran. The next question is queued
correction retention and consistent recovery response checks, not more height
or search tuning. Defaults/site/navigation remain unchanged.

The separately authorized [frozen terminal-coordination 1k](ballistic_terminal_coordination_sweep_results.md)
now records **639/1000 (63.9%)**, versus 592: 49 gains and two losses (048/755).
All 1,005 records/repeats verify with no native exceptions or executed crashes.
All four recipes improve, but 335/361 failures stop before terminal entry with
unchanged flights. The [diagnostic contract](ballistic_terminal_coordination_sweep_plan.md)
is closed; the earlier panel gate stays failed. Defaults, accepted site and
root navigation stay unchanged. Inspect the large preterminal cohorts before
another tuning batch; perfect terminal completion alone would reach only 665/1000.

The [terminal coordination result](ballistic_terminal_coordination_results.md)
lands 115/121 selected random worlds versus V12's 75, recovering 41/45 lost-success
cases and all three upright-settlement cases. It loses 048/755, failing the
129-attempt admission; the conditional full sweep did not run. The next question
is lateral capture alongside required lift, not waypoint placement or a longer
deadline. Its [plan](ballistic_terminal_coordination_plan.md) is closed. The full
diagnostic above subsequently ran under separate user authority without tuning;
it does not retroactively pass this panel admission.

The [unchanged-centering full 1k](ballistic_terminal_centering_sweep_results.md)
now records **592/1000 (59.2%)**, versus 562: 75 gains and 45 former landings
not reproduced (33 verified stops and 12 unverified domain errors). The fix lands
75 of the original 102 terminal short-command failures, but all 16 domain errors
stay in the denominator. All 1002 original invocations completed, with 986 full
proof records and no retries. The separate
[initial contract](ballistic_terminal_centering_sweep_plan.md) and
[contained-error continuation](ballistic_terminal_centering_continuation_plan.md)
are closed; the earlier exact-control admission stays failed. Next diagnose
terminal regressions and evidence loss before changing waypoint logic or tuning.
Defaults and accepted site remain unchanged; the older policy-3/cap-24 result
remains stronger at 817/1000. The sealed batch's recorded-only loss headline
omits 12 unverified former wins; use the complete 45-loss comparison above.

The [body-aware terminal centering result](ballistic_terminal_centering_results.md)
lands 142/974 and improves selected preservation from 8/16 to 10/16 without
losing previous-candidate landings. All three direct controls land, but changed
braking commands fail the exact-flight criterion, so the conditional 1k did not
run under that contract. Its [plan](ballistic_terminal_centering_plan.md) is closed
after 25 records; the separately scoped full sweep above uses outcome-based
control preservation without tuning. Defaults and accepted site remain unchanged.

The [focused terminal braking result](ballistic_terminal_braking_results.md)
lands 974 but leaves 142 at a correctly rejected pad-edge body-reserve stop.
All four records verify and repeat exactly. Its
[plan](ballistic_terminal_braking_plan.md) is closed: the preservation gate failed,
so no wider flights ran. The subsequent centering result above addresses that
defect without relaxing reserve or promoting this experimental candidate.

The [completed preservation and 1k validation](ballistic_coast_terminal_validation_results.md)
records 8/16 panel landings without losses versus V9, then **562/1000** versus the
last complete ballistic candidate's 401: 200 gains, 39 losses. All 1023 declared
records verify, with no actual crashes. The coast branch lands eight of nine
selected worlds; 900 exposes later terrain beyond its preview. This is broad
progress across the combined refinements, not an isolated branch effect or
replacement acceptance for policy 3's retained 817/1000. Next review the paired
losses by flight phase and 900's ownership boundary, without more tuning/flights
in this closed pass. Defaults and accepted site remain unchanged.

The [automatic coast-to-terminal result](ballistic_coast_terminal_results.md)
lands 084 with H1 only, without W2 or a saved takeover clock. All 22 fixed
comparisons verify: 4/6 selected random landings versus 3/6, no losses, exact
ordinary flights elsewhere and three exact direct controls. This is a focused
mechanism result, not a new 1k rate. The subsequent validation above completes
full preservation and the paired sweep; defaults and accepted site remain unchanged.
Its [plan](ballistic_coast_terminal_plan.md) is closed.

The [084 coast-through capability probe](ballistic_terminal_coast_results.md)
lands with H1 only by preserving the existing coast and handing to the ordinary
standalone terminal controller at a predeclared checkpoint. Transfer-configured
comparisons remain airborne at the mission budget. All four records verify;
this is a continuation witness, not an automatic H1 selector or a new pass rate.
The automatic result above now tests coast-to-terminal ownership before adding
an unnecessary clearing waypoint. Defaults and accepted site remain unchanged.

The [completed retained landing countdown](ballistic_landing_countdown_results.md)
closes all 48 planned records. The clock is retained correctly, but combined
084/715 still stop and the panel stays at 7/16, with no gained/lost landings.
084 runs out of thrust; 715 releases on tilt after a terminal-speed change.
An initially admissible fallback is not a feasible complete braking profile.
That profile limitation remains measured context; the later coast probe above
tests a separate ownership alternative. Defaults/site remain unchanged.
Its [protocol](ballistic_landing_countdown_plan.md) is closed.

The [completed landing-duration experiment](ballistic_landing_duration_results.md)
opens terminal ownership in 715/084/142, but they stop later during descent.
It gains 268 without lost landings: 7/16 versus the combined V7 panel's 6/16.
All 44 records verify; the allowance is closed and defaults/site are unchanged.
The sampling gap is real, but repeated zero-net-vertical fits waste braking room
in 084/142. The countdown follow-up above does not solve landing; keep 715's
edge issue separate. This is not permission for another campaign or adoption.

The preceding [local waypoint experiment](ballistic_local_waypoint_results.md)
lands 715 with early destination reacquisition alone, before its late second
waypoint. Local height lowers that waypoint but does not land; the combination
also stops later and loses 084/142, falling from 8/16 to 6/16 random landings.
All 65 records verify, with exact direct controls and unchanged defaults/site.
The follow-up above diagnoses the ownership gap and tests it without completing
landing recovery; early-only still needs full preservation before a wider
campaign. This allowance is closed.

The preceding [waypoint-entry experiment](ballistic_waypoint_entry_results.md)
demonstrates lower-effort entry and higher-energy recovery in 349: both land
without an apex constraint. The combined panel remains 8/16 random landings,
with three gains and three losses versus V5 and three exact direct controls.
All 53 planned records verify. This mixed result is not adopted or a new 1k rate;
downstream-state tradeoffs need review before another campaign.

The preceding [ridge-aware waypoint panel](ballistic_ridge_waypoint_results.md)
targets meaningful crests and lands 807 with one H, but loses three prior selected
landings: 8/16 random worlds versus 10/16, with three exact direct controls.
The [pinned pass](ballistic_ridge_waypoint_plan.md) is complete and is not ready
for adoption or a wider campaign. Its pass-through timing/overshoot diagnosis
motivated the subsequent waypoint-entry experiment above.

The preceding opt-in [waypoint-clearance repair](ballistic_waypoint_clearance_results.md)
removes the original proposal-budget stops in 807/928 and adds a landing in 484.
All twelve selected positive controls remain successful; 807/928 still stop later.
Its 21-record mechanism panel is not a new 1k result or accepted planner revision.

The [procedural profile study](terrain_profile_study_results.md) compares 18
Pylander-based and FastNoiseLite profiles, with raw data, shared-scale plots and
repeatability/sampling checks. It is a shape-only checkpoint, not a new flight
capture or planner-coverage claim. Its [runner and frozen contract](../studies/terrain_profiles/README.md)
are explicit opt-in; the flight workspace and accepted report site are unchanged.

The [ridge-slice refinement](terrain_ridge_refinement_results.md) adds twelve
fixed-offset before/after profiles and twelve locally pad-prepared inputs. The
shared ridge motif is reduced and 12/12 native input-only preflights pass; no
procedural flight or landing result is claimed. Its offline galleries remain
separate from the accepted common-template flight report site.

The [random-terrain survey plan](random_terrain_survey_plan.md) freezes 100 fresh
cases with separate preservation controls/repeats and common rich flight reports.
It is exploratory coverage, not a replacement for the accepted 44-case benchmark.
The [completed full-sweep results](random_terrain_full_sweep_results.md) record
100/100 verified random direct landings, three preserved controls (including
one- and three-handoff landings), and five exact non-timing repeats. All random
routes were clear: this remains the separate sanity baseline.
The subsequent [harder-terrain coverage plan](terrain_challenge_plan.md) and
[completed challenge results](terrain_challenge_results.md) retain a separate
24-case calibration and independent 100-case population. The latter has 64
blocked routes, 21 corrected landings and 36/36 clear direct landings, with 43
honest finite stops. This exposes planner coverage limits without changing the
accepted benchmark or rewriting the sanity sweep.
The [intervention-timing comparison](intervention_timing_results.md) retains a
16-case logging-only baseline and timing candidate: three versus six landings,
but a successful control and the existing ridge CLI test regress. The replacement
is not adopted; previous timing is restored and compact query diagnostics remain.
The conditional full recheck was not run. This is development reuse, not a new
held-out estimate.
The subsequent [failure-only fallback](intervention_fallback_results.md) preserves
all 57 prior challenge landings and adds eight, for 65/100 on the unchanged worlds.
Its fresh benchmark passes all 36 core landings; the accepted selector/site remain
unchanged. The current source tries extra timings only after finite primary
search exhaustion, with unchanged guards and actual-handoff replanning.
The completed [handoff braking-room preference](handoff_room_results.md) adds
three landings for 68/100, preserving all 65 previous successes. It changes
only a negative-room winner when an already accepted nonnegative-room alternative
exists. The benchmark and accepted site remain unchanged; this is a cheap
development heuristic, not a landing-feasibility certificate.
The completed [fresh 1,000-case validation](terrain_validation_1k_results.md)
lands 733/1000 unseen worlds, including 346/613 blocked routes; all 387 clear
routes land directly. Its [plan](terrain_validation_1k_plan.md) retains the same
four recipes with 250 worlds each and separate controls/repeats. All 1008
attempts verify without tuning or publication; the previous 100 worlds remain
development evidence, not part of its fresh denominator.
The subsequent [capability diagnostic results](terrain_diagnostics_results.md)
close a [ten-world selection/build plan](terrain_diagnostics_plan.md): six known
finite failures, three corrected-landing comparisons and one direct control,
plus three exact repeats. All 13 attempts reproduce their complete baseline
records except wall timings. These portable frozen missions establish focused
departure/acquisition/progress tests, not new coverage or a planner fix.
The follow-up [correction-cap diagnostic](terrain_cap_probe_results.md), under
its [bounded plan](terrain_cap_probe_plan.md), preserves the complete H6 prefixes:
`030` lands with seven corrections under isolated cap 12; `280` reaches a later
`NoClearing` after eight. Controls/repeats verify. Production remains cap 6;
these paired worlds do not establish a new sweep rate or faulty short-hop logic.
The subsequent [paired 1k cap sweep](terrain_cap_sweep_results.md), under its
[fixed plan](terrain_cap_sweep_plan.md), reruns every original world with cap 24:
748/1000 landings, all 733 previous successes preserved, maximum 13 corrections
and no cap-bound cases. All 1010 attempts verify. The remaining 252 stops are
clearing/nominal exhaustion; production cap 6 is not silently promoted.
The [bounded handoff diagnostic plan](terrain_handoff_probe_plan.md) compares
original, earlier same-maneuver and preselected alternative query states in five
nominal stops, with two controls and two repeats. It tests timing versus selection
versus acquisition, without changing flight behavior or claiming new landings.
Its [completed results](terrain_handoff_probe_results.md) find nominals at all
five earlier states: three clear audits and two terrain-blocked, versus only two
clear max-room alternatives. The [bounded early-exit pass](terrain_early_exit_plan.md)
now has [executed results](terrain_early_exit_results.md): three selected stops
land, two blocked queries preserve their old-flight fallbacks, and the normal
44-case acceptance pack passes. Those selected checks did not establish a new
1k rate. The separately authorized [paired early-exit rerun](terrain_early_exit_sweep_results.md)
now records 817/1000 landings: 69 gained, all 748 previous successes preserved,
and all 387 clear routes unchanged. All 1010 attempts verify; the remaining
148 clearing and 35 nominal stops are finite, not crashes. Its
[fixed plan](terrain_early_exit_sweep_plan.md) leaves production and reports unchanged.
The subsequent [fresh checkpoint and departure probe](terrain_departure_probe_results.md)
records 77/100 new-world landings (35/35 clear, 42/65 blocked), with all controls,
repeats and replays passing. Its fixed lift-then-forward candidate admits no H
on `327/791`; that negative experiment is retained, not adopted. The core edits
were removed and no broader campaign or default promotion followed.
The subsequent [departure clearance design review](terrain_departure_clearance_design.md)
uses the complete 46-world source-bridge failure cohort. Its analytical screen
supports one bounded lift/advance probe, not new flight or landing evidence.
The [implementation and validation plan](terrain_departure_clearance_plan.md)
is reviewed but unexecuted and now parked. The
[planning-cycle review](terrain_planning_cycle_review.md) adds recorded,
state-aware nominal overlays at each actual handoff to the common rich reports,
and identifies later approach/acquisition and unsupported-family mechanisms.
Review of `715` exposes a separate nominal-construction gap: its ballistic coast
can miss the destination while a long powered landing segment finishes the
transfer. The [updated ballistic aim and correction plan](ballistic_aim_correction_plan.md)
selects state-based aiming, waypoint targeting and rechecking during powered
correction, with simple landing safeguards and the full 1k/testing-set regression.
The [bounded construction results](ballistic_feedback_results.md) now record an
opt-in candidate: verified neutral correction from exact `715` H1, direct flat
and uphill landings without cutaways, and two executed H in original `715`.
Waypoint coverage remains insufficient; the full paired campaign and default
promotion are deferred. This does not replace the retained 817/1000 checkpoint.
The subsequent [unchanged-candidate 1k diagnostic](ballistic_feedback_sweep_results.md)
records 360/1000 landings, including 125 waypoint landings; the 640 other outcomes
are finite flying stops, not crashes. It provides broad failure groups and a
common-template local batch index, not acceptance or default promotion.
The subsequent [bounded replan pass](ballistic_replan_results.md) lands 385/1000:
all 360 original candidate successes preserved, 25 gained, and no physical crashes.
It adds active-waypoint replacement and same-goal reacquisition with explicit
report provenance. Short-command-triggered recovery remains unproven; the broader
candidate acceptance campaign is still deferred.
The subsequent [terrain-aware correction pass](ballistic_terrain_correction_results.md)
keeps goals during immediate clearance recovery and lands 401/1000: 16 gains,
all 385 earlier successes exactly preserved. It is opt-in and unaccepted; the
original-source sweep, collection recovery and reader-only repair are explicit.
The [original stopped results and diagnosis](random_terrain_survey_results.md) record three
verified random direct landings and an initial replay-envelope roundoff failure;
96 random cases were unattempted in that retained original capture. No
arbitrary-terrain reliability claim is made.
The [numerical fix and recheck plan](random_terrain_survey_recheck_plan.md)
keep the same 100 inputs and 108-attempt ceiling. The [recheck results](random_terrain_survey_recheck_results.md)
stop at the first preservation control: its flight/proofs pass, but one clearance
scalar differs by 8.88e-16 m. No random flight was launched in the recheck.
The subsequent [comparison-aware results](random_terrain_survey_comparison_results.md)
accept the direct control but stop at the corrected control's diagnostic-derived
proposal hash. Its maneuver/flight/proofs are unchanged; the comparator needs
selected-trajectory/hash-binding coverage, supplied by the subsequent full sweep.
The [full-sweep continuation](random_terrain_full_sweep_plan.md) supersedes the
earlier stop-on-first-error/no-retry execution policy: repair routine defects,
retain every source-frozen attempt and complete the unchanged full population.

## Research and history

[Development history and archive](history.md) groups the earlier trajectory,
V1, V2, alternative-planner and presentation records. It preserves their
original filenames, dated results and local evidence links. Restored links for
retired sources point to archival revisions, not live implementations. [Progress](progress.md)
is append-only checkpoint history; [early design](early_design.md) is exploratory.

## Reading evidence correctly

- A planning stop or successful collection exit is not a landing. Keep planning,
  physical outcome, mission outcome, integrity and replay evidence separate.
- Do not combine the 36 core planner cases with the eight diagnostics, or mix
  planner denominators with terminal/transfer controller matrices.
- `outputs/` contains local generated artifacts, not files supplied by Git.
  Missing local captures do not justify inventing results or deleting history.
- A cleanup check can preserve an accepted capture without making that capture
  evidence from the newer source. Per-tick host integration and arbitrary-terrain
  reliability are not established by the current lab checkpoint.


## Poly recovery timing and horizontal braking

The [completed bounded study](poly_braking_shape_results.md) verifies a shorter
landing burn and improves timing on three recovered original conditions. All
44 retained directional landings remain; the tested horizontal-bias menu adds
no value and its prospective learning gate fails. The result links the full
HTML comparison and preserves the [frozen protocol](poly_braking_shape_plan.md).
