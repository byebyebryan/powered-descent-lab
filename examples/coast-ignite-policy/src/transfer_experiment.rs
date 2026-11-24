//! Native routed pad-to-pad transfer with an optional first-terminal Poly handoff.
use super::*;
use pd_control::{Controller, ControllerFrame, TelemetryValue, TransferPdgController};
use pd_core::{
    BoundedRunLimitsV1, Command, EvaluationGoal, Observation, PhysicalOutcome, RunContext,
    ScenarioSpec, SimulationState,
};
use pd_eval::{EpisodeEvaluationV1, EvidenceScope};
use pd_run::{AgentDescriptorV1, BoundedAgentRunArtifactsV1, CaptureModeV1, Episode};
use std::time::Instant;

const PHYSICS_HZ: u64 = 120;
const COMMAND_TICKS: u64 = 2;
const DECISION_TICKS: u64 = 60;
const HORIZON_TICKS: u64 = 90 * PHYSICS_HZ;
const MAX_POLY_WORK: u64 = 5_000_000;
const MAX_BOOST_PROJECTION_STEPS: u64 = 1_000_000;
const MULTIPLIERS: [f64; 3] = [0.75, 1.0, 1.25];

#[derive(Clone, Copy)]
struct RouteGeometry {
    direction: f64,
    target_far_edge: f64,
}

#[derive(Clone, Copy)]
struct ExecutedCommand {
    tick: u64,
    command: Command,
}

#[derive(Clone, Debug, Serialize)]
struct DecisionRow {
    tick: u64,
    requested_multiplier: f64,
    applied_multiplier: f64,
    phase: String,
}

#[pyclass]
pub struct TransferExperiment {
    scenario: ScenarioSpec,
    poly_scenario: ScenarioSpec,
    context: RunContext,
    geometry: RouteGeometry,
    episode: Option<Episode>,
    transfer: TransferPdgController,
    poly: Option<ArrivalLandingController>,
    intact: bool,
    captured: bool,
    descriptor: AgentDescriptorV1,
    evidence_scope: Option<EvidenceScope>,
    evidence_before: Option<EvidenceSnapshotV1>,
    started: Instant,
    last_observation: Observation,
    phase: String,
    active_multiplier: f64,
    decisions: Vec<DecisionRow>,
    commands: Vec<ExecutedCommand>,
    prefix_end: Option<usize>,
    handoff: Option<Observation>,
    first_terminal_transfer_command: Option<Command>,
    first_poly_command: Option<Command>,
    poly_work: u64,
    previous_track_m: f64,
    overshoot_edge_m: f64,
    reverse_travel_m: f64,
    faulted: bool,
    finished_json: Option<String>,
}

#[pymethods]
impl TransferExperiment {
    #[new]
    #[pyo3(signature = (scenario_json, intact=false, captured=false, input_files=None))]
    fn new(
        scenario_json: &str,
        intact: bool,
        captured: bool,
        input_files: Option<Vec<String>>,
    ) -> PyResult<Self> {
        let scenario: ScenarioSpec = decode(scenario_json)?;
        let geometry = validate_scenario(&scenario)?;
        let context = RunContext::from_scenario(&scenario).map_err(error)?;
        let mut poly_scenario = scenario.clone();
        poly_scenario.mission.transfer_route = None;
        // This private controller view changes only the route descriptor. The
        // live Episode below remains bound to the original routed mission.
        poly_scenario.validate().map_err(error)?;

        let candidate_grid = approach::scripted_braking_grid();
        let descriptor = descriptor(intact, &candidate_grid)?;
        descriptor.validate().map_err(error)?;
        let limits = BoundedRunLimitsV1 {
            hard_end_physics_step: HORIZON_TICKS,
            command_coverage_end_physics_step: HORIZON_TICKS,
        };
        let episode = Episode::reset(
            &scenario,
            &descriptor.implementation,
            limits,
            if captured {
                CaptureModeV1::Captured
            } else {
                CaptureModeV1::Summary
            },
        )
        .map_err(error)?;
        if episode.stop().is_some() {
            return Err(error(
                "transfer input must begin as an active source-pad episode",
            ));
        }
        let last_observation = episode.observation();
        let previous_track_m = geometry.direction * last_observation.position_m.x;
        let evidence_scope = captured.then(|| super::scope(input_files.unwrap_or_default()));
        let evidence_before = evidence_scope
            .as_ref()
            .map(super::checked_snapshot)
            .transpose()?;
        let mut transfer = TransferPdgController::default();
        transfer.reset(&context);
        transfer
            .set_experimental_apex_multiplier(1.0)
            .map_err(error)?;

        Ok(Self {
            scenario,
            poly_scenario,
            context,
            geometry,
            episode: Some(episode),
            transfer,
            poly: None,
            intact,
            captured,
            descriptor,
            evidence_scope,
            evidence_before,
            started: Instant::now(),
            last_observation,
            phase: "takeoff".into(),
            active_multiplier: 1.0,
            decisions: Vec::new(),
            commands: Vec::new(),
            prefix_end: None,
            handoff: None,
            first_terminal_transfer_command: None,
            first_poly_command: None,
            poly_work: 0,
            previous_track_m,
            overshoot_edge_m: 0.0,
            reverse_travel_m: 0.0,
            faulted: false,
            finished_json: None,
        })
    }

    fn status_json(&self) -> PyResult<String> {
        if self.faulted {
            return Err(error("faulted transfer experiment is closed"));
        }
        json(&self.status())
    }

    fn advance(&mut self, py: Python<'_>, multiplier: f64) -> PyResult<String> {
        validate_multiplier(multiplier, self.intact)?;
        if self.faulted {
            return Err(error("faulted transfer experiment is closed"));
        }
        if self.finished_json.is_some() || self.done() {
            return Err(error("transfer experiment is already complete"));
        }
        match self.advance_inner(py, multiplier) {
            Ok(status) => json(&status),
            Err(problem) => {
                self.faulted = true;
                Err(problem)
            }
        }
    }

    fn finish_json(&mut self) -> PyResult<String> {
        if let Some(cached) = &self.finished_json {
            return Ok(cached.clone());
        }
        if self.faulted {
            return Err(error("faulted transfer experiment is closed"));
        }
        if !self.done() {
            return Err(error("cannot finish an active physical episode"));
        }
        match self.finish_inner() {
            Ok(value) => {
                let serialized = json(&value)?;
                self.finished_json = Some(serialized.clone());
                Ok(serialized)
            }
            Err(problem) => {
                self.faulted = true;
                Err(problem)
            }
        }
    }
}

impl TransferExperiment {
    fn done(&self) -> bool {
        self.episode
            .as_ref()
            .is_none_or(|episode| episode.stop().is_some())
    }

    fn status(&self) -> serde_json::Value {
        serde_json::json!({
            "done": self.done(),
            "tick": self.last_observation.physics_step,
            "observation": self.last_observation,
            "phase": self.phase,
            "active_multiplier": self.active_multiplier,
        })
    }

    fn advance_inner(&mut self, py: Python<'_>, multiplier: f64) -> PyResult<serde_json::Value> {
        self.transfer
            .set_experimental_apex_multiplier(multiplier)
            .map_err(error)?;
        self.active_multiplier = multiplier;
        let start_tick = self.last_observation.physics_step;
        if !start_tick.is_multiple_of(DECISION_TICKS) {
            return Err(error("transfer decision is off its 2 Hz guidance grid"));
        }
        self.decisions.push(DecisionRow {
            tick: start_tick,
            requested_multiplier: multiplier,
            applied_multiplier: multiplier,
            phase: self.phase.clone(),
        });
        let decision_boundary = start_tick.saturating_add(DECISION_TICKS).min(HORIZON_TICKS);
        let mut continue_through_terminal = false;
        let mut terminal_due_at_boundary = false;

        loop {
            if self.done() {
                break;
            }
            if !continue_through_terminal && self.last_observation.physics_step >= decision_boundary
            {
                if self
                    .transfer
                    .experimental_direct_terminal_due(&self.context, &self.last_observation)
                {
                    continue_through_terminal = true;
                    terminal_due_at_boundary = true;
                } else {
                    break;
                }
            }
            py.check_signals()?;
            let observation = self.last_observation.clone();

            let mut used_poly = self.poly.is_some();
            let frame = if used_poly {
                self.next_poly_frame(&observation)?
            } else {
                let transfer_frame = self.transfer.update(&self.context, &observation);
                validate_frame(&transfer_frame)?;
                let transfer_phase = transfer_phase(&transfer_frame)?;
                if terminal_due_at_boundary {
                    if transfer_phase != "terminal" {
                        return Err(error(
                            "terminal readiness changed during read-only boundary check",
                        ));
                    }
                    terminal_due_at_boundary = false;
                }
                if transfer_phase == "terminal" && self.handoff.is_none() {
                    self.begin_handoff(&observation, &transfer_frame)?;
                    if self.intact {
                        continue_through_terminal = true;
                        transfer_frame
                    } else {
                        continue_through_terminal = true;
                        used_poly = true;
                        self.next_poly_frame(&observation)?
                    }
                } else {
                    self.phase = transfer_phase;
                    transfer_frame
                }
            };

            validate_frame(&frame)?;
            if used_poly && self.first_poly_command.is_none() {
                self.first_poly_command = Some(frame.command.clamped());
            }
            let command = frame.command.clamped();

            let direction = self.geometry.direction;
            let far_edge = self.geometry.target_far_edge;
            let command_tick = observation.physics_step;
            if self.transfer.boost_projection_steps() > MAX_BOOST_PROJECTION_STEPS {
                return Err(error("transfer boost projection work budget exhausted"));
            }
            self.commands.push(ExecutedCommand {
                tick: command_tick,
                command,
            });
            let previous_track = &mut self.previous_track_m;
            let overshoot_edge = &mut self.overshoot_edge_m;
            let reverse_travel = &mut self.reverse_travel_m;
            let step = self
                .episode
                .as_mut()
                .ok_or_else(|| error("episode consumed"))?
                .step_frame_observing(frame, None, |state: &SimulationState| {
                    let track = direction * state.position_m.x;
                    *overshoot_edge = overshoot_edge.max((track - far_edge).max(0.0));
                    if track < *previous_track {
                        *reverse_travel += *previous_track - track;
                    }
                    *previous_track = track;
                })
                .map_err(error)?;
            self.last_observation = step.observation;
            if step.stop.is_some() {
                break;
            }
        }
        Ok(self.status())
    }

    fn begin_handoff(
        &mut self,
        observation: &Observation,
        terminal_frame: &ControllerFrame,
    ) -> PyResult<()> {
        if self.handoff.is_some() {
            return Err(error("transfer handoff already recorded"));
        }
        self.handoff = Some(observation.clone());
        self.prefix_end = Some(self.commands.len());
        self.first_terminal_transfer_command = Some(terminal_frame.command.clamped());
        if self.intact {
            self.phase = "terminal".into();
        } else {
            self.start_poly(observation)?;
            self.phase = "poly".into();
        }
        Ok(())
    }

    fn start_poly(&mut self, handoff: &Observation) -> PyResult<()> {
        if self.poly.is_some() {
            return Err(error("Poly continuation already exists"));
        }
        let mut controller = ArrivalLandingController::with_explicit_candidates_from_tick(
            &self.poly_scenario,
            ArrivalLandingProgram {
                arrival: None,
                land: true,
            },
            approach::scripted_braking_grid(),
            handoff.physics_step,
            false,
        )
        .map_err(error)?;
        controller.enable_no_plan_recovery().map_err(error)?;
        self.poly = Some(controller);
        Ok(())
    }

    fn next_poly_frame(&mut self, observation: &Observation) -> PyResult<ControllerFrame> {
        if self.poly_work >= MAX_POLY_WORK {
            return Err(error("Poly forecast work budget exhausted"));
        }
        let remaining = MAX_POLY_WORK - self.poly_work;
        let controller = self
            .poly
            .as_mut()
            .ok_or_else(|| error("Poly continuation is not active"))?;
        let previous_work = controller.work_steps();
        let frame = controller.frame(observation, remaining).map_err(error)?;
        let current_work = controller.work_steps();
        let used = current_work.saturating_sub(previous_work);
        self.poly_work = self.poly_work.saturating_add(used);
        if self.poly_work > MAX_POLY_WORK {
            return Err(error("Poly forecast work budget exhausted"));
        }
        Ok(frame)
    }

    fn finish_inner(&mut self) -> PyResult<serde_json::Value> {
        let before = self.evidence_before.clone();
        let result = self
            .episode
            .take()
            .ok_or_else(|| error("episode consumed"))?
            .finish()
            .map_err(error)?;
        let final_state = &result.summary.final_state;
        if self.last_observation.physics_step != final_state.physics_step
            || self.last_observation.sim_time_s != final_state.sim_time_s
            || self.last_observation.position_m != final_state.position_m
            || self.last_observation.velocity_mps != final_state.velocity_mps
            || self.last_observation.fuel_kg != final_state.fuel_kg
        {
            return Err(error(
                "live terminal observation differs from the finished episode snapshot",
            ));
        }
        if let Some(poly) = &mut self.poly {
            poly.native_end(&self.last_observation, (&result.summary).into())
                .map_err(error)?;
        }
        let prefix_end = self.prefix_end.unwrap_or(self.commands.len());
        let prefix_end = prefix_end.min(self.commands.len());
        let prefix_sha256 = command_sha256(&self.commands[..prefix_end]);
        let commands_sha256 = command_sha256(&self.commands);
        let landing = result.summary.manifest.summary.landing.as_ref();
        let landed = result.summary.manifest.physical_outcome == PhysicalOutcome::LandedOnTarget
            && result.summary.manifest.mission_outcome == pd_core::MissionOutcome::Success;
        let physical_steps = result.summary.final_state.physics_step;
        let flight_time_s = physics_time_s(physical_steps);
        if (flight_time_s - result.summary.manifest.sim_time_s).abs() > 1.0e-12 {
            return Err(error(
                "episode manifest time differs from the fixed physics clock",
            ));
        }
        let fuel_remaining_kg = result.summary.manifest.summary.fuel_remaining_kg;
        let fuel_kg = fuel_consumed_kg(self.scenario.vehicle.initial_fuel_kg, fuel_remaining_kg);
        let touchdown_error_m =
            touchdown_error_m(landed, landing.map(|value| value.touchdown_center_offset_m));
        let outcome = serde_json::json!({
            "physical": result.summary.manifest.physical_outcome,
            "mission": result.summary.manifest.mission_outcome,
            "landed": landed,
            "fuel_kg": fuel_kg,
            "fuel_remaining_kg": fuel_remaining_kg,
            "flight_time_s": flight_time_s,
            "touchdown_error_m": touchdown_error_m,
            "commands_sha256": commands_sha256,
            "prefix_sha256": prefix_sha256,
            "handoff": self.handoff,
            "first_terminal_transfer_command": self.first_terminal_transfer_command,
            "first_terminal_transfer_command_applied": self.intact && self.handoff.is_some(),
            "first_poly_command": self.first_poly_command,
            "physical_steps": physical_steps,
            "poly_work": self.poly_work,
            "boost_projection_steps": self.transfer.boost_projection_steps(),
            "overshoot_edge_m": self.overshoot_edge_m,
            "reverse_travel_m": self.reverse_travel_m,
            "request_count": self.decisions.len(),
            "boost_phase_request_count": self.decisions.iter().filter(|row| row.phase == "boost").count(),
            "decisions": self.decisions,
            "failure": result.summary.failure,
        });

        let evaluation = if self.captured {
            let capture = result
                .capture
                .ok_or_else(|| error("Captured episode has no native capture"))?;
            let updates = result
                .agent_updates
                .ok_or_else(|| error("Captured episode has no native updates"))?;
            let execution = BoundedAgentRunArtifactsV1 {
                descriptor: self.descriptor.clone(),
                episode: capture,
                controller_updates: updates,
                performance: RunPerformanceStats {
                    wall_time_us: self.started.elapsed().as_micros().min(u128::from(u64::MAX))
                        as u64,
                    thread_cpu_time_us: None,
                },
            };
            let after = super::checked_snapshot(
                self.evidence_scope
                    .as_ref()
                    .ok_or_else(|| error("Captured episode has no evidence scope"))?,
            )?;
            let evaluation = pd_eval::assess_execution(
                &self.scenario,
                execution,
                before.ok_or_else(|| error("Captured episode has no evidence snapshot"))?,
                after,
                true,
            )
            .map_err(error)?;
            if !evaluation.integrity_passed || !evaluation.replay.complete_episode_verified {
                return Err(error(
                    "captured native replay/integrity verification failed",
                ));
            }
            Some(evaluation)
        } else {
            None
        };
        Ok(serde_json::json!({"outcome":outcome,"evaluation":evaluation}))
    }
}

#[pyfunction]
pub fn verify_evaluation_json(evaluation_json: &str) -> PyResult<String> {
    let evaluation: EpisodeEvaluationV1 = decode(evaluation_json)?;
    pd_eval::validate_evaluation(&evaluation).map_err(error)?;
    if !evaluation.integrity_passed || !evaluation.replay.complete_episode_verified {
        return Err(error(
            "evaluation failed native integrity or replay validation",
        ));
    }
    let inputs = evaluation
        .evidence_after
        .input_files
        .iter()
        .map(|file| file.path.clone())
        .collect();
    let current = super::checked_snapshot(&super::scope(inputs))?;
    if current != evaluation.evidence_after {
        return Err(error(
            "evaluation does not match the loaded native binary/source/input identity",
        ));
    }
    json(&evaluation)
}

fn validate_multiplier(multiplier: f64, _intact: bool) -> PyResult<()> {
    if multiplier.is_finite() && MULTIPLIERS.contains(&multiplier) {
        Ok(())
    } else {
        Err(error("multiplier must be one of 0.75, 1.0, or 1.25"))
    }
}

fn validate_frame(frame: &ControllerFrame) -> PyResult<()> {
    frame.validate_recordable().map_err(error)?;
    if !frame.command.throttle_frac.is_finite() || !frame.command.target_attitude_rad.is_finite() {
        return Err(error("native controller emitted a non-finite command"));
    }
    Ok(())
}

fn transfer_phase(frame: &ControllerFrame) -> PyResult<String> {
    match frame.metrics.get(pd_control::metric::TRANSFER_PHASE) {
        Some(TelemetryValue::Text(phase))
            if matches!(phase.as_str(), "takeoff" | "boost" | "coast" | "terminal") =>
        {
            Ok(phase.clone())
        }
        Some(other) => Err(error(format!(
            "transfer controller emitted invalid phase metric: {other:?}"
        ))),
        None => Err(error("transfer controller omitted its phase metric")),
    }
}

fn validate_scenario(scenario: &ScenarioSpec) -> PyResult<RouteGeometry> {
    scenario.validate().map_err(error)?;
    if scenario.sim.physics_hz != PHYSICS_HZ as u32
        || scenario.sim.controller_hz != (PHYSICS_HZ / COMMAND_TICKS) as u32
        || scenario.sim.max_time_s != 90.0
    {
        return Err(error(
            "transfer requires 120 Hz physics, 60 Hz commands, and the original 90 second deadline",
        ));
    }
    if scenario.world.gravity_mps2 != 9.81
        || scenario
            .world
            .terrain
            .points()
            .iter()
            .any(|point| point.y != 0.0)
    {
        return Err(error("transfer requires flat zero-height Earth terrain"));
    }
    let baseline: ScenarioSpec = decode(include_str!(
        "../../../fixtures/scenarios/flat_terminal_descent.json"
    ))?;
    if scenario.vehicle != baseline.vehicle {
        return Err(error("transfer input uses an unsupported vehicle"));
    }
    if scenario.world.landing_pads.len() != 2 {
        return Err(error("transfer requires exactly two landing pads"));
    }
    let route = scenario
        .mission
        .transfer_route
        .as_ref()
        .ok_or_else(|| error("transfer requires an original routed mission"))?;
    if !route.waypoints.is_empty() {
        return Err(error("transfer route must have an empty waypoint list"));
    }
    if !matches!(
        &scenario.mission.goal,
        EvaluationGoal::LandingOnPad { target_pad_id } if target_pad_id == &route.target_pad_id
    ) {
        return Err(error(
            "transfer route target and landing mission target must match",
        ));
    }
    let source = scenario
        .world
        .landing_pad(&route.source_pad_id)
        .cloned()
        .ok_or_else(|| error("transfer source pad is missing"))?;
    let target = scenario
        .world
        .landing_pad(&route.target_pad_id)
        .cloned()
        .ok_or_else(|| error("transfer target pad is missing"))?;
    if source.surface_y_m != 0.0 || target.surface_y_m != 0.0 {
        return Err(error(
            "transfer requires two level pads at zero-height terrain",
        ));
    }
    let direction = if target.center_x_m > source.center_x_m {
        1.0
    } else if target.center_x_m < source.center_x_m {
        -1.0
    } else {
        return Err(error("transfer source and target pads must be separated"));
    };
    let separation = (target.center_x_m - source.center_x_m).abs();
    if separation <= (source.width_m + target.width_m) / 2.0
        || (route.route_radius_m - separation).abs() > 1.0e-9
    {
        return Err(error(
            "transfer pads must be non-overlapping with route radius matching their separation",
        ));
    }
    let route_angle = route.route_angle_deg.rem_euclid(360.0);
    let expected_angle = if direction > 0.0 { 0.0 } else { 180.0 };
    let raw_angle_error = (route_angle - expected_angle).abs();
    let angle_error = raw_angle_error.min(360.0 - raw_angle_error.min(360.0));
    if angle_error > 1.0e-9 {
        return Err(error(
            "transfer route angle must follow the level source-to-target axis",
        ));
    }
    let terrain_points = scenario.world.terrain.points();
    let terrain_min_x = terrain_points
        .first()
        .ok_or_else(|| error("flat terrain is empty"))?
        .x;
    let terrain_max_x = terrain_points
        .last()
        .ok_or_else(|| error("flat terrain is empty"))?
        .x;
    let pad_min_x =
        (source.center_x_m - source.width_m / 2.0).min(target.center_x_m - target.width_m / 2.0);
    let pad_max_x =
        (source.center_x_m + source.width_m / 2.0).max(target.center_x_m + target.width_m / 2.0);
    if terrain_min_x > pad_min_x || terrain_max_x < pad_max_x {
        return Err(error("flat terrain must cover both landing pads"));
    }
    let expected_source_y = source.surface_y_m + scenario.vehicle.geometry.touchdown_base_offset_m;
    let initial = &scenario.initial_state;
    if initial.position_m.x != source.center_x_m
        || (initial.position_m.y - expected_source_y).abs() > 1.0e-9
        || initial.velocity_mps.x != 0.0
        || initial.velocity_mps.y != 0.0
        || initial.attitude_rad != 0.0
        || initial.angular_rate_radps != 0.0
    {
        return Err(error(
            "transfer must begin upright and at rest on the source pad",
        ));
    }
    let target_far_edge = direction * target.center_x_m + target.width_m / 2.0;
    Ok(RouteGeometry {
        direction,
        target_far_edge,
    })
}

fn descriptor(intact: bool, candidate_grid: &[LandingCandidateV3]) -> PyResult<AgentDescriptorV1> {
    let implementation = if intact {
        "flat-transfer-native-intact-v1"
    } else {
        "flat-transfer-native-poly-hybrid-v1"
    };
    let mut configuration = serde_json::json!({
        "intact": intact,
        "apex_multiplier_menu": MULTIPLIERS,
        "decision_interval_physics_ticks": DECISION_TICKS,
        "terminal_composition": if intact {"routed_transfer_terminal"} else {"first_terminal_poly"},
        "poly_work_limit": MAX_POLY_WORK,
        "boost_projection_step_limit": MAX_BOOST_PROJECTION_STEPS,
    });
    if !intact {
        let mut digest = Sha256::new();
        digest.update(serde_json::to_vec(candidate_grid).map_err(error)?);
        configuration["candidate_grid_version"] = "scripted_braking_v1".into();
        configuration["candidate_grid_sha256"] = format!("{:x}", digest.finalize()).into();
        configuration["candidate_grid"] = serde_json::to_value(candidate_grid).map_err(error)?;
        configuration["poly_no_plan_recovery"] = true.into();
    }
    Ok(AgentDescriptorV1 {
        schema_version: 1,
        implementation: implementation.into(),
        checkpoint_sha256: None,
        configuration,
    })
}

fn command_sha256(commands: &[ExecutedCommand]) -> String {
    let mut digest = Sha256::new();
    for row in commands {
        digest.update(row.tick.to_le_bytes());
        digest.update(row.command.throttle_frac.to_le_bytes());
        digest.update(row.command.target_attitude_rad.to_le_bytes());
    }
    format!("{:x}", digest.finalize())
}

fn fuel_consumed_kg(initial_fuel_kg: f64, remaining_fuel_kg: f64) -> f64 {
    initial_fuel_kg - remaining_fuel_kg
}

fn physics_time_s(physics_step: u64) -> f64 {
    physics_step as f64 / PHYSICS_HZ as f64
}

fn touchdown_error_m(landed: bool, center_offset_m: Option<f64>) -> Option<f64> {
    landed.then(|| center_offset_m.map(f64::abs)).flatten()
}

#[cfg(test)]
mod tests {
    use super::*;
    use pd_core::{LandingPadSpec, TerrainDefinition, Vec2};

    fn routed_scenario() -> ScenarioSpec {
        let mut scenario: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        scenario.sim.max_time_s = 90.0;
        scenario.world.terrain = TerrainDefinition::Heightfield {
            points_m: vec![Vec2::new(-840.0, 0.0), Vec2::new(40.0, 0.0)],
        };
        scenario.world.landing_pads[0].center_x_m = 0.0;
        scenario.world.landing_pads.push(LandingPadSpec {
            id: "pad_source".into(),
            center_x_m: -800.0,
            surface_y_m: 0.0,
            width_m: 36.0,
        });
        scenario.initial_state.position_m = Vec2::new(-800.0, 5.0);
        scenario.initial_state.velocity_mps = Vec2::new(0.0, 0.0);
        scenario.initial_state.attitude_rad = 0.0;
        scenario.initial_state.angular_rate_radps = 0.0;
        scenario.mission.transfer_route = Some(pd_core::TransferRouteSpec {
            source_pad_id: "pad_source".into(),
            target_pad_id: "pad_main".into(),
            route_angle_deg: 0.0,
            route_radius_m: 800.0,
            waypoints: vec![],
        });
        scenario
    }

    #[test]
    fn accepts_nominal_routed_source_rest_and_rejects_target_mismatch() {
        let mut scenario = routed_scenario();
        assert!(validate_scenario(&scenario).is_ok());
        scenario.mission.goal = EvaluationGoal::LandingOnPad {
            target_pad_id: "pad_source".into(),
        };
        assert!(validate_scenario(&scenario).is_err());
    }

    #[test]
    fn admits_arbitrary_non_overlapping_horizontal_route_distances() {
        let mut scenario = routed_scenario();
        let source = scenario
            .mission
            .transfer_route
            .as_ref()
            .unwrap()
            .source_pad_id
            .clone();
        scenario.world.landing_pads[0].center_x_m = 0.0;
        scenario
            .world
            .landing_pads
            .iter_mut()
            .find(|pad| pad.id == source)
            .unwrap()
            .center_x_m = -575.0;
        scenario.world.terrain = TerrainDefinition::Heightfield {
            points_m: vec![Vec2::new(-615.0, 0.0), Vec2::new(40.0, 0.0)],
        };
        scenario.initial_state.position_m = Vec2::new(-575.0, 5.0);
        scenario
            .mission
            .transfer_route
            .as_mut()
            .unwrap()
            .route_radius_m = 575.0;
        assert!(validate_scenario(&scenario).is_ok());
    }

    #[test]
    fn requires_empty_waypoints_and_source_rest() {
        let mut scenario = routed_scenario();
        scenario
            .mission
            .transfer_route
            .as_mut()
            .unwrap()
            .waypoints
            .push(pd_core::TransferWaypointSpec {
                id: "unexpected".into(),
                position_m: Vec2::new(-400.0, 500.0),
                handoff_tangent_unit: None,
                capture_radius_m: 10.0,
                max_cross_track_m: 10.0,
                max_outbound_heading_error_rad: 0.1,
                min_outbound_progress_mps: 1.0,
                max_outbound_cross_speed_mps: None,
                min_speed_mps: 1.0,
                max_speed_mps: 20.0,
                min_vertical_speed_mps: None,
                max_vertical_speed_mps: None,
            });
        assert!(validate_scenario(&scenario).is_err());
        let mut scenario = routed_scenario();
        scenario.initial_state.velocity_mps.x = 1.0;
        assert!(validate_scenario(&scenario).is_err());
    }

    #[test]
    fn outcome_units_use_consumed_fuel_success_only_error_and_physics_ticks() {
        assert_eq!(fuel_consumed_kg(6_300.0, 6_100.0), 200.0);
        assert_eq!(physics_time_s(120), 1.0);
        assert_eq!(physics_time_s(60), 0.5);
        assert_eq!(touchdown_error_m(true, Some(-2.5)), Some(2.5));
        assert_eq!(touchdown_error_m(false, Some(2.5)), None);
        assert_eq!(touchdown_error_m(false, None), None);
    }

    #[test]
    fn command_digest_matches_mirror_binary_encoding() {
        let commands = [ExecutedCommand {
            tick: 0,
            command: Command {
                throttle_frac: 0.25,
                target_attitude_rad: -0.5,
            },
        }];
        let mut expected = Sha256::new();
        expected.update(0_u64.to_le_bytes());
        expected.update(0.25_f64.to_le_bytes());
        expected.update((-0.5_f64).to_le_bytes());
        assert_eq!(
            command_sha256(&commands),
            format!("{:x}", expected.finalize())
        );
    }
}
