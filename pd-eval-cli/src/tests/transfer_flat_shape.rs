use pd_control::{ControllerUpdateRecord, TelemetryValue, metric, run_controller_spec};
use pd_core::{MissionOutcome, PhysicalOutcome, RunContext, replay_simulation};
use std::path::PathBuf;

fn float(update: &ControllerUpdateRecord, key: &str) -> f64 {
    match update.frame.metrics.get(key) {
        Some(TelemetryValue::Float(value)) => *value,
        other => panic!("expected float metric {key}, got {other:?}"),
    }
}

fn text<'a>(update: &'a ControllerUpdateRecord, key: &str) -> &'a str {
    match update.frame.metrics.get(key) {
        Some(TelemetryValue::Text(value)) => value,
        other => panic!("expected text metric {key}, got {other:?}"),
    }
}

#[test]
fn ordinary_flat_800m_transfer_has_room_after_apex_and_replays() {
    let packs = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../fixtures/packs");
    let pack = crate::load_pack(&packs.join("transfer_radius_tier_suite.json")).unwrap();
    let resolved = crate::resolve_pack_runs(&pack, &packs)
        .unwrap()
        .into_iter()
        .find(|run| {
            let d = &run.descriptor;
            d.controller_id == "transfer_pdg_v1"
                && d.selector.route_angle == "r00"
                && d.selector.radius_tier == "nominal"
                && d.selector.vehicle_variant == "empty"
                && d.resolved_seed == 0
        })
        .expect("canonical pack contains flat nominal empty seed 0");
    let mut scenario = resolved.scenario;
    // Capture the edge crossing at the native physics rate; sampling does not
    // change controller cadence or the flight itself.
    scenario.sim.sample_hz = Some(scenario.sim.physics_hz);
    let ctx = RunContext::from_scenario(&scenario).unwrap();
    let artifacts = run_controller_spec(&ctx, &resolved.descriptor.controller_spec).unwrap();
    let manifest = &artifacts.run.manifest;
    assert_eq!(manifest.physical_outcome, PhysicalOutcome::LandedOnTarget);
    assert_eq!(manifest.mission_outcome, MissionOutcome::Success);
    assert!(manifest.summary.landing.as_ref().unwrap().on_target);

    let route = scenario.mission.transfer_route.as_ref().unwrap();
    let source_x = scenario
        .world
        .landing_pad(&route.source_pad_id)
        .unwrap()
        .center_x_m;
    let direction = (ctx.target_pad.center_x_m - source_x).signum();
    let far_edge = direction * ctx.target_pad.center_x_m + ctx.target_pad.half_width_m();
    let max_track = artifacts
        .run
        .samples
        .iter()
        .map(|sample| direction * sample.observation.position_m.x)
        .fold(f64::NEG_INFINITY, f64::max);
    let far_edge_excursion = (max_track - far_edge).max(0.0);
    assert!(
        far_edge_excursion <= 0.5,
        "vehicle center passed the measured target far edge by {far_edge_excursion:.2} m (pad half-width {:.2} m)",
        ctx.target_pad.half_width_m(),
    );

    let trace = &artifacts.controller_updates;
    let handoff = trace
        .iter()
        .position(|update| text(update, metric::TRANSFER_PHASE) == "terminal")
        .expect("transfer hands control to terminal guidance");
    let mut phases: Vec<_> = trace[..=handoff]
        .iter()
        .map(|update| text(update, metric::TRANSFER_PHASE))
        .collect();
    phases.dedup();
    assert_eq!(phases, ["takeoff", "boost", "coast", "terminal"]);
    for update in &trace[..handoff] {
        if text(update, metric::TRANSFER_PHASE) == "coast" {
            assert_eq!(update.frame.command.throttle_frac, 0.0);
        }
    }
    let mut running_min = float(&trace[handoff], metric::HEIGHT_ABOVE_TARGET_M);
    let rebound_m = trace[handoff..]
        .iter()
        .map(|update| {
            let height = float(update, metric::HEIGHT_ABOVE_TARGET_M);
            running_min = running_min.min(height);
            height - running_min
        })
        .fold(0.0, f64::max);
    assert!(
        rebound_m <= 45.0,
        "terminal post-handoff re-climb was {rebound_m:.1} m"
    );

    let apex = trace
        .windows(2)
        .position(|pair| {
            float(&pair[0], metric::VERTICAL_SPEED_MPS) > 0.0
                && float(&pair[1], metric::VERTICAL_SPEED_MPS) <= 0.0
        })
        .expect("flight has an initial ascending arc");
    let apex_height = float(&trace[apex], metric::HEIGHT_ABOVE_TARGET_M);
    let apex_target_dx = float(&trace[apex], metric::TARGET_DX_M);
    assert!(
        apex_height <= 270.0,
        "initial apex was {apex_height:.1} m at target distance {apex_target_dx:.1} m and {:.2} s",
        trace[apex].sim_time_s,
    );
    assert!(
        apex_target_dx >= 150.0,
        "apex left only {apex_target_dx:.1} m to the target"
    );

    assert!(
        trace[handoff..]
            .iter()
            .all(|update| { text(update, metric::TRANSFER_PHASE) == "terminal" })
    );
    let mode_at_entry = text(&trace[handoff], metric::GUIDANCE_MODE);
    assert!(
        trace[handoff..]
            .iter()
            .all(|update| text(update, metric::GUIDANCE_MODE) == mode_at_entry),
        "terminal guidance switched modes on the nominal flat approach"
    );
    assert_eq!(
        artifacts.run,
        replay_simulation(&ctx, &manifest.controller_id, &artifacts.run.actions).unwrap()
    );
}
