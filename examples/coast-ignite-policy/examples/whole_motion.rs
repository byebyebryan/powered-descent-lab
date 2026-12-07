//! Research-only whole-flight velocity agent host.
//!
//! At physics step zero and every sixty steps, the host asks for a held
//! absolute world-velocity target (`[vx, vy]`) or `null` for engine-off upright
//! coast. Native commands continue at the scenario's 60 Hz control cadence.

use std::fs::{self, OpenOptions};
use std::io::{self, BufWriter, Write};
use std::path::{Path, PathBuf};

use pd_control::arrival_actuation::{ArrivalActuationProfile, allocate_arrival_acceleration};
use pd_control::{
    Controller, CoordinatedBrakingSample, SettledCenteringSample, TerminalPdgController,
    TransferPdgController,
};
use pd_core::{
    ActionLogEntry, AllowAllBoundedRunGuard, BoundedGuardFailureV1, BoundedRunArtifactsV1,
    BoundedRunGuard, BoundedRunLimitsV1, Command, EvaluationGoal, IncomingContactV1, Observation,
    RunContext, ScenarioSpec, SimulationState, SimulationStateSnapshotV1, Vec2,
    replay_simulation_bounded,
};
use pd_eval::{EpisodeEvaluationV1, EvidenceScope, evaluate_agent};
use pd_missions::sha256;
use pd_run::{
    Agent, AgentDescriptorV1, AgentFrame, BoundedAgentRunArtifactsV1, MissionView, run_agent,
    scenario_horizon_limits,
};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

const IMPLEMENTATION: &str = "whole_motion_velocity_agent_v1";
const PHYSICS_HZ: u32 = 120;
const CONTROL_HZ: u32 = 60;
const CONTROL_INTERVAL_STEPS: u64 = 2;
const REQUEST_INTERVAL_STEPS: u64 = 60;
const RESPONSE_TIME_S: f64 = 1.25;
const MAX_ABS_REQUESTED_VELOCITY_MPS: f64 = 65.0;
const MAX_TILT_RAD: f64 = 0.75;

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
struct DecisionRequest {
    tick: u64,
    request: Option<[f64; 2]>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
struct TraceRow {
    tick: u64,
    request: Option<[f64; 2]>,
    command: Command,
    obs: Observation,
    owner: String,
    geometry_limited: bool,
    fuel_limited: bool,
}

#[derive(Clone, Debug, Serialize)]
struct CaptureDocument {
    scenario: ScenarioSpec,
    scenario_sha256: String,
    evaluation: EpisodeEvaluationV1,
    trace: Vec<TraceRow>,
    proof: ProofRecord,
    command_sha256: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    handoff: Option<HandoffEvidence>,
    #[serde(skip_serializing_if = "Option::is_none")]
    late_braking: Option<LateBrakingEvidence>,
    #[serde(skip_serializing_if = "Option::is_none")]
    settled_centering: Option<SettledCenteringEvidence>,
    #[serde(skip_serializing_if = "Option::is_none")]
    comparison_boundary: Option<HandoffBoundary>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum HandoffArm {
    Learner,
    Script,
    Terminal,
    Transfer,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct HandoffSpec {
    branch_tick: Option<u64>,
    arm: HandoffArm,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    live: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    late_braking: Option<LateBrakingSpec>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    comparison_tick: Option<u64>,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    settled_centering_live: bool,
}

impl HandoffSpec {
    fn validate(self, limits: BoundedRunLimitsV1, scenario: &ScenarioSpec) -> Result<(), String> {
        if self.settled_centering_live
            && (self.arm != HandoffArm::Terminal || self.late_braking.is_some())
        {
            return Err("live settled centering requires standalone Terminal PDG without a fixed intervention".into());
        }
        if let Some(late) = self.late_braking
            && (self.arm != HandoffArm::Terminal
                || late.branch_tick == 0
                || !late.branch_tick.is_multiple_of(REQUEST_INTERVAL_STEPS)
                || late.branch_tick >= limits.command_coverage_end_physics_step
                || self
                    .branch_tick
                    .is_some_and(|start| start >= late.branch_tick))
        {
            return Err(
                "late braking requires a later request boundary under standalone Terminal PDG"
                    .into(),
            );
        }
        if (self.settled_centering_live
            || self
                .late_braking
                .is_some_and(|late| late.mode == LateBrakingMode::SettledCentering))
            && scenario
                .world
                .terrain
                .points()
                .windows(2)
                .any(|points| points[0].y != points[1].y)
        {
            return Err("the settled centering experiment requires flat terrain".into());
        }
        if let Some(tick) = self.comparison_tick
            && (tick == 0
                || !tick.is_multiple_of(REQUEST_INTERVAL_STEPS)
                || self.late_braking.is_none_or(|late| tick > late.branch_tick))
        {
            return Err(
                "comparison tick must be a request boundary at or before the intervention".into(),
            );
        }
        if self.live {
            return (self.arm == HandoffArm::Terminal && self.branch_tick.is_none())
                .then_some(())
                .ok_or_else(|| {
                    "live handoff requires the terminal arm without a fixed tick".into()
                });
        }
        if self.arm == HandoffArm::Transfer {
            return (self.branch_tick == Some(0) && scenario.mission.transfer_route.is_some())
                .then_some(())
                .ok_or_else(|| "native transfer requires a launch route at tick zero".into());
        }
        match self.branch_tick {
            Some(tick)
                if tick.is_multiple_of(REQUEST_INTERVAL_STEPS)
                    && tick < limits.command_coverage_end_physics_step
                    && (tick > 0 || self.arm == HandoffArm::Terminal) =>
            {
                Ok(())
            }
            None if self.arm == HandoffArm::Learner => Ok(()),
            _ => Err("invalid handoff tick for this arm or episode horizon".into()),
        }
    }

    fn native_owner(self, observation: &Observation) -> Option<HandoffArm> {
        let tick = observation.physics_step;
        match self.arm {
            HandoffArm::Terminal if self.live && live_terminal_boundary(observation) => {
                Some(self.arm)
            }
            HandoffArm::Terminal | HandoffArm::Transfer
                if self
                    .branch_tick
                    .is_some_and(|branch_tick| tick >= branch_tick) =>
            {
                Some(self.arm)
            }
            _ => None,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum LateBrakingMode {
    Measure,
    SuppressCenterward,
    SettledCentering,
    Script,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct LateBrakingSpec {
    branch_tick: u64,
    mode: LateBrakingMode,
}

#[derive(Clone, Debug, Serialize)]
struct LateBrakingEvidence {
    spec: LateBrakingSpec,
    boundary: HandoffBoundary,
    frames: Vec<CoordinatedBrakingSample>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
struct SettledCenteringEvidence {
    late_suppression_tick: Option<u64>,
    samples: Vec<SettledCenteringSample>,
}

fn live_terminal_boundary(observation: &Observation) -> bool {
    let tick = observation.physics_step;
    tick >= REQUEST_INTERVAL_STEPS
        && tick.is_multiple_of(REQUEST_INTERVAL_STEPS)
        && observation.velocity_mps.y < 0.0
        && (12.0..=60.0).contains(&observation.touchdown_clearance_m)
        && observation.target_dx_m.abs() <= 60.0
        && observation.height_above_target_m > 8.0
}

#[derive(Clone, Debug, Serialize)]
struct HandoffEvidence {
    spec: HandoffSpec,
    boundary: Option<HandoffBoundary>,
}

#[derive(Clone, Debug, Serialize)]
struct HandoffBoundary {
    observation: Observation,
    state: SimulationStateSnapshotV1,
    prefix_command_sha256: String,
}

#[derive(Clone, Debug, Serialize)]
struct ProofRecord {
    integrity: bool,
    complete_replay: bool,
    reconstruction: bool,
    neutral_replays: [bool; 3],
}

#[derive(Clone, Debug)]
enum RequestSource {
    Interactive,
    Replay {
        decisions: Vec<DecisionRequest>,
        next: usize,
    },
}

#[derive(Clone, Copy, Debug)]
struct SelectedCommand {
    command: Command,
    owner: &'static str,
    geometry_limited: bool,
    fuel_limited: bool,
}

enum NativeController {
    Terminal(Box<TerminalPdgController>),
    Transfer(Box<TransferPdgController>),
}

struct WholeMotionAgent {
    context: RunContext,
    descriptor: AgentDescriptorV1,
    source: RequestSource,
    stdin: io::Stdin,
    active_request: Option<[f64; 2]>,
    decisions: Vec<DecisionRequest>,
    trace: Vec<TraceRow>,
    handoff: Option<HandoffSpec>,
    native: Option<NativeController>,
    native_start_tick: Option<u64>,
    live_centering_start_tick: Option<u64>,
    late_braking_frames: Vec<CoordinatedBrakingSample>,
    settled_centering: SettledCenteringEvidence,
}

impl WholeMotionAgent {
    fn interactive(context: &RunContext) -> Result<Self, String> {
        Self::new(context, RequestSource::Interactive)
    }

    fn replay(context: &RunContext, decisions: Vec<DecisionRequest>) -> Result<Self, String> {
        Self::new(context, RequestSource::Replay { decisions, next: 0 })
    }

    fn new(context: &RunContext, source: RequestSource) -> Result<Self, String> {
        let descriptor = AgentDescriptorV1 {
            schema_version: 1,
            implementation: IMPLEMENTATION.to_owned(),
            configuration: serde_json::json!({
                "request_protocol": "null_or_absolute_world_velocity_pair_mps",
                "request_bounds_mps": [-MAX_ABS_REQUESTED_VELOCITY_MPS, MAX_ABS_REQUESTED_VELOCITY_MPS],
                "request_interval_physics_steps": REQUEST_INTERVAL_STEPS,
                "physics_hz": PHYSICS_HZ,
                "controller_hz": CONTROL_HZ,
                "response_time_s": RESPONSE_TIME_S,
                "max_tilt_rad": MAX_TILT_RAD,
                "allocator_profile": "native_pair_v2",
                "native_phase_or_route_guidance": false,
            }),
            checkpoint_sha256: None,
        };
        descriptor.validate()?;
        Ok(Self {
            context: context.clone(),
            descriptor,
            source,
            stdin: io::stdin(),
            active_request: None,
            decisions: Vec::new(),
            trace: Vec::new(),
            handoff: None,
            native: None,
            native_start_tick: None,
            live_centering_start_tick: None,
            late_braking_frames: Vec::new(),
            settled_centering: SettledCenteringEvidence::default(),
        })
    }

    fn with_handoff(mut self, handoff: Option<HandoffSpec>) -> Self {
        if let Some(spec) = handoff {
            self.descriptor.configuration["handoff"] = serde_json::json!(spec);
            if spec.arm == HandoffArm::Terminal {
                self.descriptor.configuration["terminal_pdg"] =
                    serde_json::json!(TerminalPdgController::default().resolved_configuration());
            }
            self.descriptor.configuration["native_phase_or_route_guidance"] = serde_json::json!(
                matches!(spec.arm, HandoffArm::Terminal | HandoffArm::Transfer)
            );
        }
        self.handoff = handoff;
        self
    }

    fn next_request(
        &mut self,
        tick: u64,
        observation: &Observation,
    ) -> Result<Option<[f64; 2]>, String> {
        let request = match &mut self.source {
            RequestSource::Interactive => {
                write_observation_line(observation)?;
                read_request_line(&mut self.stdin, tick)?
            }
            RequestSource::Replay { decisions, next } => {
                let Some(decision) = decisions.get(*next) else {
                    return Err(format!(
                        "reconstruction request tape ended before physics step {tick}"
                    ));
                };
                if decision.tick != tick {
                    return Err(format!(
                        "reconstruction request tick mismatch: expected {}, observed {tick}",
                        decision.tick
                    ));
                }
                *next += 1;
                decision.request
            }
        };
        self.decisions.push(DecisionRequest { tick, request });
        Ok(request)
    }

    fn consumed_replay_decisions(&self) -> Option<usize> {
        match &self.source {
            RequestSource::Interactive => None,
            RequestSource::Replay { next, .. } => Some(*next),
        }
    }

    fn live_centering_spec(&self) -> Option<LateBrakingSpec> {
        self.live_centering_start_tick
            .map(|branch_tick| LateBrakingSpec {
                branch_tick,
                mode: LateBrakingMode::SettledCentering,
            })
    }
}

impl Agent for WholeMotionAgent {
    fn descriptor(&self) -> AgentDescriptorV1 {
        self.descriptor.clone()
    }

    fn reset(&mut self, _mission: MissionView<'_>) -> Result<(), String> {
        self.active_request = None;
        self.native = None;
        self.native_start_tick = None;
        self.live_centering_start_tick = None;
        self.late_braking_frames.clear();
        self.settled_centering = SettledCenteringEvidence::default();
        self.decisions.clear();
        self.trace.clear();
        if let RequestSource::Replay { next, .. } = &mut self.source {
            *next = 0;
        }
        Ok(())
    }

    fn update(
        &mut self,
        _mission: MissionView<'_>,
        observation: &Observation,
    ) -> Result<AgentFrame, String> {
        let tick = observation.physics_step;
        if !tick.is_multiple_of(CONTROL_INTERVAL_STEPS) {
            return Err(format!(
                "native callback arrived off the 60 Hz boundary at physics step {tick}"
            ));
        }
        if self.native.is_none()
            && let Some(owner) = self.handoff.and_then(|spec| spec.native_owner(observation))
        {
            let native = match owner {
                HandoffArm::Terminal => {
                    let mut terminal = Box::<TerminalPdgController>::default();
                    terminal.reset(&self.context);
                    NativeController::Terminal(terminal)
                }
                HandoffArm::Transfer => {
                    let mut transfer = Box::<TransferPdgController>::default();
                    transfer.reset(&self.context);
                    NativeController::Transfer(transfer)
                }
                _ => unreachable!("only native arms can own the handoff"),
            };
            self.native = Some(native);
            self.native_start_tick = Some(tick);
        }
        if self.handoff.is_some_and(|spec| spec.settled_centering_live)
            && self.live_centering_start_tick.is_none()
            && self.native_start_tick.is_some_and(|start| start < tick)
            && tick.is_multiple_of(REQUEST_INTERVAL_STEPS)
            && observation.velocity_mps.y < 0.0
            && observation.touchdown_clearance_m > 0.0
            && observation.touchdown_clearance_m <= 24.0
        {
            self.live_centering_start_tick = Some(tick);
        }
        let late = self
            .handoff
            .and_then(|spec| spec.late_braking)
            .or_else(|| self.live_centering_spec())
            .filter(|spec| tick >= spec.branch_tick);
        if let Some(spec) = late
            && tick == spec.branch_tick
            && (self.native_start_tick.is_none_or(|start| start >= tick)
                || observation.velocity_mps.y >= 0.0
                || observation.touchdown_clearance_m <= 0.0)
        {
            return Err(
                "late braking boundary is outside descending standalone native flight".into(),
            );
        }
        if let Some(native) = &mut self.native
            && !late.is_some_and(|spec| spec.mode == LateBrakingMode::Script)
        {
            let (frame, owner) = match native {
                NativeController::Terminal(terminal) => {
                    let frame = if let Some(spec) = late {
                        let (frame, coordinated) = if spec.mode == LateBrakingMode::SettledCentering
                        {
                            if self.settled_centering.late_suppression_tick.is_none()
                                && tick.is_multiple_of(REQUEST_INTERVAL_STEPS)
                                && observation.velocity_mps.y < 0.0
                                && observation.touchdown_clearance_m > 0.0
                                && observation.touchdown_clearance_m <= 8.0
                            {
                                self.settled_centering.late_suppression_tick = Some(tick);
                            }
                            let (frame, coordinated, sample) = terminal
                                .update_standalone_centering_experiment(
                                    &self.context,
                                    observation,
                                    self.settled_centering.late_suppression_tick.is_some(),
                                );
                            self.settled_centering.samples.extend(sample);
                            (frame, coordinated)
                        } else {
                            terminal.update_standalone_braking_experiment(
                                &self.context,
                                observation,
                                spec.mode == LateBrakingMode::SuppressCenterward,
                            )
                        };
                        self.late_braking_frames.extend(coordinated);
                        frame
                    } else {
                        terminal.update(&self.context, observation)
                    };
                    (frame, "terminal_pdg")
                }
                NativeController::Transfer(transfer) => {
                    (transfer.update(&self.context, observation), "transfer_pdg")
                }
            };
            self.trace.push(TraceRow {
                tick,
                request: None,
                command: frame.command,
                obs: observation.clone(),
                owner: owner.to_owned(),
                geometry_limited: false,
                fuel_limited: false,
            });
            return Ok(frame);
        }
        if tick.is_multiple_of(REQUEST_INTERVAL_STEPS) {
            self.active_request = self.next_request(tick, observation)?;
        }

        let selected = select_command(&self.context, observation, self.active_request)?;
        self.trace.push(TraceRow {
            tick,
            request: self.active_request,
            command: selected.command,
            obs: observation.clone(),
            owner: selected.owner.to_owned(),
            geometry_limited: selected.geometry_limited,
            fuel_limited: selected.fuel_limited,
        });
        Ok(AgentFrame::command_only(selected.command))
    }
}

fn select_command(
    context: &RunContext,
    observation: &Observation,
    request: Option<[f64; 2]>,
) -> Result<SelectedCommand, String> {
    let Some([requested_vx, requested_vy]) = request else {
        return Ok(SelectedCommand {
            command: Command::idle(),
            owner: "coast",
            geometry_limited: false,
            fuel_limited: false,
        });
    };
    let desired_control_acceleration = Vec2::new(
        (requested_vx - observation.velocity_mps.x) / RESPONSE_TIME_S,
        (requested_vy - observation.velocity_mps.y) / RESPONSE_TIME_S + observation.gravity_mps2,
    );
    if !desired_control_acceleration.x.is_finite() || !desired_control_acceleration.y.is_finite() {
        return Err("velocity request produced a non-finite acceleration".to_owned());
    }
    let allocation = allocate_arrival_acceleration(
        context,
        observation,
        desired_control_acceleration,
        MAX_TILT_RAD,
        ArrivalActuationProfile::NativePairV2,
    )?;
    Ok(SelectedCommand {
        command: allocation.command,
        owner: "tracker",
        geometry_limited: allocation.geometry_limited,
        fuel_limited: allocation.fuel_limited,
    })
}

fn parse_request_line(line: &str, tick: u64) -> Result<Option<[f64; 2]>, String> {
    let value: Value = serde_json::from_str(line)
        .map_err(|error| format!("invalid request JSON at physics step {tick}: {error}"))?;
    if value.is_null() {
        return Ok(None);
    }
    let Some(values) = value.as_array() else {
        return Err(format!(
            "request at physics step {tick} must be null or a two-number array"
        ));
    };
    if values.len() != 2 {
        return Err(format!(
            "request at physics step {tick} must contain exactly [vx, vy]"
        ));
    }
    let vx = values[0]
        .as_f64()
        .ok_or_else(|| format!("request vx at physics step {tick} must be a finite number"))?;
    let vy = values[1]
        .as_f64()
        .ok_or_else(|| format!("request vy at physics step {tick} must be a finite number"))?;
    if !vx.is_finite()
        || !vy.is_finite()
        || vx.abs() > MAX_ABS_REQUESTED_VELOCITY_MPS
        || vy.abs() > MAX_ABS_REQUESTED_VELOCITY_MPS
    {
        return Err(format!(
            "request at physics step {tick} must be finite and each velocity must be within ±{MAX_ABS_REQUESTED_VELOCITY_MPS} m/s"
        ));
    }
    Ok(Some([vx, vy]))
}

fn read_request_line(stdin: &mut io::Stdin, tick: u64) -> Result<Option<[f64; 2]>, String> {
    let mut line = String::new();
    let bytes_read = stdin
        .read_line(&mut line)
        .map_err(|error| format!("reading request at physics step {tick}: {error}"))?;
    if bytes_read == 0 {
        return Err(format!(
            "stdin ended before an accepted request at physics step {tick}"
        ));
    }
    parse_request_line(&line, tick)
}

fn write_observation_line(observation: &Observation) -> Result<(), String> {
    let stdout = io::stdout();
    let mut output = stdout.lock();
    serde_json::to_writer(
        &mut output,
        &serde_json::json!({
            "type": "observe",
            "observation": observation,
        }),
    )
    .map_err(|error| format!("serializing observation: {error}"))?;
    output
        .write_all(b"\n")
        .and_then(|()| output.flush())
        .map_err(|error| format!("writing observation: {error}"))
}

fn validate_scenario(scenario: &ScenarioSpec, context: &RunContext) -> Result<(), String> {
    if scenario.sim.physics_hz != PHYSICS_HZ
        || scenario.sim.controller_hz != CONTROL_HZ
        || context.sim.control_interval_steps() != CONTROL_INTERVAL_STEPS
    {
        return Err("whole_motion supports only 120 Hz physics and 60 Hz control".to_owned());
    }
    if !matches!(scenario.mission.goal, EvaluationGoal::LandingOnPad { .. }) {
        return Err("whole_motion supports pad-landing goals only".to_owned());
    }
    Ok(())
}

fn evidence_scope(scenario_path: &Path, handoff_path: Option<&Path>) -> EvidenceScope {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let root = manifest_dir.join("../..");
    let mut sources: Vec<_> = [
        "examples/coast-ignite-policy/examples/whole_motion.rs",
        "pd-control/src/arrival_actuation.rs",
        "pd-control/src/guidance.rs",
        "pd-control/src/poly_landing/mod.rs",
        "pd-control/src/poly_landing/actuation.rs",
        "pd-run/src/agent.rs",
        "pd-run/src/episode.rs",
        "pd-eval/src/episode.rs",
        "pd-eval/src/evidence.rs",
        "pd-core/src/model.rs",
        "pd-core/src/sim.rs",
        "pd-core/src/bounded_run.rs",
        "pd-missions/src/lib.rs",
    ]
    .iter()
    .map(|path| root.join(path))
    .collect();
    if handoff_path.is_some() {
        sources.extend(
            [
                "pd-control/src/terminal",
                "pd-control/src/transfer",
                "pd-eval/src",
                "pd-core/src",
                "pd-run/src",
            ]
            .map(|path| root.join(path)),
        );
    }
    EvidenceScope {
        sources,
        inputs: std::iter::once(scenario_path)
            .chain(handoff_path)
            .map(Path::to_owned)
            .collect(),
    }
}

fn command_sha256(actions: &[ActionLogEntry]) -> String {
    let mut digest = Sha256::new();
    for action in actions {
        digest.update(action.physics_step.to_le_bytes());
        digest.update(action.command.throttle_frac.to_le_bytes());
        digest.update(action.command.target_attitude_rad.to_le_bytes());
    }
    format!("{:x}", digest.finalize())
}

fn trace_matches_execution(trace: &[TraceRow], execution: &BoundedAgentRunArtifactsV1) -> bool {
    let actions = &execution.episode.run.actions;
    let updates = &execution.controller_updates;
    trace.len() == actions.len()
        && trace.len() == updates.len()
        && trace
            .iter()
            .zip(actions)
            .zip(updates)
            .all(|((row, action), update)| {
                row.tick == action.physics_step
                    && row.tick == row.obs.physics_step
                    && row.obs.sim_time_s == action.sim_time_s
                    && row.command == action.command
                    && row.tick == update.physics_step
                    && row.command == update.frame.command
            })
}

fn reconstruction_passed(
    scenario: &ScenarioSpec,
    context: &RunContext,
    limits: BoundedRunLimitsV1,
    evaluation: &EpisodeEvaluationV1,
    original_agent: &WholeMotionAgent,
) -> Result<bool, String> {
    let decision_count = original_agent.decisions.len();
    let mut agent = WholeMotionAgent::replay(context, original_agent.decisions.clone())?
        .with_handoff(original_agent.handoff);
    let reconstructed =
        run_agent(context, &mut agent, limits).map_err(|error| error.to_string())?;
    let consumed = agent.consumed_replay_decisions() == Some(decision_count);
    let original = &evaluation.execution;
    let command_tape_matches = original.episode.run.actions == reconstructed.episode.run.actions;
    let frame_updates_match = original.controller_updates.len()
        == reconstructed.controller_updates.len()
        && original
            .controller_updates
            .iter()
            .zip(&reconstructed.controller_updates)
            .all(|(left, right)| {
                left.sim_time_s == right.sim_time_s
                    && left.physics_step == right.physics_step
                    && left.controller_update_index == right.controller_update_index
                    && left.frame == right.frame
            });
    Ok(consumed
        && evaluation.scenario == *scenario
        && original.descriptor == reconstructed.descriptor
        && command_tape_matches
        && frame_updates_match
        && original.episode == reconstructed.episode
        && original_agent.trace == agent.trace
        && original_agent.late_braking_frames == agent.late_braking_frames
        && original_agent.settled_centering == agent.settled_centering
        && original_agent.native_start_tick == agent.native_start_tick
        && original_agent.live_centering_start_tick == agent.live_centering_start_tick
        && trace_matches_execution(&original_agent.trace, original)
        && trace_matches_execution(&agent.trace, &reconstructed))
}

struct BoundaryReplay {
    tick: u64,
    state: Option<SimulationStateSnapshotV1>,
}

impl BoundaryReplay {
    fn observe(&mut self, state: &SimulationState) {
        if state.physics_step == self.tick {
            self.state = Some(SimulationStateSnapshotV1::from_state(state));
        }
    }
}

impl BoundedRunGuard for BoundaryReplay {
    fn initial(
        &mut self,
        _context: &RunContext,
        state: &SimulationState,
    ) -> Result<(), BoundedGuardFailureV1> {
        self.observe(state);
        Ok(())
    }

    fn after_transition(
        &mut self,
        _context: &RunContext,
        state: &SimulationState,
        _incoming_contact: Option<&IncomingContactV1>,
    ) -> Result<(), BoundedGuardFailureV1> {
        self.observe(state);
        Ok(())
    }
}

fn handoff_evidence(
    spec: HandoffSpec,
    native_start_tick: Option<u64>,
    context: &RunContext,
    execution: &BoundedAgentRunArtifactsV1,
    trace: &[TraceRow],
) -> Result<HandoffEvidence, String> {
    let boundary_tick = if spec.live {
        native_start_tick
    } else {
        spec.branch_tick
    };
    let boundary = boundary_evidence(boundary_tick, context, execution, trace)?;
    Ok(HandoffEvidence { spec, boundary })
}

fn boundary_evidence(
    boundary_tick: Option<u64>,
    context: &RunContext,
    execution: &BoundedAgentRunArtifactsV1,
    trace: &[TraceRow],
) -> Result<Option<HandoffBoundary>, String> {
    let boundary = if let Some(tick) = boundary_tick
        && let Some(row) = trace.iter().find(|row| row.tick == tick)
    {
        let mut guard = BoundaryReplay { tick, state: None };
        let episode = &execution.episode;
        let replay = replay_simulation_bounded(
            context,
            &execution.descriptor.implementation,
            &episode.run.actions,
            episode.limits,
            &mut guard,
        )
        .map_err(|error| error.to_string())?;
        if replay != *episode {
            return Err("handoff command replay disagrees with accepted execution".into());
        }
        let state = guard.state.ok_or("handoff replay did not reach boundary")?;
        if state.to_simulation_state().build_observation(context) != row.obs {
            return Err("handoff replay observation differs at pre-command boundary".into());
        }
        let prefix_end = episode
            .run
            .actions
            .partition_point(|action| action.physics_step < tick);
        Some(HandoffBoundary {
            observation: row.obs.clone(),
            state,
            prefix_command_sha256: command_sha256(&episode.run.actions[..prefix_end]),
        })
    } else {
        None
    };
    Ok(boundary)
}

fn neutral_replays(
    context: &RunContext,
    execution: &BoundedRunArtifactsV1,
    implementation: &str,
) -> [bool; 3] {
    std::array::from_fn(|_| {
        let mut guard = AllowAllBoundedRunGuard;
        replay_simulation_bounded(
            context,
            implementation,
            &execution.run.actions,
            execution.limits,
            &mut guard,
        )
        .is_ok_and(|replay| replay == *execution)
    })
}

fn main() {
    if let Err(error) = run() {
        eprintln!("whole_motion: {error}");
        std::process::exit(1);
    }
}

fn run() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().collect();
    if !(3..=4).contains(&args.len()) {
        return Err("usage: whole_motion SCENARIO.json NEW_CAPTURE.json [HANDOFF.json]".into());
    }
    let scenario_path = PathBuf::from(&args[1]);
    let output_path = PathBuf::from(&args[2]);
    match fs::symlink_metadata(&output_path) {
        Ok(_) => {
            return Err(format!(
                "create-only output already exists: {}",
                output_path.display()
            )
            .into());
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => {}
        Err(error) => return Err(error.into()),
    }
    let output_parent = output_path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    if !output_parent.is_dir() {
        return Err(format!(
            "output parent is not an existing directory: {}",
            output_parent.display()
        )
        .into());
    }

    let scenario_bytes = fs::read(&scenario_path)?;
    let scenario: ScenarioSpec = serde_json::from_slice(&scenario_bytes)?;
    let context = RunContext::from_scenario(&scenario)?;
    validate_scenario(&scenario, &context)?;
    let limits = scenario_horizon_limits(&context)?;
    let handoff_path = args.get(3).map(Path::new);
    let handoff: Option<HandoffSpec> = handoff_path
        .map(|path| {
            fs::read(path)
                .and_then(|bytes| serde_json::from_slice(&bytes).map_err(io::Error::other))
        })
        .transpose()?;
    if let Some(spec) = handoff {
        spec.validate(limits, &scenario)?;
    }
    let mut agent = WholeMotionAgent::interactive(&context)?.with_handoff(handoff);
    let evaluation = evaluate_agent(
        &scenario,
        &mut agent,
        limits,
        &evidence_scope(&scenario_path, handoff_path),
    )
    .map_err(io::Error::other)?;

    if let Some(failure) = &evaluation.execution.episode.failure {
        return Err(format!(
            "execution stopped before an accepted capture at physics step {}: {}",
            failure.boundary_physics_step, failure.reason
        )
        .into());
    }

    let comparison_boundary = if let Some(tick) = handoff.and_then(|spec| spec.comparison_tick) {
        if agent.native_start_tick.is_none_or(|start| start >= tick) {
            return Err("comparison boundary requires warm native ownership".into());
        }
        Some(
            boundary_evidence(Some(tick), &context, &evaluation.execution, &agent.trace)?
                .ok_or("flight ended before the requested comparison boundary")?,
        )
    } else {
        None
    };
    let late_braking = if let Some(spec) = handoff
        .and_then(|handoff| handoff.late_braking)
        .or_else(|| agent.live_centering_spec())
    {
        let boundary = boundary_evidence(
            Some(spec.branch_tick),
            &context,
            &evaluation.execution,
            &agent.trace,
        )?
        .ok_or("flight ended before the late braking boundary")?;
        Some(LateBrakingEvidence {
            spec,
            boundary,
            frames: agent.late_braking_frames.clone(),
        })
    } else {
        None
    };
    let reconstruction =
        match reconstruction_passed(&scenario, &context, limits, &evaluation, &agent) {
            Ok(passed) => passed,
            Err(error) => {
                eprintln!("whole_motion: reconstruction failed: {error}");
                false
            }
        };
    let neutral = neutral_replays(
        &context,
        &evaluation.execution.episode,
        &evaluation.execution.descriptor.implementation,
    );
    let command_sha256 = command_sha256(&evaluation.execution.episode.run.actions);
    let handoff = handoff
        .map(|spec| {
            handoff_evidence(
                spec,
                agent.native_start_tick,
                &context,
                &evaluation.execution,
                &agent.trace,
            )
        })
        .transpose()?;
    let capture = CaptureDocument {
        scenario,
        scenario_sha256: sha256(&scenario_bytes),
        proof: ProofRecord {
            integrity: evaluation.integrity_passed,
            complete_replay: evaluation.replay.complete_episode_verified,
            reconstruction,
            neutral_replays: neutral,
        },
        trace: agent.trace,
        command_sha256,
        handoff,
        settled_centering: late_braking
            .as_ref()
            .is_some_and(|evidence| evidence.spec.mode == LateBrakingMode::SettledCentering)
            .then_some(agent.settled_centering),
        comparison_boundary,
        late_braking,
        evaluation,
    };
    write_capture_create_only(&output_path, &capture)?;
    write_end_line()?;
    eprintln!(
        "wrote {} (integrity={}, replay={}, reconstruction={}, neutral_replays={:?}, outcome={:?}/{:?}, commands={})",
        output_path.display(),
        capture.proof.integrity,
        capture.proof.complete_replay,
        capture.proof.reconstruction,
        capture.proof.neutral_replays,
        capture
            .evaluation
            .execution
            .episode
            .run
            .manifest
            .physical_outcome,
        capture
            .evaluation
            .execution
            .episode
            .run
            .manifest
            .mission_outcome,
        capture.evaluation.execution.episode.run.actions.len(),
    );
    Ok(())
}

fn write_end_line() -> Result<(), io::Error> {
    let stdout = io::stdout();
    let mut output = stdout.lock();
    output.write_all(b"{\"type\":\"end\"}\n")?;
    output.flush()
}

fn write_capture_create_only(
    path: &Path,
    capture: &CaptureDocument,
) -> Result<(), Box<dyn std::error::Error>> {
    let parent = path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    let file_name = path
        .file_name()
        .ok_or_else(|| format!("output path has no filename: {}", path.display()))?
        .to_string_lossy();
    let mut temp_path = None;
    let mut temp_file = None;
    for nonce in 0..64_u32 {
        let candidate = parent.join(format!(".{file_name}.{}.{}.tmp", std::process::id(), nonce));
        match OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&candidate)
        {
            Ok(file) => {
                temp_path = Some(candidate);
                temp_file = Some(file);
                break;
            }
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(error.into()),
        }
    }
    let temp_path = temp_path.ok_or("could not reserve a temporary capture file")?;
    let mut cleanup = TempCapture {
        path: temp_path.clone(),
    };
    let file = temp_file.expect("temporary path and file are reserved together");
    let mut writer = BufWriter::new(file);
    serde_json::to_writer(&mut writer, capture)?;
    writer.write_all(b"\n")?;
    writer.flush()?;
    writer.get_ref().sync_all()?;
    drop(writer);
    fs::hard_link(&temp_path, path)?;
    fs::remove_file(&temp_path)?;
    cleanup.path.clear();
    Ok(())
}

struct TempCapture {
    path: PathBuf,
}

impl Drop for TempCapture {
    fn drop(&mut self) {
        if !self.path.as_os_str().is_empty() {
            let _ = fs::remove_file(&self.path);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use pd_core::{LandingPadSpec, SimulationState, TerrainDefinition};

    fn fixture() -> (ScenarioSpec, RunContext, Observation) {
        let mut scenario: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        scenario.id = "whole_motion_test".to_owned();
        scenario.sim.physics_hz = PHYSICS_HZ;
        scenario.sim.controller_hz = CONTROL_HZ;
        scenario.mission.transfer_route = None;
        scenario.mission.goal = EvaluationGoal::LandingOnPad {
            target_pad_id: "target".to_owned(),
        };
        scenario.world.terrain = TerrainDefinition::Heightfield {
            points_m: vec![Vec2::new(-1_000.0, 0.0), Vec2::new(1_000.0, 0.0)],
        };
        scenario.world.landing_pads = vec![LandingPadSpec {
            id: "target".to_owned(),
            center_x_m: 0.0,
            surface_y_m: 0.0,
            width_m: 60.0,
        }];
        scenario.initial_state.position_m = Vec2::new(
            0.0,
            600.0 + scenario.vehicle.geometry.touchdown_base_offset_m,
        );
        scenario.initial_state.velocity_mps = Vec2::new(0.0, 0.0);
        let context = RunContext::from_scenario(&scenario).unwrap();
        let state = SimulationState::new(&context).unwrap();
        let observation = state.build_observation(&context);
        (scenario, context, observation)
    }

    #[test]
    fn request_parser_accepts_coast_and_inclusive_velocity_bounds_only() {
        assert_eq!(parse_request_line("null\n", 0).unwrap(), None);
        assert_eq!(
            parse_request_line("[-65,65]\n", 60).unwrap(),
            Some([-65.0, 65.0])
        );
        for invalid in [
            "{}",
            "[1]",
            "[1,2,3]",
            "[65.01,0]",
            "[0,-65.01]",
            "[true,0]",
        ] {
            assert!(
                parse_request_line(invalid, 0).is_err(),
                "accepted {invalid}"
            );
        }
    }

    #[test]
    fn null_action_is_engine_off_upright_and_tracker_uses_gravity_compensation() {
        let (_scenario, context, observation) = fixture();
        let coast = select_command(&context, &observation, None).unwrap();
        assert_eq!(coast.command, Command::idle());
        assert_eq!(coast.owner, "coast");
        assert!(!coast.geometry_limited);
        assert!(!coast.fuel_limited);

        let tracked = select_command(&context, &observation, Some([12.5, -2.5])).unwrap();
        assert_eq!(tracked.owner, "tracker");
        assert!(tracked.command.target_attitude_rad.abs() <= MAX_TILT_RAD + 1e-12);
        assert!(tracked.command.throttle_frac.is_finite());
        assert!((0.0..=1.0).contains(&tracked.command.throttle_frac));
    }

    #[test]
    fn request_cadence_changes_target_every_sixty_physics_steps_and_holds_between() {
        assert!(0_u64.is_multiple_of(REQUEST_INTERVAL_STEPS));
        assert!(!2_u64.is_multiple_of(REQUEST_INTERVAL_STEPS));
        assert!(!58_u64.is_multiple_of(REQUEST_INTERVAL_STEPS));
        assert!(60_u64.is_multiple_of(REQUEST_INTERVAL_STEPS));
        assert!(120_u64.is_multiple_of(REQUEST_INTERVAL_STEPS));

        let (_scenario, context, mut observation) = fixture();
        let decisions = vec![
            DecisionRequest {
                tick: 0,
                request: Some([0.0, 0.0]),
            },
            DecisionRequest {
                tick: 60,
                request: None,
            },
        ];
        let mut agent = WholeMotionAgent::replay(&context, decisions).unwrap();
        let mission = MissionView::from(&context);
        let first = agent.update(mission, &observation).unwrap();
        observation.physics_step = 2;
        observation.sim_time_s = 2.0 / f64::from(PHYSICS_HZ);
        let held = agent.update(mission, &observation).unwrap();
        assert_eq!(first.command, held.command);
        assert_eq!(agent.decisions.len(), 1);
        assert_eq!(agent.trace[0].request, Some([0.0, 0.0]));
        assert_eq!(agent.trace[1].request, Some([0.0, 0.0]));

        observation.physics_step = 60;
        observation.sim_time_s = 0.5;
        let coast = agent.update(mission, &observation).unwrap();
        assert_eq!(coast.command, Command::idle());
        assert_eq!(agent.decisions.len(), 2);
        assert_eq!(agent.trace[2].owner, "coast");
        assert_eq!(agent.consumed_replay_decisions(), Some(2));
    }

    #[test]
    fn live_settled_centering_latches_only_on_a_warm_native_request_boundary() {
        let (_, context, mut observation) = fixture();
        observation.touchdown_clearance_m = 20.0;
        observation.velocity_mps.y = -2.0;
        let mut agent = WholeMotionAgent::replay(&context, Vec::new())
            .unwrap()
            .with_handoff(Some(HandoffSpec {
                branch_tick: Some(0),
                arm: HandoffArm::Terminal,
                live: false,
                late_braking: None,
                comparison_tick: None,
                settled_centering_live: true,
            }));
        let mission = MissionView::from(&context);
        for tick in [0, 2, 60, 120] {
            observation.physics_step = tick;
            observation.sim_time_s = tick as f64 / f64::from(PHYSICS_HZ);
            if tick == 120 {
                observation.touchdown_clearance_m = 7.0;
            }
            agent.update(mission, &observation).unwrap();
            assert_eq!(agent.live_centering_start_tick, (tick >= 60).then_some(60));
        }
        assert_eq!(agent.settled_centering.late_suppression_tick, Some(120));
        agent.reset(mission).unwrap();
        assert!(agent.live_centering_start_tick.is_none());
        assert!(agent.settled_centering.late_suppression_tick.is_none());
    }

    #[test]
    fn terminal_handoff_keeps_the_pre_command_state_and_stops_motion_requests() {
        let (scenario, context, _) = fixture();
        let limits = BoundedRunLimitsV1 {
            command_coverage_end_physics_step: 64,
            hard_end_physics_step: 64,
        };
        let spec = HandoffSpec {
            branch_tick: Some(60),
            arm: HandoffArm::Terminal,
            live: false,
            late_braking: None,
            comparison_tick: None,
            settled_centering_live: false,
        };
        spec.validate(limits, &scenario).unwrap();
        let prefix = DecisionRequest {
            tick: 0,
            request: Some([0.0, -2.5]),
        };
        let mut native = WholeMotionAgent::replay(&context, vec![prefix])
            .unwrap()
            .with_handoff(Some(spec));
        let mut learner = WholeMotionAgent::replay(
            &context,
            vec![
                prefix,
                DecisionRequest {
                    tick: 60,
                    request: None,
                },
            ],
        )
        .unwrap();
        let native_run = run_agent(&context, &mut native, limits).unwrap();
        let learner_run = run_agent(&context, &mut learner, limits).unwrap();
        let native_boundary = handoff_evidence(
            spec,
            native.native_start_tick,
            &context,
            &native_run,
            &native.trace,
        )
        .unwrap()
        .boundary
        .unwrap();
        let learner_boundary = handoff_evidence(spec, None, &context, &learner_run, &learner.trace)
            .unwrap()
            .boundary
            .unwrap();

        assert_eq!(native.consumed_replay_decisions(), Some(1));
        assert_eq!(learner.consumed_replay_decisions(), Some(2));
        assert_eq!(native.trace[30].owner, "terminal_pdg");
        assert_eq!(native.trace[30].request, None);
        assert_eq!(native.trace[31].owner, "terminal_pdg");
        assert_eq!(learner.trace[30].owner, "coast");
        assert_eq!(native_boundary.observation, learner_boundary.observation);
        assert_eq!(native_boundary.state, learner_boundary.state);
        assert_eq!(native_boundary.state.held_command, native.trace[29].command);
        assert_eq!(
            native_boundary.prefix_command_sha256,
            learner_boundary.prefix_command_sha256
        );
        assert!(native_run.controller_updates[30].frame.phase.is_some());
        assert!(learner_run.controller_updates[30].frame.phase.is_none());
    }

    #[test]
    fn live_handoff_checks_each_request_before_the_learner_and_stays_native() {
        let (_, context, mut observation) = fixture();
        let request = |tick| DecisionRequest {
            tick,
            request: Some([0.0, -2.5]),
        };
        let spec = HandoffSpec {
            branch_tick: None,
            arm: HandoffArm::Terminal,
            live: true,
            late_braking: None,
            comparison_tick: None,
            settled_centering_live: false,
        };
        let mut agent = WholeMotionAgent::replay(&context, vec![request(0), request(60)])
            .unwrap()
            .with_handoff(Some(spec));
        let mission = MissionView::from(&context);
        observation.velocity_mps.y = -5.0;
        observation.target_dx_m = -60.0;
        observation.touchdown_clearance_m = 60.0;
        observation.height_above_target_m = 60.0;
        assert!(!live_terminal_boundary(&observation));
        agent.update(mission, &observation).unwrap();

        observation.physics_step = 60;
        observation.velocity_mps.y = 0.0;
        agent.update(mission, &observation).unwrap();
        observation.velocity_mps.y = -5.0;
        observation.physics_step = 62;
        agent.update(mission, &observation).unwrap();
        assert_eq!(agent.native_start_tick, None);

        observation.physics_step = 120;
        observation.touchdown_clearance_m = 12.0;
        observation.height_above_target_m = 8.0;
        assert!(!live_terminal_boundary(&observation));
        observation.height_above_target_m = 12.0;
        assert!(live_terminal_boundary(&observation));
        agent.update(mission, &observation).unwrap();
        assert_eq!(agent.native_start_tick, Some(120));
        observation.physics_step = 180;
        observation.target_dx_m = -61.0;
        agent.update(mission, &observation).unwrap();
        assert_eq!(agent.consumed_replay_decisions(), Some(2));
        assert_eq!(agent.trace[3].owner, "terminal_pdg");
        assert_eq!(agent.trace[4].owner, "terminal_pdg");
        agent.reset(mission).unwrap();
        assert_eq!(agent.native_start_tick, None);
        assert!(agent.native.is_none());
    }
}
