//! Research-only scripted velocity references for native transfer boost.
//!
//! Program ticks are physics steps at 120 Hz (not controller-update indices).
//! A command update occurs every two physics steps. Pulse and cap intervals are
//! half-open, and their start ticks must be command boundaries.

use std::fs::{self, OpenOptions};
use std::io::{BufWriter, Write};
use std::path::{Path, PathBuf};

use pd_control::arrival_actuation::{
    AllocationRegime, ArrivalActuationProfile, allocate_arrival_acceleration,
};
use pd_control::kit::metric;
use pd_control::{Controller, ControllerFrame, ControllerSpec, TelemetryValue};
use pd_core::{
    ActionLogEntry, AllowAllBoundedRunGuard, BoundedRunArtifactsV1, BoundedRunFailureV1,
    BoundedRunLimitsV1, BoundedRunStopCauseV1, Command, MissionOutcome, Observation,
    PhysicalOutcome, RunContext, ScenarioSpec, Vec2, replay_simulation_bounded,
};
use pd_eval::{EpisodeEvaluationV1, EvidenceScope, evaluate_agent};
use pd_missions::sha256;
use pd_run::{
    Agent, AgentDescriptorV1, BoundedAgentRunArtifactsV1, MissionView, run_agent,
    scenario_horizon_limits,
};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

const OUTPUT_SCHEMA_VERSION: u32 = 1;
const PHYSICS_HZ: u32 = 120;
const CONTROLLER_HZ: u32 = 60;
const CONTROL_INTERVAL_STEPS: u64 = 2;
const RESPONSE_TIME_S: f64 = 1.0;
const MAX_ABS_VELOCITY_DELTA_MPS: f64 = 200.0;
const PROBE_IMPLEMENTATION: &str = "native_transfer_pdg_velocity_probe_v1";

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Program {
    pulses: Vec<PulseSpec>,
    #[serde(default)]
    cap: Option<ThrottleCapSpec>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct PulseSpec {
    tick: u64,
    end_tick: u64,
    delta_along_mps: f64,
    delta_up_mps: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct ThrottleCapSpec {
    tick: u64,
    end_tick: u64,
    max_throttle_frac: f64,
}

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq)]
struct VelocityRouteMps {
    along_mps: f64,
    up_mps: f64,
}

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq)]
struct VelocityWorldMps {
    vx_mps: f64,
    vy_mps: f64,
}

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq)]
struct Acceleration2 {
    x_mps2: f64,
    y_mps2: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
struct AllocatorTrace {
    regime: AllocationRegime,
    requested_control_accel_world_mps2: Acceleration2,
    projected_accel_world_mps2: Acceleration2,
    geometry_limited: bool,
    fuel_limited: bool,
    saturated: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
struct TraceRow {
    /// Physics-step clock. This is the native action's `physics_step`.
    tick: u64,
    physics_step: u64,
    sim_time_s: f64,
    native_phase: String,
    native_proposed_command: Command,
    final_command: Command,
    observed_velocity_world_mps: VelocityWorldMps,
    observed_velocity_route_mps: VelocityRouteMps,
    velocity_reference_route_mps: Option<VelocityRouteMps>,
    velocity_error_route_mps: Option<VelocityRouteMps>,
    desired_net_accel_route_mps2: Option<VelocityRouteMps>,
    requested_control_accel_world_mps2: Option<Acceleration2>,
    along_distance_from_source_m: f64,
    along_distance_to_target_m: f64,
    height_above_target_m: f64,
    fuel_kg: f64,
    pulse_id: Option<usize>,
    pulse_active: bool,
    cap_window_active: bool,
    cap_applied: bool,
    cap_limited_command: bool,
    native_command_saturated: bool,
    tracking_allocator_saturated: bool,
    final_command_saturated: bool,
    allocator: Option<AllocatorTrace>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
struct VelocityUpdateAttempt {
    pulse_id: usize,
    tick: u64,
    physics_step: u64,
    native_phase: String,
    status: String,
    velocity_reference_route_mps: Option<VelocityRouteMps>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
struct PulseSetterAttempt {
    pulse_id: usize,
    requested_tick: u64,
    requested_end_tick: u64,
    status: String,
    attempt_tick: Option<u64>,
    attempt_physics_step: Option<u64>,
    native_phase: Option<String>,
    observed_velocity_world_mps: Option<VelocityWorldMps>,
    observed_velocity_route_mps: Option<VelocityRouteMps>,
    latched_velocity_route_mps: Option<VelocityRouteMps>,
    latched_velocity_world_mps: Option<VelocityWorldMps>,
    active_command_updates: u64,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
struct CapActivationAttempt {
    requested_tick: u64,
    requested_end_tick: u64,
    max_throttle_frac: f64,
    status: String,
    attempt_tick: Option<u64>,
    attempt_physics_step: Option<u64>,
    native_phase: Option<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
struct OutcomeSummary {
    stop: BoundedRunStopCauseV1,
    failure: Option<BoundedRunFailureV1>,
    physical_outcome: PhysicalOutcome,
    mission_outcome: MissionOutcome,
    end_reason: pd_core::EndReason,
    sim_time_s: f64,
    final_physics_tick: u64,
    position_m: Vec2,
    velocity_mps: Vec2,
    fuel_remaining_kg: f64,
    fuel_used_kg: f64,
    command_count: usize,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
struct NeutralReplayProof {
    replay_index: u8,
    status: String,
    exact_episode_match: bool,
    terminal_tick: Option<u64>,
    final_physics_tick: Option<u64>,
    outcome: Option<OutcomeSummary>,
    error: Option<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
struct ReconstructionProof {
    descriptor_matches: bool,
    command_tape_matches: bool,
    controller_update_frames_match: bool,
    complete_episode_artifacts_match: bool,
    trace_matches: bool,
    original_command_tape_sha256: String,
    reconstructed_command_tape_sha256: String,
    original_trace_sha256: String,
    reconstructed_trace_sha256: String,
    reconstructed_outcome: OutcomeSummary,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
struct OutputDocument {
    schema_version: u32,
    research_only: bool,
    runner: String,
    tick_semantics: Value,
    scenario: ScenarioSpec,
    scenario_raw_json: String,
    scenario_sha256: String,
    program: Program,
    program_raw_json: String,
    program_sha256: String,
    controller_spec: ControllerSpec,
    controller_spec_sha256: String,
    limits: BoundedRunLimitsV1,
    route_coordinates: Value,
    cap_semantics: Value,
    provenance: Value,
    evaluation: EpisodeEvaluationV1,
    terminal_tick: Option<u64>,
    trace: Vec<TraceRow>,
    pulse_setter_attempts: Vec<PulseSetterAttempt>,
    velocity_update_attempts: Vec<VelocityUpdateAttempt>,
    cap_activation_attempt: Option<CapActivationAttempt>,
    command_tape_sha256: String,
    command_tape_sha256_format: String,
    proof: Value,
}

#[derive(Clone, Copy, Debug)]
struct RouteBasis {
    direction: f64,
    source_center_x_m: f64,
    target_center_x_m: f64,
}

#[derive(Clone, Debug)]
struct PulseRuntime {
    spec: PulseSpec,
    attempted: bool,
    status: Option<String>,
    attempt_tick: Option<u64>,
    attempt_phase: Option<String>,
    observed_world: Option<VelocityWorldMps>,
    observed_route: Option<VelocityRouteMps>,
    target_route: Option<VelocityRouteMps>,
    active_command_updates: u64,
}

impl PulseRuntime {
    fn new(spec: PulseSpec) -> Self {
        Self {
            spec,
            attempted: false,
            status: None,
            attempt_tick: None,
            attempt_phase: None,
            observed_world: None,
            observed_route: None,
            target_route: None,
            active_command_updates: 0,
        }
    }
}

struct VelocityProbeAgent {
    context: RunContext,
    controller: Box<dyn Controller>,
    descriptor: AgentDescriptorV1,
    program: Program,
    route: RouteBasis,
    max_tilt_rad: f64,
    pulse_states: Vec<PulseRuntime>,
    cap_attempted: bool,
    cap_activated: bool,
    cap_status: Option<String>,
    cap_attempt_tick: Option<u64>,
    cap_attempt_phase: Option<String>,
    trace: Vec<TraceRow>,
    velocity_update_attempts: Vec<VelocityUpdateAttempt>,
}

impl VelocityProbeAgent {
    fn new(
        scenario: &ScenarioSpec,
        program: Program,
        controller_spec: ControllerSpec,
    ) -> Result<Self, String> {
        let context = RunContext::from_scenario(scenario)?;
        let route = route_basis(scenario)?;
        let max_tilt_rad = match &controller_spec {
            ControllerSpec::TransferPdgV1 { config } => config.boost_tilt_rad,
            _ => return Err("velocity probe requires the native transfer controller".to_owned()),
        };
        let mut controller = controller_spec.instantiate().map_err(|e| e.to_string())?;
        controller.reset(&context);
        let controller_config =
            serde_json::to_value(&controller_spec).map_err(|e| e.to_string())?;
        let descriptor = AgentDescriptorV1 {
            schema_version: 1,
            implementation: PROBE_IMPLEMENTATION.to_owned(),
            configuration: serde_json::json!({
                "controller_spec": controller_config,
                "program": program,
                "velocity_response_time_s": RESPONSE_TIME_S,
                "program_tick_clock": "physics_step_120_hz",
                "native_phase_metric": metric::TRANSFER_PHASE,
            }),
            checkpoint_sha256: None,
        };
        descriptor.validate()?;
        let pulse_states = program
            .pulses
            .iter()
            .cloned()
            .map(PulseRuntime::new)
            .collect();
        Ok(Self {
            context,
            controller,
            descriptor,
            program,
            route,
            max_tilt_rad,
            pulse_states,
            cap_attempted: false,
            cap_activated: false,
            cap_status: None,
            cap_attempt_tick: None,
            cap_attempt_phase: None,
            trace: Vec::new(),
            velocity_update_attempts: Vec::new(),
        })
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

    fn pulse_for_tick(
        &mut self,
        tick: u64,
        phase: &str,
        observation: &Observation,
    ) -> Option<usize> {
        for (pulse_id, pulse) in self.pulse_states.iter_mut().enumerate() {
            if tick == pulse.spec.tick && !pulse.attempted {
                pulse.attempted = true;
                pulse.attempt_tick = Some(tick);
                pulse.attempt_phase = Some(phase.to_owned());
                let observed_world = VelocityWorldMps {
                    vx_mps: observation.velocity_mps.x,
                    vy_mps: observation.velocity_mps.y,
                };
                let observed_route = VelocityRouteMps {
                    along_mps: self.route.direction * observation.velocity_mps.x,
                    up_mps: observation.velocity_mps.y,
                };
                pulse.observed_world = Some(observed_world);
                pulse.observed_route = Some(observed_route);
                if phase == "boost" {
                    pulse.status = Some("latched".to_owned());
                    pulse.target_route = Some(VelocityRouteMps {
                        along_mps: observed_route.along_mps + pulse.spec.delta_along_mps,
                        up_mps: observed_route.up_mps + pulse.spec.delta_up_mps,
                    });
                } else {
                    pulse.status = Some("skipped_ineligible_native_phase".to_owned());
                }
            }
            if !pulse.attempted && tick > pulse.spec.tick {
                pulse.status = Some("not_reached".to_owned());
            }
            if pulse.status.as_deref() == Some("latched")
                && tick >= pulse.spec.tick
                && tick < pulse.spec.end_tick
                && phase == "boost"
            {
                pulse.active_command_updates += 1;
                return Some(pulse_id);
            }
        }
        None
    }

    fn update_cap_activation(&mut self, tick: u64, phase: &str) {
        let Some(cap) = &self.program.cap else {
            return;
        };
        if tick == cap.tick && !self.cap_attempted {
            self.cap_attempted = true;
            self.cap_attempt_tick = Some(tick);
            self.cap_attempt_phase = Some(phase.to_owned());
            self.cap_activated = phase == "boost";
            self.cap_status = Some(if self.cap_activated {
                "activated".to_owned()
            } else {
                "skipped_ineligible_native_phase".to_owned()
            });
        }
        if !self.cap_attempted && tick > cap.tick {
            self.cap_status = Some("not_reached".to_owned());
        }
    }

    fn build_outputs(&self) -> (Vec<PulseSetterAttempt>, Option<CapActivationAttempt>) {
        let pulses = self
            .pulse_states
            .iter()
            .enumerate()
            .map(|(id, pulse)| pulse.output_with_direction(id, self.route.direction))
            .collect();
        let cap = self.program.cap.as_ref().map(|spec| CapActivationAttempt {
            requested_tick: spec.tick,
            requested_end_tick: spec.end_tick,
            max_throttle_frac: spec.max_throttle_frac,
            status: self
                .cap_status
                .clone()
                .unwrap_or_else(|| "not_reached".to_owned()),
            attempt_tick: self.cap_attempt_tick,
            attempt_physics_step: self.cap_attempt_tick,
            native_phase: self.cap_attempt_phase.clone(),
        });
        (pulses, cap)
    }
}

impl PulseRuntime {
    fn output_with_direction(&self, pulse_id: usize, direction: f64) -> PulseSetterAttempt {
        PulseSetterAttempt {
            pulse_id,
            requested_tick: self.spec.tick,
            requested_end_tick: self.spec.end_tick,
            status: self
                .status
                .clone()
                .unwrap_or_else(|| "not_reached".to_owned()),
            attempt_tick: self.attempt_tick,
            attempt_physics_step: self.attempt_tick,
            native_phase: self.attempt_phase.clone(),
            observed_velocity_world_mps: self.observed_world,
            observed_velocity_route_mps: self.observed_route,
            latched_velocity_route_mps: self.target_route,
            latched_velocity_world_mps: self.target_route.map(|v| VelocityWorldMps {
                vx_mps: direction * v.along_mps,
                vy_mps: v.up_mps,
            }),
            active_command_updates: self.active_command_updates,
        }
    }
}

impl Agent for VelocityProbeAgent {
    fn descriptor(&self) -> AgentDescriptorV1 {
        self.descriptor.clone()
    }

    fn update(
        &mut self,
        _mission: MissionView<'_>,
        observation: &Observation,
    ) -> Result<pd_run::AgentFrame, String> {
        let tick = observation.physics_step;
        if !tick.is_multiple_of(CONTROL_INTERVAL_STEPS) {
            return Err(format!(
                "native callback arrived off 60 Hz boundary at physics step {tick}"
            ));
        }
        let mut frame = self.controller.update(&self.context, observation);
        let phase = Self::native_phase(&frame)?;
        let native_command = frame.command;

        let pulse_id = self.pulse_for_tick(tick, &phase, observation);
        self.update_cap_activation(tick, &phase);
        let reference_route = pulse_id.and_then(|id| self.pulse_states[id].target_route);
        let mut allocator_trace = None;
        let mut desired_net_accel_route = None;
        let mut requested_control_accel_world = None;
        let mut candidate_command = native_command;

        if let (Some(pulse_id), Some(reference)) = (pulse_id, reference_route) {
            let observed_route = VelocityRouteMps {
                along_mps: self.route.direction * observation.velocity_mps.x,
                up_mps: observation.velocity_mps.y,
            };
            let error_route = VelocityRouteMps {
                along_mps: reference.along_mps - observed_route.along_mps,
                up_mps: reference.up_mps - observed_route.up_mps,
            };
            let net_accel_route = VelocityRouteMps {
                along_mps: error_route.along_mps / RESPONSE_TIME_S,
                up_mps: error_route.up_mps / RESPONSE_TIME_S,
            };
            let requested = Vec2::new(
                self.route.direction * net_accel_route.along_mps,
                net_accel_route.up_mps + observation.gravity_mps2,
            );
            if !requested.x.is_finite() || !requested.y.is_finite() {
                return Err("scripted velocity request produced non-finite acceleration".to_owned());
            }
            let allocation = allocate_arrival_acceleration(
                &self.context,
                observation,
                requested,
                self.max_tilt_rad,
                ArrivalActuationProfile::NativePairV2,
            )?;
            candidate_command = allocation.command;
            let saturated = (allocation.regime != AllocationRegime::Tracking
                && allocation.regime != AllocationRegime::Off)
                || allocation.geometry_limited
                || allocation.fuel_limited
                || candidate_command.throttle_frac >= 1.0 - 1e-12
                || candidate_command.target_attitude_rad.abs() >= self.max_tilt_rad - 1e-12;
            allocator_trace = Some(AllocatorTrace {
                regime: allocation.regime,
                requested_control_accel_world_mps2: acceleration2(requested),
                projected_accel_world_mps2: acceleration2(allocation.projected_accel_mps2),
                geometry_limited: allocation.geometry_limited,
                fuel_limited: allocation.fuel_limited,
                saturated,
            });
            desired_net_accel_route = Some(net_accel_route);
            requested_control_accel_world = Some(acceleration2(requested));
            self.velocity_update_attempts.push(VelocityUpdateAttempt {
                pulse_id,
                tick,
                physics_step: observation.physics_step,
                native_phase: phase.clone(),
                status: "tracked_fixed_latched_velocity".to_owned(),
                velocity_reference_route_mps: Some(reference),
            });
        } else {
            for (index, pulse) in self.pulse_states.iter().enumerate() {
                if tick >= pulse.spec.tick && tick < pulse.spec.end_tick {
                    self.velocity_update_attempts.push(VelocityUpdateAttempt {
                        pulse_id: index,
                        tick,
                        physics_step: observation.physics_step,
                        native_phase: phase.clone(),
                        status: if phase != "boost" {
                            "skipped_native_phase".to_owned()
                        } else {
                            "skipped_not_latched_at_start".to_owned()
                        },
                        velocity_reference_route_mps: pulse.target_route,
                    });
                }
            }
        }

        let cap_window_active = self.cap_activated
            && self
                .program
                .cap
                .as_ref()
                .is_some_and(|cap| tick >= cap.tick && tick < cap.end_tick)
            && phase == "boost";
        let mut final_command = candidate_command;
        let throttle_before_cap = final_command.throttle_frac;
        if cap_window_active {
            let cap = self.program.cap.as_ref().expect("active cap has a spec");
            final_command.throttle_frac = final_command.throttle_frac.min(cap.max_throttle_frac);
        }
        let cap_limited_command = final_command.throttle_frac + 1e-12 < throttle_before_cap;
        frame.command = final_command;

        let velocity_world = VelocityWorldMps {
            vx_mps: observation.velocity_mps.x,
            vy_mps: observation.velocity_mps.y,
        };
        let velocity_route = VelocityRouteMps {
            along_mps: self.route.direction * observation.velocity_mps.x,
            up_mps: observation.velocity_mps.y,
        };
        let native_saturated = command_saturated(native_command, self.max_tilt_rad);
        let tracking_saturated = allocator_trace
            .as_ref()
            .is_some_and(|allocation| allocation.saturated);
        let final_saturated = tracking_saturated
            || cap_limited_command
            || command_saturated(final_command, self.max_tilt_rad);

        frame.metrics.insert(
            "velocity_probe.native_phase".to_owned(),
            TelemetryValue::Text(phase.clone()),
        );
        frame.metrics.insert(
            "velocity_probe.native_throttle_frac".to_owned(),
            TelemetryValue::Float(native_command.throttle_frac),
        );
        frame.metrics.insert(
            "velocity_probe.native_attitude_rad".to_owned(),
            TelemetryValue::Float(native_command.target_attitude_rad),
        );
        frame.metrics.insert(
            "velocity_probe.pulse_active".to_owned(),
            TelemetryValue::Bool(pulse_id.is_some()),
        );
        frame.metrics.insert(
            "velocity_probe.cap_applied".to_owned(),
            TelemetryValue::Bool(cap_window_active),
        );
        frame.metrics.insert(
            "velocity_probe.cap_limited_command".to_owned(),
            TelemetryValue::Bool(cap_limited_command),
        );
        frame.metrics.insert(
            "velocity_probe.final_command_saturated".to_owned(),
            TelemetryValue::Bool(final_saturated),
        );

        let reference_route = pulse_id.and_then(|id| self.pulse_states[id].target_route);
        let velocity_error_route = reference_route.map(|reference| VelocityRouteMps {
            along_mps: reference.along_mps - velocity_route.along_mps,
            up_mps: reference.up_mps - velocity_route.up_mps,
        });
        self.trace.push(TraceRow {
            tick,
            physics_step: observation.physics_step,
            sim_time_s: observation.sim_time_s,
            native_phase: phase,
            native_proposed_command: native_command,
            final_command,
            observed_velocity_world_mps: velocity_world,
            observed_velocity_route_mps: velocity_route,
            velocity_reference_route_mps: reference_route,
            velocity_error_route_mps: velocity_error_route,
            desired_net_accel_route_mps2: desired_net_accel_route,
            requested_control_accel_world_mps2: requested_control_accel_world,
            along_distance_from_source_m: self.route.direction
                * (observation.position_m.x - self.route.source_center_x_m),
            along_distance_to_target_m: self.route.direction * observation.target_dx_m,
            height_above_target_m: observation.height_above_target_m,
            fuel_kg: observation.fuel_kg,
            pulse_id,
            pulse_active: pulse_id.is_some(),
            cap_window_active,
            cap_applied: cap_window_active,
            cap_limited_command,
            native_command_saturated: native_saturated,
            tracking_allocator_saturated: tracking_saturated,
            final_command_saturated: final_saturated,
            allocator: allocator_trace,
        });

        Ok(frame)
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().collect();
    if args.len() != 4 {
        return Err("usage: velocity_probe SCENARIO.json PROGRAM.json OUTPUT.json".into());
    }
    let scenario_path = PathBuf::from(&args[1]);
    let program_path = PathBuf::from(&args[2]);
    let output_path = PathBuf::from(&args[3]);
    if output_path.exists() {
        return Err(format!(
            "create-only output already exists: {}",
            output_path.display()
        )
        .into());
    }
    let scenario_bytes = fs::read(&scenario_path)?;
    let program_bytes = fs::read(&program_path)?;
    let scenario_raw_json = String::from_utf8(scenario_bytes.clone())?;
    let program_raw_json = String::from_utf8(program_bytes.clone())?;
    let scenario: ScenarioSpec = serde_json::from_slice(&scenario_bytes)?;
    let program: Program = serde_json::from_slice(&program_bytes)?;
    let context = RunContext::from_scenario(&scenario)?;
    let limits = scenario_horizon_limits(&context)?;
    validate_scenario(&scenario, &context)?;
    validate_program(&program, limits)?;

    let controller_spec = pd_control::built_in_controller_spec("transfer_pdg")
        .ok_or("native transfer controller alias is missing")?;
    let controller_spec_bytes = serde_json::to_vec(&controller_spec)?;
    let initial_agent =
        VelocityProbeAgent::new(&scenario, program.clone(), controller_spec.clone())?;
    let initial_descriptor = initial_agent.descriptor();
    let evidence_scope = evidence_scope(&scenario_path, &program_path)?;
    let mut agent = initial_agent;
    let evaluation = evaluate_agent(&scenario, &mut agent, limits, &evidence_scope)
        .map_err(std::io::Error::other)?;

    let trace = agent.trace.clone();
    let (pulse_setter_attempts, cap_activation_attempt) = agent.build_outputs();
    let velocity_update_attempts = agent.velocity_update_attempts.clone();
    let original_actions = &evaluation.execution.episode.run.actions;
    let command_tape_sha256 = command_tape_sha256(original_actions);

    let mut reconstructed_agent =
        VelocityProbeAgent::new(&scenario, program.clone(), controller_spec.clone())?;
    let reconstructed_descriptor = reconstructed_agent.descriptor();
    let reconstructed_execution = run_agent(&context, &mut reconstructed_agent, limits)?;
    let reconstructed_trace = reconstructed_agent.trace.clone();
    let reconstructed_pulse_outputs = reconstructed_agent.build_outputs().0;
    let reconstruction = reconstruction_proof(
        &evaluation.execution,
        &reconstructed_execution,
        &trace,
        &reconstructed_trace,
        initial_descriptor == reconstructed_descriptor,
    )?;
    let reconstruction_passed = reconstruction.descriptor_matches
        && reconstruction.command_tape_matches
        && reconstruction.controller_update_frames_match
        && reconstruction.complete_episode_artifacts_match
        && reconstruction.trace_matches;
    let reconstruction_value = serde_json::to_value(reconstruction)?;
    let terminal_tick = first_terminal_tick(&trace);
    let mut proof = serde_json::json!({
        "native_evaluator_returned_evaluation": true,
        "evaluation_integrity_passed": evaluation.integrity_passed,
        "evaluation_physical_prefix_verified": evaluation.replay.physical_prefix_verified,
        "evaluation_complete_episode_verified": evaluation.replay.complete_episode_verified,
        "verified_target_landing": evaluation.verified_target_landing,
        "fresh_controller_reconstruction": reconstruction_value,
        "fresh_controller_reconstruction_passed": reconstruction_passed,
        "pulse_reconstruction_matches": pulse_setter_attempts == reconstructed_pulse_outputs,
        "neutral_replays": [],
    });
    let neutral_replays = replay_three_times(&context, &evaluation.execution, terminal_tick);
    proof["neutral_replays"] = serde_json::to_value(&neutral_replays)?;
    proof["neutral_replays_passed"] = Value::Bool(
        neutral_replays.len() == 3 && neutral_replays.iter().all(|row| row.exact_episode_match),
    );
    proof["pulse_reconstruction_passed"] =
        Value::Bool(pulse_setter_attempts == reconstructed_pulse_outputs);

    let route = route_basis(&scenario)?;
    let provenance = serde_json::json!({
        "executable_sha256": evaluation.evidence_before.executable_sha256,
        "source_files": evaluation.evidence_before.source_files,
        "input_files": evaluation.evidence_before.input_files,
        "scenario_sha256": sha256(&scenario_bytes),
        "program_sha256": sha256(&program_bytes),
    });
    let output = OutputDocument {
        schema_version: OUTPUT_SCHEMA_VERSION,
        research_only: true,
        runner: PROBE_IMPLEMENTATION.to_owned(),
        tick_semantics: serde_json::json!({
            "program_tick_units": "physics_step at 120 Hz",
            "interval_semantics": "half_open [tick, end_tick)",
            "command_updates": "60 Hz; one controller callback every two physics steps",
            "pulse_start": "latches only if native transfer.phase is boost at the exact start tick; otherwise remains skipped",
            "cap_start": "activates only if native transfer.phase is boost at the exact start tick; otherwise remains skipped",
            "end_tick": "exclusive",
        }),
        scenario,
        scenario_raw_json,
        scenario_sha256: sha256(&scenario_bytes),
        program,
        program_raw_json,
        program_sha256: sha256(&program_bytes),
        controller_spec,
        controller_spec_sha256: sha256(&controller_spec_bytes),
        limits,
        route_coordinates: serde_json::json!({
            "along_axis": "horizontal source-pad center toward target-pad center",
            "up_axis": "world positive y",
            "horizontal_direction_sign": route.direction,
            "source_center_x_m": route.source_center_x_m,
            "target_center_x_m": route.target_center_x_m,
        }),
        cap_semantics: serde_json::json!({
            "label": "commanded_throttle_ceiling_actuator_proxy",
            "physical_engine_changed": false,
            "operation": "min(native or tracked commanded throttle_frac, max_throttle_frac) after command selection",
            "eligibility": "only after exact-start boost eligibility and while native transfer.phase remains boost",
        }),
        provenance,
        evaluation,
        terminal_tick,
        trace,
        pulse_setter_attempts,
        velocity_update_attempts,
        cap_activation_attempt,
        command_tape_sha256,
        command_tape_sha256_format:
            "repeated <Qdd little-endian tuples: physics_step, throttle_frac, target_attitude_rad"
                .to_owned(),
        proof,
    };
    let output_file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&output_path)?;
    let mut output_writer = BufWriter::new(output_file);
    serde_json::to_writer(&mut output_writer, &output)?;
    output_writer.write_all(b"\n")?;
    output_writer.flush()?;
    println!(
        "wrote {} (integrity={}, replay={}, outcome={:?}/{:?}, commands={})",
        output_path.display(),
        output.evaluation.integrity_passed,
        output.evaluation.replay.complete_episode_verified,
        output
            .evaluation
            .execution
            .episode
            .run
            .manifest
            .physical_outcome,
        output
            .evaluation
            .execution
            .episode
            .run
            .manifest
            .mission_outcome,
        output.evaluation.execution.episode.run.actions.len(),
    );
    Ok(())
}

fn validate_scenario(scenario: &ScenarioSpec, context: &RunContext) -> Result<(), String> {
    if scenario.sim.physics_hz != PHYSICS_HZ
        || scenario.sim.controller_hz != CONTROLLER_HZ
        || context.sim.control_interval_steps() != CONTROL_INTERVAL_STEPS
    {
        return Err(
            "velocity probe supports only 120 Hz physics and 60 Hz controller updates".into(),
        );
    }
    let Some(route) = scenario.mission.transfer_route.as_ref() else {
        return Err("velocity probe requires a native direct transfer route".into());
    };
    if !route.waypoints.is_empty() {
        return Err("velocity probe does not support authored transfer waypoints".into());
    }
    if !matches!(
        scenario.mission.goal,
        pd_core::EvaluationGoal::LandingOnPad { .. }
    ) {
        return Err("velocity probe supports native pad-landing missions only".into());
    }
    let _ = route_basis(scenario)?;
    Ok(())
}

fn validate_program(program: &Program, limits: BoundedRunLimitsV1) -> Result<(), String> {
    let valid_window = |tick: u64, end_tick: u64| {
        tick < end_tick
            && end_tick <= limits.hard_end_physics_step
            && tick.is_multiple_of(CONTROL_INTERVAL_STEPS)
            && end_tick.is_multiple_of(CONTROL_INTERVAL_STEPS)
    };
    let mut previous_end = None;
    for pulse in &program.pulses {
        if !valid_window(pulse.tick, pulse.end_tick) {
            return Err(format!(
                "pulse window [{}, {}) must be ordered, inside the scenario horizon, and aligned to 60 Hz command boundaries",
                pulse.tick, pulse.end_tick
            ));
        }
        if previous_end.is_some_and(|end| pulse.tick < end) {
            return Err("velocity pulse windows must be sorted and non-overlapping".into());
        }
        previous_end = Some(pulse.end_tick);
        if !pulse.delta_along_mps.is_finite()
            || !pulse.delta_up_mps.is_finite()
            || pulse.delta_along_mps.abs() > MAX_ABS_VELOCITY_DELTA_MPS
            || pulse.delta_up_mps.abs() > MAX_ABS_VELOCITY_DELTA_MPS
        {
            return Err(format!(
                "pulse velocity deltas must be finite and within ±{MAX_ABS_VELOCITY_DELTA_MPS} m/s"
            ));
        }
    }
    if let Some(cap) = &program.cap {
        if !valid_window(cap.tick, cap.end_tick) {
            return Err(format!(
                "cap window [{}, {}) must be ordered, inside the scenario horizon, and aligned to 60 Hz command boundaries",
                cap.tick, cap.end_tick
            ));
        }
        if !cap.max_throttle_frac.is_finite() || !(0.0..=1.0).contains(&cap.max_throttle_frac) {
            return Err("cap max_throttle_frac must be finite and in [0, 1]".into());
        }
    }
    Ok(())
}

fn route_basis(scenario: &ScenarioSpec) -> Result<RouteBasis, String> {
    let route = scenario
        .mission
        .transfer_route
        .as_ref()
        .ok_or_else(|| "scenario has no transfer route".to_owned())?;
    let source = scenario
        .world
        .landing_pads
        .iter()
        .find(|pad| pad.id == route.source_pad_id)
        .ok_or_else(|| "transfer source pad is not present in the scenario".to_owned())?;
    let target = scenario
        .world
        .landing_pads
        .iter()
        .find(|pad| pad.id == route.target_pad_id)
        .ok_or_else(|| "transfer target pad is not present in the scenario".to_owned())?;
    let dx = target.center_x_m - source.center_x_m;
    if !dx.is_finite() || dx.abs() <= f64::EPSILON {
        return Err("velocity probe requires a nonzero horizontal source-to-target route".into());
    }
    Ok(RouteBasis {
        direction: dx.signum(),
        source_center_x_m: source.center_x_m,
        target_center_x_m: target.center_x_m,
    })
}

fn acceleration2(value: Vec2) -> Acceleration2 {
    Acceleration2 {
        x_mps2: value.x,
        y_mps2: value.y,
    }
}

fn command_saturated(command: Command, max_tilt_rad: f64) -> bool {
    command.throttle_frac >= 1.0 - 1e-12
        || command.target_attitude_rad.abs() >= max_tilt_rad - 1e-12
}

fn evidence_scope(scenario_path: &Path, program_path: &Path) -> Result<EvidenceScope, String> {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let root = manifest_dir.join("../..");
    let source_relatives = [
        "examples/coast-ignite-policy/examples/velocity_probe.rs",
        "pd-control/src/arrival_actuation.rs",
        "pd-control/src/transfer/mod.rs",
        "pd-control/src/transfer/config.rs",
        "pd-run/src/agent.rs",
        "pd-run/src/episode.rs",
        "pd-eval/src/episode.rs",
        "pd-core/src/sim.rs",
    ];
    let sources = source_relatives
        .iter()
        .map(|path| root.join(path))
        .collect();
    let inputs = vec![
        fs::canonicalize(scenario_path).map_err(|e| e.to_string())?,
        fs::canonicalize(program_path).map_err(|e| e.to_string())?,
    ];
    Ok(EvidenceScope { sources, inputs })
}

fn reconstruction_proof(
    original: &BoundedAgentRunArtifactsV1,
    reconstructed: &BoundedAgentRunArtifactsV1,
    original_trace: &[TraceRow],
    reconstructed_trace: &[TraceRow],
    descriptor_matches: bool,
) -> Result<ReconstructionProof, String> {
    let original_actions = &original.episode.run.actions;
    let reconstructed_actions = &reconstructed.episode.run.actions;
    let original_hash = command_tape_sha256(original_actions);
    let reconstructed_hash = command_tape_sha256(reconstructed_actions);
    let original_trace_hash =
        sha256(&serde_json::to_vec(original_trace).map_err(|e| e.to_string())?);
    let reconstructed_trace_hash =
        sha256(&serde_json::to_vec(reconstructed_trace).map_err(|e| e.to_string())?);
    let frame_updates_match = original.controller_updates.len()
        == reconstructed.controller_updates.len()
        && original
            .controller_updates
            .iter()
            .zip(&reconstructed.controller_updates)
            .all(|(a, b)| {
                a.sim_time_s == b.sim_time_s
                    && a.physics_step == b.physics_step
                    && a.controller_update_index == b.controller_update_index
                    && a.frame == b.frame
            });
    Ok(ReconstructionProof {
        descriptor_matches: descriptor_matches && original.descriptor == reconstructed.descriptor,
        command_tape_matches: original_actions == reconstructed_actions,
        controller_update_frames_match: frame_updates_match,
        complete_episode_artifacts_match: original.episode == reconstructed.episode,
        trace_matches: original_trace == reconstructed_trace,
        original_command_tape_sha256: original_hash,
        reconstructed_command_tape_sha256: reconstructed_hash,
        original_trace_sha256: original_trace_hash,
        reconstructed_trace_sha256: reconstructed_trace_hash,
        reconstructed_outcome: outcome_summary(&reconstructed.episode),
    })
}

/// Matches the game-side `<Qdd` digest: physics step, throttle fraction, and
/// target attitude in radians, packed little-endian for each action.
fn command_tape_sha256(actions: &[ActionLogEntry]) -> String {
    let mut digest = Sha256::new();
    for action in actions {
        digest.update(action.physics_step.to_le_bytes());
        digest.update(action.command.throttle_frac.to_le_bytes());
        digest.update(action.command.target_attitude_rad.to_le_bytes());
    }
    format!("{:x}", digest.finalize())
}

fn first_terminal_tick(trace: &[TraceRow]) -> Option<u64> {
    trace
        .iter()
        .find(|row| row.native_phase == "terminal")
        .map(|row| row.physics_step)
}

fn outcome_summary(episode: &BoundedRunArtifactsV1) -> OutcomeSummary {
    let final_state = &episode.final_state;
    let manifest = &episode.run.manifest;
    OutcomeSummary {
        stop: episode.stop,
        failure: episode.failure.clone(),
        physical_outcome: manifest.physical_outcome.clone(),
        mission_outcome: manifest.mission_outcome.clone(),
        end_reason: manifest.end_reason.clone(),
        sim_time_s: final_state.sim_time_s,
        final_physics_tick: final_state.physics_step,
        position_m: final_state.position_m,
        velocity_mps: final_state.velocity_mps,
        fuel_remaining_kg: manifest.summary.fuel_remaining_kg,
        fuel_used_kg: manifest.summary.fuel_used_kg,
        command_count: episode.run.actions.len(),
    }
}

fn replay_three_times(
    context: &RunContext,
    execution: &BoundedAgentRunArtifactsV1,
    terminal_tick: Option<u64>,
) -> Vec<NeutralReplayProof> {
    (1..=3)
        .map(|replay_index| {
            let mut guard = AllowAllBoundedRunGuard;
            match replay_simulation_bounded(
                context,
                &execution.descriptor.implementation,
                &execution.episode.run.actions,
                execution.episode.limits,
                &mut guard,
            ) {
                Ok(replay) => {
                    let exact = replay == execution.episode;
                    NeutralReplayProof {
                        replay_index,
                        status: if exact {
                            "exact_match".to_owned()
                        } else {
                            "mismatch".to_owned()
                        },
                        exact_episode_match: exact,
                        terminal_tick,
                        final_physics_tick: Some(replay.final_state.physics_step),
                        outcome: Some(outcome_summary(&replay)),
                        error: None,
                    }
                }
                Err(error) => NeutralReplayProof {
                    replay_index,
                    status: "error".to_owned(),
                    exact_episode_match: false,
                    terminal_tick,
                    final_physics_tick: None,
                    outcome: None,
                    error: Some(error.to_string()),
                },
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use pd_core::{EvaluationGoal, LandingPadSpec, MissionSpec, TerrainDefinition};

    fn transfer_scenario() -> ScenarioSpec {
        let mut scenario: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        scenario.id = "velocity_probe_test_route".to_owned();
        scenario.sim.max_time_s = 90.0;
        scenario.world.terrain = TerrainDefinition::Heightfield {
            points_m: vec![Vec2::new(-1_000.0, 0.0), Vec2::new(200.0, 0.0)],
        };
        scenario.world.landing_pads = vec![
            LandingPadSpec {
                id: "source".to_owned(),
                center_x_m: -800.0,
                surface_y_m: 0.0,
                width_m: 36.0,
            },
            LandingPadSpec {
                id: "target".to_owned(),
                center_x_m: 0.0,
                surface_y_m: 0.0,
                width_m: 36.0,
            },
        ];
        scenario.initial_state.position_m =
            Vec2::new(-800.0, scenario.vehicle.geometry.touchdown_base_offset_m);
        scenario.initial_state.velocity_mps = Vec2::new(0.0, 0.0);
        scenario.initial_state.attitude_rad = 0.0;
        scenario.initial_state.angular_rate_radps = 0.0;
        scenario.mission = MissionSpec {
            transfer_route: Some(pd_core::TransferRouteSpec {
                source_pad_id: "source".to_owned(),
                target_pad_id: "target".to_owned(),
                route_angle_deg: 0.0,
                route_radius_m: 800.0,
                waypoints: Vec::new(),
            }),
            goal: EvaluationGoal::LandingOnPad {
                target_pad_id: "target".to_owned(),
            },
        };
        scenario
    }

    #[test]
    fn program_windows_require_ordered_command_boundaries_and_bounded_values() {
        let scenario = transfer_scenario();
        let ctx = RunContext::from_scenario(&scenario).unwrap();
        let limits = scenario_horizon_limits(&ctx).unwrap();
        let valid = Program {
            pulses: vec![PulseSpec {
                tick: 480,
                end_tick: 600,
                delta_along_mps: 6.0,
                delta_up_mps: -3.0,
            }],
            cap: Some(ThrottleCapSpec {
                tick: 660,
                end_tick: 840,
                max_throttle_frac: 0.55,
            }),
        };
        assert!(validate_program(&valid, limits).is_ok());

        let mut odd_tick = valid.clone();
        odd_tick.pulses[0].tick = 481;
        assert!(validate_program(&odd_tick, limits).is_err());

        let mut reversed = valid.clone();
        reversed.pulses[0].end_tick = reversed.pulses[0].tick;
        assert!(validate_program(&reversed, limits).is_err());

        let mut invalid_delta = valid.clone();
        invalid_delta.pulses[0].delta_along_mps = MAX_ABS_VELOCITY_DELTA_MPS + 1.0;
        assert!(validate_program(&invalid_delta, limits).is_err());

        let mut invalid_cap = valid;
        invalid_cap.cap.as_mut().unwrap().max_throttle_frac = 1.01;
        assert!(validate_program(&invalid_cap, limits).is_err());
    }

    #[test]
    fn no_intervention_returns_native_command_verbatim_and_initial_boost_request_skips() {
        let scenario = transfer_scenario();
        let context = RunContext::from_scenario(&scenario).unwrap();
        let observation = pd_core::SimulationState::new(&context)
            .unwrap()
            .build_observation(&context);
        let controller_spec = ControllerSpec::TransferPdgV1 {
            config: pd_control::TransferPdgControllerConfig::default(),
        };
        let mut native = controller_spec.instantiate().unwrap();
        native.reset(&context);
        let native_frame = native.update(&context, &observation);

        let mut ordinary = VelocityProbeAgent::new(
            &scenario,
            Program {
                pulses: Vec::new(),
                cap: None,
            },
            controller_spec.clone(),
        )
        .unwrap();
        let ordinary_frame = ordinary.update((&context).into(), &observation).unwrap();
        assert_eq!(ordinary_frame.command, native_frame.command);
        assert_eq!(
            ordinary.trace[0].native_proposed_command,
            ordinary.trace[0].final_command
        );

        let mut missed = VelocityProbeAgent::new(
            &scenario,
            Program {
                pulses: vec![PulseSpec {
                    tick: 0,
                    end_tick: 2,
                    delta_along_mps: 6.0,
                    delta_up_mps: -3.0,
                }],
                cap: None,
            },
            controller_spec,
        )
        .unwrap();
        let missed_frame = missed.update((&context).into(), &observation).unwrap();
        assert_eq!(missed_frame.command, native_frame.command);
        assert!(!missed.trace[0].pulse_active);
        assert_eq!(
            missed.pulse_states[0].status.as_deref(),
            Some("skipped_ineligible_native_phase")
        );
    }
}
