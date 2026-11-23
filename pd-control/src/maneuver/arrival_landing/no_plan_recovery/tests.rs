use super::*;
use pd_core::Vec2;

fn scenario(x: f64, y: f64, vx: f64, vy: f64) -> ScenarioSpec {
    let mut s: ScenarioSpec = serde_json::from_str(include_str!(
        "../../../../../fixtures/scenarios/flat_terminal_descent.json"
    ))
    .unwrap();
    s.sim.max_time_s = 90.0;
    s.initial_state.position_m = Vec2::new(x, y);
    s.initial_state.velocity_mps = Vec2::new(vx, vy);
    s.initial_state.attitude_rad = s.initial_state.velocity_mps.retrograde_attitude_rad();
    s.initial_state.angular_rate_radps = 0.0;
    s
}

fn candidate(coast_ticks: u64, duration_ticks: u64) -> LandingCandidateV3 {
    LandingCandidateV3 {
        coast_ticks,
        duration_ticks,
        vertical_shape_mps2: None,
        horizontal_braking_bias: 0.0,
    }
}

fn controller(
    s: &ScenarioSpec,
    grid: Vec<LandingCandidateV3>,
    tick: u64,
) -> ArrivalLandingController {
    let mut c = ArrivalLandingController::with_explicit_candidates_from_tick(
        s,
        ArrivalLandingProgram {
            arrival: None,
            land: true,
        },
        grid,
        tick,
        false,
    )
    .unwrap();
    c.enable_no_plan_recovery().unwrap();
    c
}

// The same 198 declared timing pairs used by the direct Poly case. The tests
// require no saved captures, policy weights or generated files.
fn full_bank() -> Vec<LandingCandidateV3> {
    let mut pairs = std::collections::BTreeSet::new();
    for c in [0, 60, 120, 240, 360, 480, 600, 720, 840, 960, 1080, 1200] {
        for d in [6, 8, 10, 12, 14, 16, 18, 20, 24, 30, 36] {
            pairs.insert((c, d * 120));
        }
    }
    for c in [60, 90, 120, 180, 240, 360] {
        for d in [
            6, 8, 10, 12, 14, 16, 18, 20, 24, 30, 36, 42, 48, 54, 60, 66, 72, 80, 89,
        ] {
            if c + d * 120 + 4 <= 10800 {
                pairs.insert((c, d * 120));
            }
        }
    }
    pairs.into_iter().map(|(c, d)| candidate(c, d)).collect()
}

#[test]
fn both_signed_empty_banks_recover_and_match_live_reselection_and_contact() {
    let cases = [
        (
            833.613509716378,
            579.9922047504928,
            -139.63199362515144,
            -42.50178942349363,
            60,
        ),
        (
            -885.9248707642129,
            599.3193024908611,
            146.28521711181787,
            -35.807023700250085,
            120,
        ),
    ];
    for (x, y, vx, vy, expected_prefix) in cases {
        let s = scenario(x, y, vx, vy);
        let ctx = RunContext::from_scenario(&s).unwrap();
        let mut live = SimulationState::new(&ctx).unwrap();
        let mut c = controller(&s, full_bank(), 0);
        let initial = live.build_observation(&ctx);
        let expected_sign = -vx.signum();
        let mut previous_work = 0;
        loop {
            let o = live.build_observation(&ctx);
            let remaining_work = 3_000_000 - o.physics_step - c.work_steps() - 2;
            let frame = c.frame(&o, remaining_work).unwrap();
            assert!(c.work_steps() >= previous_work);
            previous_work = c.work_steps();
            let feedback = c.selection.no_plan_recovery.as_ref().unwrap();
            assert_eq!(
                feedback.initial_no_plan.selection_observation.as_ref(),
                Some(&initial)
            );
            assert!(feedback.initial_no_plan.no_plan);
            assert_eq!(feedback.initial_no_plan.candidates.len(), 198);
            assert_eq!(
                feedback.mode,
                RecoveryMode::HorizontalBrake,
                "{:?}",
                feedback.prefix_attempts
            );
            assert_eq!(feedback.prefix_ticks, Some(expected_prefix));
            if o.physics_step < expected_prefix {
                assert_eq!(frame.phase.as_deref(), Some("no_plan_horizontal_brake"));
                assert_eq!(frame.command.throttle_frac, 1.0);
                assert_eq!(
                    frame.command.target_attitude_rad,
                    expected_sign * std::f64::consts::FRAC_PI_2
                );
            }
            if o.physics_step == expected_prefix {
                assert_eq!(feedback.retry_outcome, Some(RetryOutcome::VerifiedLanding));
                assert_eq!(feedback.handoff_observation.as_ref(), Some(&o));
                let forecast = feedback.prefix_attempts.last().unwrap();
                assert_eq!(forecast.forecast_handoff.as_ref(), Some(&o));
                assert_eq!(
                    forecast.chosen_candidate_index,
                    c.selection.chosen_candidate_index
                );
                assert_eq!(c.selection.selection_observation.as_ref(), Some(&o));
                assert_eq!(c.selection.candidates.len(), 198);
            }
            live.set_command(frame.command);
            let mut contact = ContactClassification::None;
            for _ in 0..2 {
                contact = live.step_physics_and_classify_contact(&ctx);
                if contact != ContactClassification::None {
                    break;
                }
            }
            if contact != ContactClassification::None {
                assert_eq!(
                    contact,
                    ContactClassification::StableTouchdown { on_target: true }
                );
                let choice = &c.selection.candidates[c.selection.chosen_candidate_index.unwrap()];
                assert_eq!(live.physics_step, choice["contact_tick"].as_u64().unwrap());
                assert_eq!(live.fuel_kg, choice["remaining_fuel_kg"].as_f64().unwrap());
                break;
            }
            assert!(live.physics_step < c.deadline);
        }
    }
}

#[test]
fn narrow_budget_preserves_live_arrest_and_hold_through_deadline() {
    let s = scenario(-300.0, 400.0, 20.0, -22.0);
    let ctx = RunContext::from_scenario(&s).unwrap();
    let mut live = SimulationState::new(&ctx).unwrap();
    let mut c = controller(&s, vec![candidate(60, 4)], 0);
    let limit = c.deadline + 100;
    while live.physics_step < c.deadline {
        let o = live.build_observation(&ctx);
        let frame = c
            .frame(&o, limit - o.physics_step - c.work_steps() - 2)
            .unwrap();
        assert_eq!(frame.command.target_attitude_rad, 0.0);
        assert!(frame.command.throttle_frac > 0.0);
        assert!(c.work_steps() + live.physics_step + 2 <= limit);
        live.set_command(frame.command);
        for _ in 0..2 {
            assert_eq!(
                live.step_physics_and_classify_contact(&ctx),
                ContactClassification::None
            );
        }
    }
    let recovery = c.selection.no_plan_recovery.as_ref().unwrap();
    assert_eq!(recovery.mode, RecoveryMode::VerticalArrest);
    assert_eq!(
        recovery.prefix_attempts.last().unwrap().outcome,
        PrefixOutcome::ForecastBudget
    );
    assert_eq!(recovery.retry_outcome, Some(RetryOutcome::ForecastBudget));
    assert!(recovery.vertical_hold && c.selection.no_plan);
    assert!(!recovery.drift_brake_hold);
    assert!(recovery.drift_hold_forecast_steps.is_none());
    assert!(c.selection.chosen_candidate_index.is_none());
    assert!(live.fuel_kg < s.vehicle.initial_fuel_kg);
    assert!(live.velocity_mps.y.abs() < 0.05);
    assert!(
        (live.position_m.y - recovery.handoff_observation.as_ref().unwrap().position_m.y).abs()
            < 0.05
    );
}

#[test]
fn vertical_protection_cannot_rescue_an_imminent_contact_and_does_not_claim_a_pad_plan() {
    let s = scenario(25.0, 11.0, 14.0, -60.0);
    let ctx = RunContext::from_scenario(&s).unwrap();
    let mut live = SimulationState::new(&ctx).unwrap();
    let mut c = controller(&s, vec![candidate(60, 4)], 0);
    loop {
        let frame = c.frame(&live.build_observation(&ctx), 100_000).unwrap();
        assert_eq!(frame.phase.as_deref(), Some("no_plan_vertical_arrest"));
        assert_eq!(frame.command.throttle_frac, 1.0);
        live.set_command(frame.command);
        for _ in 0..2 {
            if live.step_physics_and_classify_contact(&ctx) != ContactClassification::None {
                assert_eq!(
                    live.contact_diagnostics(&ctx).classification,
                    ContactClassification::Crash
                );
                assert!(c.selection.no_plan);
                assert!(
                    c.selection
                        .no_plan_recovery
                        .as_ref()
                        .unwrap()
                        .handoff_observation
                        .is_none()
                );
                return;
            }
        }
        assert!(live.physics_step < 60);
    }
}

#[test]
fn unsupported_terrain_and_partial_initial_search_do_not_activate_recovery() {
    let mut s = scenario(-300.0, 400.0, 20.0, -22.0);
    let ctx = RunContext::from_scenario(&s).unwrap();
    let o = SimulationState::new(&ctx).unwrap().build_observation(&ctx);
    let grid = vec![candidate(60, 4)];
    let mut c = controller(&s, grid.clone(), 0);
    assert!(c.frame(&o, 1).unwrap_err().contains("resource limit"));
    assert_eq!(c.selection.explicit_selection_complete, Some(false));
    assert!(c.selection.no_plan_recovery.is_none());
    assert!(c.enable_no_plan_recovery().is_err());
    let pd_core::TerrainDefinition::Heightfield { points_m } = &mut s.world.terrain;
    points_m[0].y = 4.0;
    let mut c = ArrivalLandingController::with_explicit_candidates_from_tick(
        &s,
        ArrivalLandingProgram {
            arrival: None,
            land: true,
        },
        grid,
        0,
        false,
    )
    .unwrap();
    assert!(
        c.enable_no_plan_recovery()
            .unwrap_err()
            .contains("flat terrain")
    );
}

#[test]
fn successful_first_bank_keeps_legacy_frames_feedback_and_work_on_a_retained_clock() {
    let s = scenario(0.0, 800.0, 0.0, -30.0);
    let ctx = RunContext::from_scenario(&s).unwrap();
    let mut live = SimulationState::new(&ctx).unwrap();
    for _ in 0..120 {
        live.step_physics_and_classify_contact(&ctx);
    }
    let grid = vec![candidate(90, 5_760)];
    let mut enabled = controller(&s, grid.clone(), live.physics_step);
    let mut legacy = ArrivalLandingController::with_explicit_candidates_from_tick(
        &s,
        ArrivalLandingProgram {
            arrival: None,
            land: true,
        },
        grid,
        live.physics_step,
        false,
    )
    .unwrap();
    loop {
        let o = live.build_observation(&ctx);
        let frame = enabled.frame(&o, 1_000_000).unwrap();
        assert_eq!(frame, legacy.frame(&o, 1_000_000).unwrap());
        assert_eq!(enabled.work_steps(), legacy.work_steps());
        assert!(enabled.selection.no_plan_recovery.is_none());
        live.set_command(frame.command);
        for _ in 0..2 {
            let contact = live.step_physics_and_classify_contact(&ctx);
            if contact != ContactClassification::None {
                assert_eq!(
                    contact,
                    ContactClassification::StableTouchdown { on_target: true }
                );
                let unchanged = serde_json::to_value(&legacy.selection).unwrap();
                assert!(unchanged.get("no_plan_recovery").is_none());
                assert_eq!(serde_json::to_value(&enabled.selection).unwrap(), unchanged);
                return;
            }
        }
        assert!(live.physics_step < enabled.deadline);
    }
}

#[test]
fn arrested_initial_no_plan_holds_without_a_redundant_retry() {
    let mut s = scenario(0.0, 200.0, 0.0, 0.0);
    s.initial_state.attitude_rad = 0.0;
    let ctx = RunContext::from_scenario(&s).unwrap();
    let live = SimulationState::new(&ctx).unwrap();
    let mut c = controller(&s, vec![candidate(60, 4)], 0);
    let f = c.frame(&live.build_observation(&ctx), 3_000_000).unwrap();
    assert_eq!(f.phase.as_deref(), Some("no_plan_vertical_hold"));
    let feedback = c.selection.no_plan_recovery.as_ref().unwrap();
    assert!(feedback.vertical_hold);
    assert!(feedback.handoff_observation.is_none() && feedback.retry_outcome.is_none());
    assert_eq!(c.work_steps(), feedback.initial_no_plan.forecast_steps);
}

#[test]
fn failed_arrest_retry_brakes_from_the_live_state_and_returns_to_the_pad() {
    // Reproduce the late faster-steep approach and its reflection without the
    // saved campaign. Coast to the same absolute 4.5 s controller handoff.
    const HANDOFF: u64 = 540;
    const ARREST: u64 = 1356;
    const BRAKE_END: u64 = ARREST + 180;
    const WORK_LIMIT: u64 = 24_000_000;
    for direction in [-1.0, 1.0] {
        let mut s = scenario(
            direction * -1806.5752884244796,
            644.1028570392211,
            direction * 196.3672884054969,
            -5.992590031977919,
        );
        s.initial_state.attitude_rad = direction * -1.5402885430677806;
        s.sim.sample_hz = Some(120);
        s.world.terrain = pd_core::TerrainDefinition::Heightfield {
            points_m: vec![Vec2::new(-4000.0, 0.0), Vec2::new(4000.0, 0.0)],
        };
        let ctx = RunContext::from_scenario(&s).unwrap();
        let mut live = SimulationState::new(&ctx).unwrap();
        live.set_command(Command {
            throttle_frac: 0.0,
            target_attitude_rad: s.initial_state.attitude_rad,
        });
        for _ in 0..HANDOFF {
            assert_eq!(
                live.step_physics_and_classify_contact(&ctx),
                ContactClassification::None
            );
        }
        let mut c = controller(&s, full_bank(), HANDOFF);
        let mut visited_arrest = false;
        let mut visited_handoff = false;
        let end = loop {
            let o = live.build_observation(&ctx);
            let frame = c
                .frame(&o, WORK_LIMIT - o.physics_step - c.work_steps() - 2)
                .unwrap();
            let feedback = c.selection.no_plan_recovery.as_ref().unwrap();
            assert_eq!(feedback.mode, RecoveryMode::VerticalArrest);
            assert!(
                !feedback.vertical_hold,
                "direction {direction} at tick {}, retry {:?}, post {:?}",
                o.physics_step, feedback.retry_outcome, feedback.post_arrest_brake
            );
            if o.physics_step < ARREST {
                assert_eq!(frame.phase.as_deref(), Some("no_plan_vertical_arrest"));
                assert!(feedback.post_arrest_brake.is_none());
            }
            if o.physics_step == ARREST {
                visited_arrest = true;
                assert_eq!(feedback.handoff_observation.as_ref(), Some(&o));
                assert_eq!(feedback.retry_outcome, Some(RetryOutcome::NoPlan));
                let post = feedback.post_arrest_brake.as_ref().unwrap();
                assert_eq!(post.prefix_ticks, Some(180));
                assert_eq!(post.prefix_attempts.len(), 3);
                assert!(post.handoff_observation.is_none());
            }
            if (ARREST..BRAKE_END).contains(&o.physics_step) {
                assert_eq!(frame.phase.as_deref(), Some("no_plan_horizontal_brake"));
                assert_eq!(
                    frame.command.target_attitude_rad,
                    -direction * std::f64::consts::FRAC_PI_2
                );
                assert_eq!(frame.command.throttle_frac, 1.0);
            }
            if o.physics_step == BRAKE_END {
                visited_handoff = true;
                let post = feedback.post_arrest_brake.as_ref().unwrap();
                let preview = post.prefix_attempts.last().unwrap();
                assert_eq!(post.retry_outcome, Some(RetryOutcome::VerifiedLanding));
                assert_eq!(post.handoff_observation.as_ref(), Some(&o));
                assert_eq!(preview.forecast_handoff.as_ref(), Some(&o));
                assert_eq!(
                    preview.chosen_candidate_index,
                    c.selection.chosen_candidate_index
                );
                assert_eq!(c.selection.selection_observation.as_ref(), Some(&o));
            }
            live.set_command(frame.command);
            let mut contact = ContactClassification::None;
            for _ in 0..2 {
                contact = live.step_physics_and_classify_contact(&ctx);
                if contact != ContactClassification::None {
                    break;
                }
            }
            if contact != ContactClassification::None {
                break contact;
            }
            assert!(live.physics_step < c.deadline);
        };
        assert!(visited_arrest && visited_handoff);
        assert_eq!(
            end,
            ContactClassification::StableTouchdown { on_target: true }
        );
        let choice = &c.selection.candidates[c.selection.chosen_candidate_index.unwrap()];
        assert_eq!(live.physics_step, choice["contact_tick"].as_u64().unwrap());
        assert_eq!(live.fuel_kg, choice["remaining_fuel_kg"].as_f64().unwrap());
        assert!(live.physics_step + c.work_steps() <= WORK_LIMIT);
    }
}

#[test]
fn late_steep_undershoot_21_and_its_reflection_land_from_tick_300() {
    const HANDOFF: u64 = 300;
    const WORK_LIMIT: u64 = 24_000_000;

    // These are the source-controlled fields of heldout-steep-undershoot-21;
    // the test has no runtime dependency on its saved campaign artifacts.
    for direction in [-1.0, 1.0] {
        let mut s = scenario(
            direction * -1013.0128126379523,
            522.2197426542438,
            direction * 147.11977350546675,
            -48.374807386839024,
        );
        s.initial_state.attitude_rad = direction * -1.25312010618505;
        s.sim.sample_hz = Some(120);
        s.seed = 11_736_309;
        s.world.terrain = pd_core::TerrainDefinition::Heightfield {
            points_m: vec![Vec2::new(-4000.0, 0.0), Vec2::new(4000.0, 0.0)],
        };

        let ctx = RunContext::from_scenario(&s).unwrap();
        let mut live = SimulationState::new(&ctx).unwrap();
        live.set_command(Command {
            throttle_frac: 0.0,
            target_attitude_rad: s.initial_state.attitude_rad,
        });
        for _ in 0..HANDOFF {
            assert_eq!(
                live.step_physics_and_classify_contact(&ctx),
                ContactClassification::None
            );
        }

        // This is the original-clock late exposure. The pre-repair direct
        // capture timed out at tick 10800 after passing the pad by 11.5 km.
        assert_eq!(live.physics_step, HANDOFF);
        let initial = live.build_observation(&ctx);
        assert!((initial.position_m.x - direction * -645.2133788742904).abs() < 1e-9);
        assert!((initial.position_m.y - 370.52428668714634).abs() < 1e-9);
        assert!((initial.velocity_mps.y + 72.89980738683889).abs() < 1e-9);

        let mut c = controller(&s, full_bank(), HANDOFF);
        let mut support_start = None;
        let mut support_handoff_checked = false;
        let contact = loop {
            let o = live.build_observation(&ctx);
            let remaining_work = WORK_LIMIT - o.physics_step - c.work_steps() - 2;
            let frame = c.frame(&o, remaining_work).unwrap();
            assert!(
                o.physics_step + c.work_steps() + 2 <= WORK_LIMIT,
                "direction {direction} exceeded native work bound at tick {}",
                o.physics_step
            );

            let feedback = c.selection.no_plan_recovery.as_ref().unwrap();
            assert_eq!(
                feedback.initial_no_plan.selection_observation.as_ref(),
                Some(&initial)
            );
            assert!(feedback.initial_no_plan.no_plan);
            assert_eq!(feedback.initial_no_plan.candidates.len(), 198);
            assert_eq!(feedback.mode, RecoveryMode::VerticalArrest);
            assert!(!feedback.vertical_hold);

            if frame.phase.as_deref() == Some("no_plan_supported_brake") {
                let post = feedback.post_arrest_brake.as_ref().unwrap();
                assert_eq!(post.prefix_ticks, Some(120));
                assert_eq!(post.supported_attempts.len(), 2);
                assert_eq!(post.supported_attempts[0].duration_ticks, 60);
                assert_ne!(
                    post.supported_attempts[0].outcome,
                    PrefixOutcome::VerifiedLanding
                );
                let selected = post.supported_attempts.last().unwrap();
                assert_eq!(selected.duration_ticks, 120);
                assert_eq!(selected.outcome, PrefixOutcome::VerifiedLanding);
                assert_eq!(
                    frame.command.target_attitude_rad,
                    -direction * std::f64::consts::FRAC_PI_4
                );
                assert_eq!(frame.command.throttle_frac, 1.0);
                support_start.get_or_insert(o.physics_step);
            }

            if let Some(start) = support_start {
                let end = start + 120;
                if (start..end).contains(&o.physics_step) {
                    assert_eq!(frame.phase.as_deref(), Some("no_plan_supported_brake"));
                }
                if o.physics_step == end {
                    let post = feedback.post_arrest_brake.as_ref().unwrap();
                    let selected = post.supported_attempts.last().unwrap();
                    assert_eq!(post.retry_outcome, Some(RetryOutcome::VerifiedLanding));
                    assert_eq!(post.handoff_observation.as_ref(), Some(&o));
                    assert_eq!(selected.forecast_handoff.as_ref(), Some(&o));
                    assert_eq!(
                        selected.chosen_candidate_index,
                        c.selection.chosen_candidate_index
                    );
                    assert_eq!(c.selection.selection_observation.as_ref(), Some(&o));
                    assert_eq!(c.selection.candidates.len(), 198);
                    support_handoff_checked = true;
                }
            }

            live.set_command(frame.command);
            let mut contact = ContactClassification::None;
            for _ in 0..2 {
                contact = live.step_physics_and_classify_contact(&ctx);
                if contact != ContactClassification::None {
                    break;
                }
            }
            if contact != ContactClassification::None {
                break contact;
            }
            assert!(
                live.physics_step < c.deadline,
                "direction {direction} reached native horizon at tick {} without touchdown; x={} m, pad center={} m",
                live.physics_step,
                live.position_m.x,
                ctx.target_pad.center_x_m
            );
        };

        assert!(support_start.is_some() && support_handoff_checked);
        assert!(live.physics_step <= c.deadline);
        assert_eq!(
            contact,
            ContactClassification::StableTouchdown { on_target: true }
        );
        assert!(
            (live.position_m.x - ctx.target_pad.center_x_m).abs() <= ctx.target_pad.width_m / 2.0
        );
        let choice = &c.selection.candidates[c.selection.chosen_candidate_index.unwrap()];
        assert_eq!(live.physics_step, choice["contact_tick"].as_u64().unwrap());
        assert_eq!(live.fuel_kg, choice["remaining_fuel_kg"].as_f64().unwrap());
        assert!(live.physics_step + c.work_steps() <= WORK_LIMIT);
    }
}

#[test]
fn failed_post_arrest_search_keeps_protection_without_repeated_search() {
    let s = scenario(-300.0, 400.0, 20.0, -22.0);
    let ctx = RunContext::from_scenario(&s).unwrap();
    let mut live = SimulationState::new(&ctx).unwrap();
    let mut c = controller(&s, vec![candidate(60, 4)], 0);
    let mut hold_work = None;
    let mut hold_forecast_steps: Option<u64> = None;
    let mut drift_hold_seen = false;
    while live.physics_step < c.deadline {
        let o = live.build_observation(&ctx);
        let frame = c.frame(&o, 3_000_000).unwrap();
        if frame.phase.as_deref() == Some("no_plan_drift_brake_hold") {
            drift_hold_seen = true;
            assert_eq!(c.work_steps(), *hold_work.get_or_insert(c.work_steps()));
            let recovery = c.selection.no_plan_recovery.as_ref().unwrap();
            assert!(recovery.drift_brake_hold);
            assert!(!recovery.vertical_hold);
            let forecast_steps = recovery.drift_hold_forecast_steps.unwrap();
            assert_eq!(
                forecast_steps,
                c.deadline - recovery.handoff_observation.as_ref().unwrap().physics_step
            );
            assert_eq!(
                forecast_steps,
                *hold_forecast_steps.get_or_insert(forecast_steps)
            );
        }
        if frame.phase.as_deref() == Some("no_plan_vertical_hold") {
            panic!("sufficient-budget infeasible bank unexpectedly used upright hold");
        }
        live.set_command(frame.command);
        for _ in 0..2 {
            assert_eq!(
                live.step_physics_and_classify_contact(&ctx),
                ContactClassification::None
            );
        }
    }
    let feedback = c.selection.no_plan_recovery.as_ref().unwrap();
    assert!(drift_hold_seen && hold_work.is_some());
    assert!(feedback.drift_brake_hold && !feedback.vertical_hold && c.selection.no_plan);
    assert_eq!(feedback.drift_hold_forecast_steps, hold_forecast_steps);
    assert_eq!(live.physics_step, c.deadline);
    assert!(live.velocity_mps.x.abs() <= 1.0);
    assert!((live.position_m.x - s.initial_state.position_m.x).abs() < 300.0);
    assert!(c.selection.chosen_candidate_index.is_none());
    assert_eq!(feedback.retry_outcome, Some(RetryOutcome::NoPlan));
    let post = feedback.post_arrest_brake.as_ref().unwrap();
    assert!(!post.prefix_attempts.is_empty() && post.prefix_attempts.len() <= BRAKE_TICKS.len());
    assert!(post.prefix_ticks.is_none() && post.retry_outcome.is_none());
}
