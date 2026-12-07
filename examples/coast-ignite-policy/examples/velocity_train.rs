//! Interactive, single-flight native transfer runner for boost-velocity PPO.
//!
//! Messages use one JSON object per line. Physics ticks are 120 Hz; callbacks
//! and decisions occur on the native 60 Hz command boundaries.

use std::fs;
use std::io::{self, BufRead, Write};
use std::path::PathBuf;

use pd_control::arrival_actuation::{ArrivalActuationProfile, allocate_arrival_acceleration};
use pd_control::kit::metric;
use pd_control::{Controller, ControllerFrame, ControllerSpec, TelemetryValue};
use pd_core::{
    ActionLogEntry, BoundedRunLimitsV1, EvaluationGoal, MissionOutcome, Observation,
    PhysicalOutcome, RunContext, ScenarioSpec, Vec2,
};
use pd_run::{Agent, AgentDescriptorV1, MissionView, run_agent, scenario_horizon_limits};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

const PHYSICS_HZ: u32 = 120;
const CONTROLLER_HZ: u32 = 60;
const CONTROL_INTERVAL_STEPS: u64 = 2;
const RESPONSE_TIME_S: f64 = 1.0;
const MAX_ABS_DELTA_MPS: f64 = 6.0;
const EMPTY_REFERENCE_DRY_MASS_KG: f64 = 7_200.0;
const IMPLEMENTATION: &str = "native_transfer_interactive_velocity_train_v1";
const DECISION_WINDOWS: [(u64, u64); 7] = [
    (480, 600),
    (840, 1080),
    (1080, 1320),
    (1320, 1560),
    (1560, 1800),
    (1800, 2040),
    (2040, 2160),
];

#[derive(Clone, Copy, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct ThrottleCapSpec {
    tick: u64,
    end_tick: u64,
    max_throttle_frac: f64,
}

#[derive(Clone, Copy, Debug)]
struct VelocityReference {
    tick: u64,
    end_tick: u64,
    along_mps: f64,
    up_mps: f64,
}

#[derive(Clone, Copy, Debug, Serialize)]
struct State {
    distance_m: f64,
    elevation_m: f64,
    cargo_kg: f64,
    remaining_distance_m: f64,
    height_above_target_m: f64,
    along_velocity_mps: f64,
    vertical_velocity_mps: f64,
    fuel_kg: f64,
    attitude_rad: f64,
    angular_rate_radps: f64,
}

struct VelocityTrainAgent {
    context: RunContext,
    controller: Box<dyn Controller>,
    descriptor: AgentDescriptorV1,
    route_direction: f64,
    distance_m: f64,
    elevation_m: f64,
    cargo_kg: f64,
    max_tilt_rad: f64,
    cap: Option<ThrottleCapSpec>,
    cap_attempted: bool,
    cap_activated: bool,
    request: Option<VelocityReference>,
    launch_sent: bool,
    phases: Vec<(u64, String)>,
    protocol_error: Option<String>,
}

impl VelocityTrainAgent {
    fn new(
        scenario: &ScenarioSpec,
        cap: Option<ThrottleCapSpec>,
        controller_spec: ControllerSpec,
    ) -> Result<Self, String> {
        let context = RunContext::from_scenario(scenario)?;
        let (route_direction, distance_m, elevation_m) = route_geometry(scenario)?;
        let max_tilt_rad = match &controller_spec {
            ControllerSpec::TransferPdgV1 { config } => config.boost_tilt_rad,
            _ => return Err("velocity training requires the native transfer controller".into()),
        };
        let mut controller = controller_spec
            .instantiate()
            .map_err(|error| error.to_string())?;
        controller.reset(&context);
        let controller_config =
            serde_json::to_value(&controller_spec).map_err(|error| error.to_string())?;
        let descriptor = AgentDescriptorV1 {
            schema_version: 1,
            implementation: IMPLEMENTATION.to_owned(),
            configuration: json!({
                "controller_spec": controller_config,
                "cap": cap,
                "response_time_s": RESPONSE_TIME_S,
                "decision_windows": DECISION_WINDOWS,
                "physics_tick_hz": PHYSICS_HZ,
            }),
            checkpoint_sha256: None,
        };
        descriptor.validate()?;

        Ok(Self {
            context,
            controller,
            descriptor,
            route_direction,
            distance_m,
            elevation_m,
            cargo_kg: scenario.vehicle.dry_mass_kg - EMPTY_REFERENCE_DRY_MASS_KG,
            max_tilt_rad,
            cap,
            cap_attempted: false,
            cap_activated: false,
            request: None,
            launch_sent: false,
            phases: Vec::new(),
            protocol_error: None,
        })
    }

    fn state(&self, observation: &Observation) -> State {
        State {
            distance_m: self.distance_m,
            elevation_m: self.elevation_m,
            cargo_kg: self.cargo_kg,
            remaining_distance_m: self.route_direction * observation.target_dx_m,
            height_above_target_m: observation.height_above_target_m,
            along_velocity_mps: self.route_direction * observation.velocity_mps.x,
            vertical_velocity_mps: observation.velocity_mps.y,
            fuel_kg: observation.fuel_kg,
            attitude_rad: self.route_direction * observation.attitude_rad,
            angular_rate_radps: self.route_direction * observation.angular_rate_radps,
        }
    }

    fn native_phase(frame: &ControllerFrame) -> Result<String, String> {
        match frame.metrics.get(metric::TRANSFER_PHASE) {
            Some(TelemetryValue::Text(phase)) => Ok(phase.clone()),
            other => Err(format!(
                "native transfer frame is missing text metric {}: {other:?}",
                metric::TRANSFER_PHASE
            )),
        }
    }

    fn emit<T: Serialize>(value: &T) -> Result<(), String> {
        let stdout = io::stdout();
        let mut output = stdout.lock();
        serde_json::to_writer(&mut output, value).map_err(|error| error.to_string())?;
        output.write_all(b"\n").map_err(|error| error.to_string())?;
        output.flush().map_err(|error| error.to_string())
    }

    fn receive_request(
        &mut self,
        tick: u64,
        phase: &str,
        observation: &Observation,
    ) -> Result<(), String> {
        if !DECISION_WINDOWS.iter().any(|(start, _)| *start == tick) || phase != "boost" {
            return Ok(());
        }
        let state = self.state(observation);
        Self::emit(&json!({"type": "decision", "tick": tick, "state": state}))?;
        let mut line = String::new();
        let bytes = io::stdin()
            .lock()
            .read_line(&mut line)
            .map_err(|error| format!("failed reading velocity decision: {error}"))?;
        if bytes == 0 {
            return Err("stdin ended before the native velocity decision was answered".into());
        }
        let value: Value = serde_json::from_str(line.trim())
            .map_err(|error| format!("invalid velocity decision JSON: {error}"))?;
        let Some([delta_along_mps, delta_up_mps]) = decode_decision(value)? else {
            self.request = None;
            return Ok(());
        };
        let end_tick = decision_window(tick)
            .expect("decision tick was checked against the fixed windows")
            .1;
        self.request = Some(VelocityReference {
            tick,
            end_tick,
            along_mps: state.along_velocity_mps + delta_along_mps,
            up_mps: state.vertical_velocity_mps + delta_up_mps,
        });
        Ok(())
    }

    fn update_cap(&mut self, tick: u64, phase: &str) {
        if let Some(cap) = self.cap
            && tick == cap.tick
            && !self.cap_attempted
        {
            self.cap_attempted = true;
            self.cap_activated = phase == "boost";
        }
    }

    fn update_inner(&mut self, observation: &Observation) -> Result<ControllerFrame, String> {
        let tick = observation.physics_step;
        if !tick.is_multiple_of(CONTROL_INTERVAL_STEPS) {
            return Err(format!(
                "native callback arrived off 60 Hz boundary at physics step {tick}"
            ));
        }

        let mut frame = self.controller.update(&self.context, observation);
        let phase = Self::native_phase(&frame)?;
        self.phases.push((tick, phase.clone()));

        if tick == 0 && !self.launch_sent {
            Self::emit(&json!({"type": "launch", "tick": 0, "state": self.state(observation)}))?;
            self.launch_sent = true;
        }
        self.receive_request(tick, &phase, observation)?;
        self.update_cap(tick, &phase);

        let mut command = frame.command;
        if phase == "boost"
            && let Some(reference) = self.request
            && tick >= reference.tick
            && tick < reference.end_tick
        {
            let observed_along = self.route_direction * observation.velocity_mps.x;
            let requested = Vec2::new(
                self.route_direction * (reference.along_mps - observed_along) / RESPONSE_TIME_S,
                (reference.up_mps - observation.velocity_mps.y) / RESPONSE_TIME_S
                    + observation.gravity_mps2,
            );
            if !requested.x.is_finite() || !requested.y.is_finite() {
                return Err("velocity request produced non-finite acceleration".into());
            }
            command = allocate_arrival_acceleration(
                &self.context,
                observation,
                requested,
                self.max_tilt_rad,
                ArrivalActuationProfile::NativePairV2,
            )?
            .command;
        }

        if self.cap_activated
            && phase == "boost"
            && let Some(cap) = self.cap
            && tick >= cap.tick
            && tick < cap.end_tick
        {
            command.throttle_frac = command.throttle_frac.min(cap.max_throttle_frac);
        }
        frame.command = command;
        Ok(frame)
    }
}

impl Agent for VelocityTrainAgent {
    fn descriptor(&self) -> AgentDescriptorV1 {
        self.descriptor.clone()
    }

    fn update(
        &mut self,
        _mission: MissionView<'_>,
        observation: &Observation,
    ) -> Result<pd_run::AgentFrame, String> {
        match self.update_inner(observation) {
            Ok(frame) => Ok(frame),
            Err(error) => {
                self.protocol_error = Some(error.clone());
                Err(error)
            }
        }
    }
}

fn route_geometry(scenario: &ScenarioSpec) -> Result<(f64, f64, f64), String> {
    let route = scenario
        .mission
        .transfer_route
        .as_ref()
        .ok_or_else(|| "scenario has no native transfer route".to_owned())?;
    let source = scenario
        .world
        .landing_pads
        .iter()
        .find(|pad| pad.id == route.source_pad_id)
        .ok_or_else(|| "transfer source pad is missing".to_owned())?;
    let target = scenario
        .world
        .landing_pads
        .iter()
        .find(|pad| pad.id == route.target_pad_id)
        .ok_or_else(|| "transfer target pad is missing".to_owned())?;
    let dx = target.center_x_m - source.center_x_m;
    if !dx.is_finite() || dx.abs() <= f64::EPSILON {
        return Err("velocity training requires a nonzero horizontal transfer route".into());
    }
    Ok(route_geometry_values(
        source.center_x_m,
        source.surface_y_m,
        target.center_x_m,
        target.surface_y_m,
    ))
}

fn route_geometry_values(
    source_center_x_m: f64,
    source_surface_y_m: f64,
    target_center_x_m: f64,
    target_surface_y_m: f64,
) -> (f64, f64, f64) {
    let dx = target_center_x_m - source_center_x_m;
    (
        dx.signum(),
        dx.abs(),
        target_surface_y_m - source_surface_y_m,
    )
}

fn decision_window(tick: u64) -> Option<(u64, u64)> {
    DECISION_WINDOWS
        .iter()
        .copied()
        .find(|(start, _)| *start == tick)
}

fn decode_decision(value: Value) -> Result<Option<[f64; 2]>, String> {
    let Value::Array(values) = value else {
        return if value.is_null() {
            Ok(None)
        } else {
            Err("velocity decision must be null or a two-number array".into())
        };
    };
    if values.len() != 2 {
        return Err("velocity decision must be null or a two-number array".into());
    }
    let along = values[0]
        .as_f64()
        .ok_or_else(|| "along-route velocity delta must be a number".to_owned())?;
    let up = values[1]
        .as_f64()
        .ok_or_else(|| "upward velocity delta must be a number".to_owned())?;
    if !along.is_finite()
        || !up.is_finite()
        || along.abs() > MAX_ABS_DELTA_MPS
        || up.abs() > MAX_ABS_DELTA_MPS
    {
        return Err(format!(
            "velocity deltas must be finite and within ±{MAX_ABS_DELTA_MPS} m/s"
        ));
    }
    Ok(Some([along, up]))
}

fn validate_scenario(scenario: &ScenarioSpec, context: &RunContext) -> Result<(), String> {
    if scenario.sim.physics_hz != PHYSICS_HZ
        || scenario.sim.controller_hz != CONTROLLER_HZ
        || context.sim.control_interval_steps() != CONTROL_INTERVAL_STEPS
    {
        return Err(
            "velocity training requires 120 Hz physics and 60 Hz controller updates".into(),
        );
    }
    let route = scenario
        .mission
        .transfer_route
        .as_ref()
        .ok_or_else(|| "velocity training requires a native transfer route".to_owned())?;
    if !route.waypoints.is_empty() {
        return Err("velocity training does not support authored transfer waypoints".into());
    }
    if !matches!(scenario.mission.goal, EvaluationGoal::LandingOnPad { .. }) {
        return Err("velocity training supports native pad-landing missions only".into());
    }
    if scenario.vehicle.dry_mass_kg < EMPTY_REFERENCE_DRY_MASS_KG {
        return Err("vehicle dry mass is below the matched empty reference fixture".into());
    }
    let _ = route_geometry(scenario)?;
    Ok(())
}

fn validate_cap(cap: Option<ThrottleCapSpec>, limits: BoundedRunLimitsV1) -> Result<(), String> {
    let Some(cap) = cap else {
        return Ok(());
    };
    if cap.tick >= cap.end_tick
        || cap.end_tick > limits.hard_end_physics_step
        || !cap.tick.is_multiple_of(CONTROL_INTERVAL_STEPS)
        || !cap.end_tick.is_multiple_of(CONTROL_INTERVAL_STEPS)
    {
        return Err(
            "cap interval must be ordered, within the scenario horizon, and command-aligned".into(),
        );
    }
    if !cap.max_throttle_frac.is_finite() || !(0.0..=1.0).contains(&cap.max_throttle_frac) {
        return Err("cap max_throttle_frac must be finite and in [0, 1]".into());
    }
    Ok(())
}

fn command_tape_sha256(actions: &[ActionLogEntry]) -> String {
    let mut digest = Sha256::new();
    for action in actions {
        digest.update(action.physics_step.to_le_bytes());
        digest.update(action.command.throttle_frac.to_le_bytes());
        digest.update(action.command.target_attitude_rad.to_le_bytes());
    }
    format!("{:x}", digest.finalize())
}

fn end_document(
    execution: &pd_run::BoundedAgentRunArtifactsV1,
    phases: Vec<(u64, String)>,
) -> Value {
    let episode = &execution.episode;
    let manifest = &episode.run.manifest;
    let landed = manifest.physical_outcome == PhysicalOutcome::LandedOnTarget
        && manifest.mission_outcome == MissionOutcome::Success;
    let error = if landed {
        manifest
            .summary
            .landing
            .as_ref()
            .map(|landing| landing.touchdown_center_offset_m.abs())
    } else {
        None
    };
    let mut previous_phase: Option<String> = None;
    let phases: Vec<_> = phases
        .into_iter()
        .filter_map(|(tick, phase)| {
            if previous_phase.as_deref() == Some(phase.as_str()) {
                None
            } else {
                previous_phase = Some(phase.clone());
                Some((tick, phase))
            }
        })
        .collect();
    json!({
        "type": "end",
        "physical": manifest.physical_outcome,
        "mission": manifest.mission_outcome,
        "fuel": manifest.summary.fuel_used_kg,
        "time": episode.final_state.sim_time_s,
        "error": error,
        "command_sha256": command_tape_sha256(&episode.run.actions),
        "phases": phases,
    })
}

fn execute() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().collect();
    if args.len() != 3 {
        return Err("usage: velocity_train SCENARIO_PATH CAP_JSON_LITERAL".into());
    }
    let scenario_path = PathBuf::from(&args[1]);
    let scenario: ScenarioSpec = serde_json::from_slice(&fs::read(&scenario_path)?)?;
    let cap: Option<ThrottleCapSpec> = serde_json::from_str(&args[2])?;
    let context = RunContext::from_scenario(&scenario)?;
    let limits = scenario_horizon_limits(&context)?;
    validate_scenario(&scenario, &context)?;
    validate_cap(cap, limits)?;

    let controller_spec = pd_control::built_in_controller_spec("transfer_pdg")
        .ok_or("native transfer controller alias is missing")?;
    let mut agent = VelocityTrainAgent::new(&scenario, cap, controller_spec)?;
    let execution = run_agent(&context, &mut agent, limits)?;
    if let Some(error) = agent.protocol_error {
        return Err(error.into());
    }
    if !agent.launch_sent {
        return Err("native game ended before the launch callback".into());
    }
    let end = end_document(&execution, agent.phases);
    VelocityTrainAgent::emit(&end).map_err(io::Error::other)?;
    Ok(())
}

fn main() {
    if let Err(error) = execute() {
        eprintln!("velocity_train: {error}");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decision_windows_are_half_open_and_ordered() {
        assert_eq!(decision_window(480), Some((480, 600)));
        assert_eq!(decision_window(600), None);
        assert_eq!(decision_window(840), Some((840, 1080)));
        assert_eq!(decision_window(2040), Some((2040, 2160)));
    }

    #[test]
    fn route_geometry_is_signed_from_source_pad_to_target_pad() {
        assert_eq!(
            route_geometry_values(-574.0, 0.0, 0.0, 0.0),
            (1.0, 574.0, 0.0)
        );
        assert_eq!(
            route_geometry_values(574.0, 0.0, 0.0, 90.0),
            (-1.0, 574.0, 90.0)
        );
    }

    #[test]
    fn decision_parser_accepts_only_bounded_pair_or_null() {
        assert_eq!(decode_decision(Value::Null).expect("null reply"), None);
        assert_eq!(
            decode_decision(json!([-6.0, 6.0])).expect("bounded reply"),
            Some([-6.0, 6.0])
        );
        assert!(decode_decision(json!([6.01, 0.0])).is_err());
        assert!(decode_decision(json!([0.0])).is_err());
        assert!(decode_decision(json!("release")).is_err());
    }
}
