use pd_core::{
    BoundedRunLimitsV1, BoundedRunStopCauseV1, Command, EvaluationGoal, LandingPadSpec,
    MissionOutcome, MissionSpec, PhysicalOutcome, TerrainDefinition, TransferRouteSpec, Vec2,
};
use pd_run::{CaptureModeV1, Episode};

fn idle_source_scenario() -> pd_core::ScenarioSpec {
    let mut scenario: pd_core::ScenarioSpec = serde_json::from_str(include_str!(
        "../../../fixtures/scenarios/flat_terminal_descent.json"
    ))
    .unwrap();
    let source_x_m = -800.0;
    let target_pad_id = "pad_target";
    scenario.id = "flat_transfer_idle_source_800m".to_owned();
    scenario.name = "Idle transfer at the 800 m source pad".to_owned();
    scenario.sim.max_time_s = 90.0;
    scenario.world.terrain = TerrainDefinition::Heightfield {
        points_m: vec![Vec2::new(-1_000.0, 0.0), Vec2::new(200.0, 0.0)],
    };
    scenario.world.landing_pads = vec![
        LandingPadSpec {
            id: "pad_source".to_owned(),
            center_x_m: source_x_m,
            surface_y_m: 0.0,
            width_m: 36.0,
        },
        LandingPadSpec {
            id: target_pad_id.to_owned(),
            center_x_m: 0.0,
            surface_y_m: 0.0,
            width_m: 36.0,
        },
    ];
    scenario.initial_state.position_m = Vec2::new(
        source_x_m,
        scenario.vehicle.geometry.touchdown_base_offset_m,
    );
    scenario.initial_state.velocity_mps = Vec2::new(0.0, 0.0);
    scenario.initial_state.attitude_rad = 0.0;
    scenario.initial_state.angular_rate_radps = 0.0;
    scenario.mission = MissionSpec {
        transfer_route: Some(TransferRouteSpec {
            source_pad_id: "pad_source".to_owned(),
            target_pad_id: target_pad_id.to_owned(),
            route_angle_deg: 0.0,
            route_radius_m: 800.0,
            waypoints: Vec::new(),
        }),
        goal: EvaluationGoal::LandingOnPad {
            target_pad_id: target_pad_id.to_owned(),
        },
    };
    scenario
}

#[test]
fn native_idle_episode_at_800m_source_pad_cannot_score_target_landing() {
    let scenario = idle_source_scenario();
    let end = (scenario.sim.max_time_s * f64::from(scenario.sim.physics_hz)) as u64;
    let limits = BoundedRunLimitsV1 {
        hard_end_physics_step: end,
        command_coverage_end_physics_step: end,
    };
    let mut episode = Episode::reset(
        &scenario,
        "transfer-source-idle-qualification",
        limits,
        CaptureModeV1::Captured,
    )
    .unwrap();

    let initial = episode.observation();
    assert_eq!(initial.physics_step, 0);
    assert_eq!(initial.position_m, Vec2::new(-800.0, 5.0));
    assert_eq!(initial.target_dx_m, 800.0);

    let stopped = episode.step(Command::idle()).unwrap();
    assert_eq!(stopped.physics_steps_advanced, 1);
    assert_eq!(stopped.stop, Some(BoundedRunStopCauseV1::MissionTerminal));
    assert_eq!(stopped.physical_outcome, PhysicalOutcome::LandedOffTarget);
    assert_eq!(stopped.mission_outcome, MissionOutcome::FailedOffTarget);
    assert_eq!(stopped.observation.position_m.x, -800.0);

    let result = episode.finish().unwrap();
    assert_eq!(result.summary.final_state.physics_step, 1);
    assert_eq!(
        result.summary.final_state.physical_outcome,
        PhysicalOutcome::LandedOffTarget
    );
    assert_eq!(
        result.summary.final_state.mission_outcome,
        MissionOutcome::FailedOffTarget
    );
    let capture = result.capture.unwrap();
    assert_eq!(capture.run.actions.len(), 1);
    assert_eq!(capture.run.actions[0].physics_step, 0);
    assert_eq!(capture.run.actions[0].command, Command::idle());
}
