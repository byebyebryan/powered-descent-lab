//! Native 2 Hz approach decisions over the unchanged Poly landing selector.
mod course;
mod sequential;

use super::*;
use pd_control::maneuver::{ArrivalLandingController, ArrivalLandingProgram, LandingCandidateV3};
use pd_core::{BoundedRunStopCauseV1, Command, EvaluationGoal};

const PHYSICS_HZ: u64 = 120;
const COMMAND_HZ: u64 = 60;
const POLICY_HZ: u64 = 2;
const COMMAND_TICKS: u64 = PHYSICS_HZ / COMMAND_HZ;
const POLICY_TICKS: u64 = PHYSICS_HZ / POLICY_HZ;
const ORIGINAL_HORIZON_TICKS: u64 = 90 * PHYSICS_HZ;
const SELECTOR_RESIDUAL_TICKS: u64 = 4;
const ORIGINAL_FUEL_KG: f64 = 6_300.0;
const ACTION_VERSION: &str = "approach_actions_v1";
const FEATURE_VERSION: &str = "approach_observation_v1";
const SCRIPTED_GRID_VERSION: &str = "scripted_braking_v1";
const EXPLICIT_GRID_VERSION: &str = "explicit_candidate_grid_v1";

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum ApproachMode {
    Unselected,
    Coast,
    Brake,
    Autoland,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
struct ManeuverState {
    mode: ApproachMode,
    braking_sign: i8,
    braking_complete: bool,
    held_attitude_rad: Option<f64>,
}

impl ManeuverState {
    fn new(initial_attitude_rad: f64) -> Self {
        Self {
            mode: ApproachMode::Unselected,
            braking_sign: 0,
            braking_complete: false,
            held_attitude_rad: Some(initial_attitude_rad),
        }
    }

    fn action_name(action: u8) -> &'static str {
        match action {
            0 => "coast",
            1 => "brake",
            2 => "autoland",
            _ => "invalid",
        }
    }

    fn transition(&mut self, action: u8, observation: &Observation) {
        match action {
            0 => {
                if self.mode != ApproachMode::Coast {
                    self.held_attitude_rad = Some(observation.attitude_rad);
                    self.braking_sign = 0;
                    self.braking_complete = false;
                }
                self.mode = ApproachMode::Coast;
            }
            1 => {
                if self.mode != ApproachMode::Brake {
                    if observation.velocity_mps.x.abs() > 1.0 {
                        self.braking_sign = if observation.velocity_mps.x > 0.0 {
                            1
                        } else {
                            -1
                        };
                        self.braking_complete = false;
                        self.held_attitude_rad = Some(if self.braking_sign > 0 {
                            -std::f64::consts::FRAC_PI_2
                        } else {
                            std::f64::consts::FRAC_PI_2
                        });
                    } else {
                        self.braking_sign = 0;
                        self.braking_complete = true;
                        self.held_attitude_rad = Some(observation.attitude_rad);
                    }
                }
                self.mode = ApproachMode::Brake;
            }
            2 => {
                self.mode = ApproachMode::Autoland;
            }
            _ => unreachable!("actions are validated before transition"),
        }
    }

    fn feature_values(&self, _observation: &Observation) -> [f64; 4] {
        [
            if self.mode == ApproachMode::Unselected {
                1.0
            } else {
                0.0
            },
            if self.mode == ApproachMode::Coast {
                1.0
            } else {
                0.0
            },
            if self.mode == ApproachMode::Brake {
                1.0
            } else {
                0.0
            },
            if self.mode == ApproachMode::Autoland {
                1.0
            } else {
                0.0
            },
        ]
    }

    fn held_attitude(&self, observation: &Observation) -> f64 {
        self.held_attitude_rad.unwrap_or(observation.attitude_rad)
    }

    fn command(&mut self, observation: &Observation) -> (Command, &'static str) {
        match self.mode {
            ApproachMode::Unselected | ApproachMode::Coast => (
                Command {
                    throttle_frac: 0.0,
                    target_attitude_rad: self.held_attitude(observation),
                },
                "approach_coast",
            ),
            ApproachMode::Brake => {
                let signed_speed = f64::from(self.braking_sign) * observation.velocity_mps.x;
                if !self.braking_complete && signed_speed <= 1.0 {
                    self.braking_complete = true;
                    self.held_attitude_rad = Some(observation.attitude_rad);
                }
                if self.braking_complete || self.braking_sign == 0 {
                    (
                        Command {
                            throttle_frac: 0.0,
                            target_attitude_rad: self.held_attitude(observation),
                        },
                        "approach_brake_complete",
                    )
                } else {
                    (
                        Command {
                            throttle_frac: 1.0,
                            target_attitude_rad: if self.braking_sign > 0 {
                                -std::f64::consts::FRAC_PI_2
                            } else {
                                std::f64::consts::FRAC_PI_2
                            },
                        },
                        "approach_horizontal_brake",
                    )
                }
            }
            ApproachMode::Autoland => (
                Command {
                    throttle_frac: 0.0,
                    target_attitude_rad: self.held_attitude(observation),
                },
                "approach_autoland_hold",
            ),
        }
    }
}

#[derive(Clone, Debug, Serialize)]
struct DecisionRow {
    physics_step: u64,
    action: u8,
    action_name: &'static str,
    observation: Observation,
    features: Vec<f64>,
    maneuver_state: ManeuverState,
    next_observation: Option<Observation>,
    next_features: Option<Vec<f64>>,
    next_maneuver_state: Option<ManeuverState>,
    stop: Option<BoundedRunStopCauseV1>,
}

#[derive(Default, Serialize)]
struct ApproachMeasurements {
    selection_wall_ns: Vec<u64>,
    policy_frame_wall_ns: Vec<u64>,
    autoland_frame_wall_ns: Vec<u64>,
}

#[pyclass]
pub struct ApproachEpisode {
    scenario: ScenarioSpec,
    end: u64,
    episode: Option<Episode>,
    controller: Option<ArrivalLandingController>,
    maneuver: ManeuverState,
    decisions: Vec<DecisionRow>,
    handoff: Option<Observation>,
    descriptor: AgentDescriptorV1,
    candidate_grid: Vec<LandingCandidateV3>,
    candidate_grid_version: String,
    no_plan_recovery: bool,
    evidence_scope: Option<EvidenceScope>,
    evidence_before: Option<EvidenceSnapshotV1>,
    fingerprint: Sha256,
    started: Instant,
    native_success: bool,
    live_steps: u64,
    course_forecast_steps: u64,
    course: Option<course::Receipt>,
    sequential: Option<sequential::Session>,
    course_catalog: Option<course::Catalog>,
    last_observation: Observation,
    last_stop: Option<BoundedRunStopCauseV1>,
    work_limit: Option<u64>,
    faulted: bool,
    fault_reason: Option<String>,
    finished: bool,
    measurements: Option<ApproachMeasurements>,
}

#[pymethods]
impl ApproachEpisode {
    #[new]
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature=(scenario_json, candidate_grid_json, captured=false, descriptor_json=None, input_files=None, measure_timing=false, no_plan_recovery=false))]
    fn new(
        scenario_json: &str,
        candidate_grid_json: &str,
        captured: bool,
        descriptor_json: Option<&str>,
        input_files: Option<Vec<String>>,
        measure_timing: bool,
        no_plan_recovery: bool,
    ) -> PyResult<Self> {
        let raw_scenario: serde_json::Value = decode(scenario_json)?;
        if raw_scenario
            .get("initial_state")
            .and_then(|state| state.get("attitude_rad"))
            .and_then(serde_json::Value::as_f64)
            .is_none()
        {
            return Err(error(
                "approach input requires an explicitly serialized retrograde attitude",
            ));
        }
        let scenario: ScenarioSpec = serde_json::from_value(raw_scenario).map_err(error)?;
        validate_supported_scenario(&scenario)?;
        let candidate_grid: Vec<LandingCandidateV3> = decode(candidate_grid_json)?;
        let candidate_grid_version = validate_candidate_grid(&candidate_grid, descriptor_json)?;

        let mut descriptor =
            descriptor_json
                .map(decode)
                .transpose()?
                .unwrap_or(AgentDescriptorV1 {
                    schema_version: 1,
                    implementation: "approach-native-v1".into(),
                    checkpoint_sha256: None,
                    configuration: serde_json::json!({}),
                });
        let configuration = descriptor
            .configuration
            .as_object_mut()
            .ok_or_else(|| error("approach descriptor configuration must be an object"))?;
        configuration.insert("action_version".into(), ACTION_VERSION.into());
        configuration.insert("feature_version".into(), FEATURE_VERSION.into());
        configuration.insert(
            "candidate_grid_version".into(),
            candidate_grid_version.clone().into(),
        );
        configuration.insert(
            "candidate_grid_sha256".into(),
            candidate_grid_sha256(&candidate_grid)?.into(),
        );
        configuration.insert(
            "candidate_grid".into(),
            serde_json::to_value(&candidate_grid).map_err(error)?,
        );
        configuration.insert(
            "action_map".into(),
            serde_json::json!({"0":"coast","1":"brake","2":"autoland"}),
        );
        configuration.insert("feature_scales".into(), feature_scales());
        configuration.insert("supported_input_version".into(), "flat_earth_90s_v1".into());
        if let Some(bound) = configuration.get("no_plan_recovery")
            && bound.as_bool() != Some(no_plan_recovery)
        {
            return Err(error(
                "approach descriptor recovery does not match the episode option",
            ));
        }
        if no_plan_recovery {
            configuration.insert("no_plan_recovery".into(), true.into());
        }
        descriptor.validate().map_err(error)?;

        let end = ORIGINAL_HORIZON_TICKS;
        let episode = Episode::reset(
            &scenario,
            &descriptor.implementation,
            BoundedRunLimitsV1 {
                hard_end_physics_step: end,
                command_coverage_end_physics_step: end,
            },
            if captured {
                CaptureModeV1::Captured
            } else {
                CaptureModeV1::Summary
            },
        )
        .map_err(error)?;
        if episode.stop().is_some() {
            return Err(error(
                "approach episode requires an active airborne original",
            ));
        }
        let last_observation = episode.observation();
        let evidence_scope = captured.then(|| scope(input_files.unwrap_or_default()));
        let evidence_before = evidence_scope.as_ref().map(checked_snapshot).transpose()?;
        Ok(Self {
            scenario,
            end,
            episode: Some(episode),
            controller: None,
            maneuver: ManeuverState::new(last_observation.attitude_rad),
            decisions: Vec::new(),
            handoff: None,
            descriptor,
            candidate_grid,
            candidate_grid_version,
            no_plan_recovery,
            evidence_scope,
            evidence_before,
            fingerprint: Sha256::new(),
            started: Instant::now(),
            native_success: false,
            live_steps: 0,
            course_forecast_steps: 0,
            course: None,
            sequential: None,
            course_catalog: None,
            last_observation,
            last_stop: None,
            work_limit: None,
            faulted: false,
            fault_reason: None,
            finished: false,
            measurements: measure_timing.then(ApproachMeasurements::default),
        })
    }

    fn observation(&self) -> PyResult<Vec<f64>> {
        self.ensure_observable()?;
        Ok(features(&self.last_observation, self.end, &self.maneuver))
    }

    fn physical_json(&self) -> PyResult<String> {
        self.ensure_observable()?;
        json(&self.last_observation)
    }

    fn status_json(&self) -> PyResult<String> {
        json(&self.info()?)
    }

    fn measurements_json(&self) -> PyResult<String> {
        if self.faulted {
            return Err(error("faulted episodes expose status_json only"));
        }
        json(&self.measurements)
    }

    fn step(
        &mut self,
        py: Python<'_>,
        action: u8,
        cumulative_work_limit: u64,
    ) -> PyResult<(Vec<f64>, f64, bool, String)> {
        if self.faulted {
            return Err(error("faulted episode is closed"));
        }
        if self.finished || self.episode.is_none() || self.live()?.stop().is_some() {
            return Err(error("episode has no further policy decision"));
        }
        if self.sequential.is_some() {
            return Err(error(
                "sequential sessions require sequential planner actions",
            ));
        }
        if action > 2 {
            return Err(error(
                "approach action must be coast(0), brake(1), or autoland(2)",
            ));
        }
        let tick = self.last_observation.physics_step;
        if !tick.is_multiple_of(POLICY_TICKS) || tick >= self.end {
            return Err(error("off-grid or exhausted approach policy decision"));
        }
        if let Some(existing) = self.work_limit
            && cumulative_work_limit != existing
        {
            return Err(error("cumulative work limit is fixed for the episode"));
        }

        let pre_observation = self.last_observation.clone();
        let pre_state = self.maneuver.clone();
        let row = DecisionRow {
            physics_step: tick,
            action,
            action_name: ManeuverState::action_name(action),
            observation: pre_observation.clone(),
            features: features(&pre_observation, self.end, &pre_state),
            maneuver_state: pre_state,
            next_observation: None,
            next_features: None,
            next_maneuver_state: None,
            stop: None,
        };
        let row_index = self.decisions.len();
        self.decisions.push(row);
        if self.work_limit.is_none() {
            self.work_limit = Some(cumulative_work_limit);
        }

        let result = if action == 2 {
            self.commit_and_run(py, cumulative_work_limit, pre_observation)
        } else {
            self.maneuver.transition(action, &pre_observation);
            self.advance_policy_action(py, cumulative_work_limit)
        };

        self.refresh_decision(row_index);
        let done = self.live()?.stop().is_some();
        match result {
            Err(e) => self.fault(e),
            Ok(()) => {
                let info = self.info()?;
                let reward = if done && self.native_success {
                    1.0
                } else {
                    0.0
                };
                Ok((
                    features(&self.last_observation, self.end, &self.maneuver),
                    reward,
                    done,
                    json(&info)?,
                ))
            }
        }
    }

    #[staticmethod]
    fn scripted_candidate_grid_json() -> PyResult<String> {
        json(&scripted_braking_grid())
    }

    fn course_endpoints_v2(
        &mut self,
        py: Python<'_>,
        request_json: &str,
        bank_id: &str,
        cumulative_work_limit: u64,
    ) -> PyResult<String> {
        self.bind_course_catalog(py, request_json, bank_id, cumulative_work_limit)?;
        json(&self.course_catalog)
    }

    fn run_course_endpoint_v2(
        &mut self,
        py: Python<'_>,
        request_json: &str,
        bank_id: &str,
        endpoint_id: &str,
        cumulative_work_limit: u64,
    ) -> PyResult<(Vec<f64>, f64, bool, String)> {
        self.execute_bound_endpoint(
            py,
            request_json,
            bank_id,
            endpoint_id,
            cumulative_work_limit,
        )
    }

    #[pyo3(signature=(start_tick, work_limit, single_decision_baseline=false))]
    fn sequential_start(
        &mut self,
        py: Python<'_>,
        start_tick: u64,
        work_limit: u64,
        single_decision_baseline: bool,
    ) -> PyResult<String> {
        self.start_sequential(py, start_tick, work_limit, single_decision_baseline)
    }

    fn sequential_wait(&mut self, py: Python<'_>, work_limit: u64) -> PyResult<String> {
        self.sequential_action(py, "wait", None, work_limit)
    }

    fn sequential_commit(&mut self, py: Python<'_>, work_limit: u64) -> PyResult<String> {
        self.sequential_action(py, "commit", None, work_limit)
    }

    fn sequential_decline_and_commit(
        &mut self,
        py: Python<'_>,
        work_limit: u64,
    ) -> PyResult<String> {
        self.sequential_action(py, "decline_and_commit", None, work_limit)
    }

    fn sequential_catalog(
        &mut self,
        py: Python<'_>,
        request_json: &str,
        bank_id: &str,
        work_limit: u64,
    ) -> PyResult<String> {
        self.open_request(py, request_json, bank_id, work_limit)
    }

    #[pyo3(signature = (endpoint_id, work_limit))]
    fn sequential_preview(
        &mut self,
        py: Python<'_>,
        endpoint_id: Option<&str>,
        work_limit: u64,
    ) -> PyResult<String> {
        self.preview_request(py, endpoint_id, work_limit)
    }

    fn sequential_apply(
        &mut self,
        py: Python<'_>,
        endpoint_id: &str,
        work_limit: u64,
    ) -> PyResult<String> {
        self.sequential_action(py, "apply", Some(endpoint_id), work_limit)
    }

    fn sequential_reject(&mut self, py: Python<'_>, work_limit: u64) -> PyResult<String> {
        self.sequential_action(py, "reject", None, work_limit)
    }

    fn finish_course_preview_json(&mut self) -> PyResult<String> {
        if self.evidence_scope.is_none() {
            return Err(error("course preview metrics require a Captured episode"));
        }
        let (result, info) = self.finish()?;
        let capture = result
            .capture
            .as_ref()
            .ok_or_else(|| error("missing course preview capture"))?;
        let ctx = pd_core::RunContext::from_scenario(&self.scenario).map_err(error)?;
        let geometry = course::preview_geometry(capture, ctx.target_pad.center_x_m)?;
        json(&serde_json::json!({"summary":result.summary,"info":info,"geometry":geometry}))
    }

    fn finish_json(&mut self) -> PyResult<String> {
        let (result, info) = self.finish()?;
        json(&serde_json::json!({"summary":result.summary,"info":info}))
    }

    fn save_capture(&mut self, output: &str) -> PyResult<String> {
        if self.faulted {
            return Err(error("faulted episode is closed"));
        }
        let before = self
            .evidence_before
            .clone()
            .ok_or_else(|| error("Summary episode has no capture evidence scope"))?;
        let (result, info) = self.finish()?;
        let execution = BoundedAgentRunArtifactsV1 {
            descriptor: self.descriptor.clone(),
            episode: result
                .capture
                .clone()
                .ok_or_else(|| error("Captured episode has no native capture"))?,
            controller_updates: result.agent_updates.clone().unwrap_or_default(),
            performance: RunPerformanceStats {
                wall_time_us: self.started.elapsed().as_micros() as u64,
                thread_cpu_time_us: None,
            },
        };
        if replay_fingerprint(&self.scenario, &execution).map_err(|e| {
            self.mark_fault(e.clone());
            error(e)
        })? != format!("{:x}", self.fingerprint.clone().finalize())
        {
            self.mark_fault("saved native command/state fingerprint differs from live execution");
            return Err(error(
                "saved native command/state fingerprint differs from live execution",
            ));
        }
        let after = checked_snapshot(self.evidence_scope.as_ref().unwrap())
            .inspect_err(|e| self.mark_fault(e.to_string()))?;
        let evaluation = pd_eval::assess_execution(&self.scenario, execution, before, after, true)
            .map_err(|e| {
                self.mark_fault(e.to_string());
                error(e)
            })?;
        if !evaluation.integrity_passed || !evaluation.replay.complete_episode_verified {
            self.mark_fault("physical replay/integrity verification failed");
            return Err(error("physical replay/integrity verification failed"));
        }
        pd_eval::save_evaluation(Path::new(output), &evaluation).map_err(|e| {
            self.mark_fault(e.to_string());
            error(e)
        })?;
        let info_bytes = json(&info).inspect_err(|e| self.mark_fault(e.to_string()))?;
        // Existing capture consumers read decisions.json as the full finalized
        // episode info, including decision rows, feedback and selector results.
        write_new(
            &Path::new(output).join("decisions.json"),
            info_bytes.as_bytes(),
        )
        .map_err(|e| {
            self.mark_fault(e.clone());
            error(e)
        })?;
        json(&serde_json::json!({
            "info": info,
            "verified_target_landing": evaluation.verified_target_landing,
            "integrity_passed": evaluation.integrity_passed,
            "replay": evaluation.replay,
            "native_replay_steps": evaluation.execution.episode.final_state.physics_step,
            "neutral_replay_passes": 3
        }))
    }
}

impl ApproachEpisode {
    fn live(&self) -> PyResult<&Episode> {
        self.episode
            .as_ref()
            .ok_or_else(|| error("episode consumed"))
    }

    fn ensure_observable(&self) -> PyResult<()> {
        if self.faulted {
            return Err(error("faulted episodes expose status_json only"));
        }
        if self.finished {
            return Err(error("episode has already been finalized"));
        }
        Ok(())
    }

    fn work_used(&self) -> u64 {
        self.live_steps
            .saturating_add(self.forecast_steps())
            .saturating_add(self.course_forecast_steps)
            .saturating_add(self.sequential.as_ref().map_or(0, |s| s.preview_work))
    }

    fn forecast_steps(&self) -> u64 {
        self.controller
            .as_ref()
            .map_or(0, |controller| controller.landing_search().forecast_steps)
    }

    fn advance_policy_action(&mut self, py: Python<'_>, work_limit: u64) -> PyResult<()> {
        let policy_end = self
            .last_observation
            .physics_step
            .checked_add(POLICY_TICKS)
            .ok_or_else(|| error("approach policy tick overflow"))?;
        while self.live()?.stop().is_none() && self.last_observation.physics_step < policy_end {
            py.check_signals()?;
            let remaining = work_limit.saturating_sub(self.work_used());
            if remaining < COMMAND_TICKS {
                return Err(error("cumulative approach work limit exhausted"));
            }
            let before = self.last_observation.clone();
            let (command, phase) = self.maneuver.command(&before);
            let mut frame = pd_control::ControllerFrame::command_only(command);
            frame.phase = Some(phase.into());
            let frame_started = self.measurements.as_ref().map(|_| Instant::now());
            self.apply_live_frame(frame, work_limit)?;
            if let (Some(measurements), Some(started)) = (&mut self.measurements, frame_started) {
                measurements
                    .policy_frame_wall_ns
                    .push(started.elapsed().as_nanos() as u64);
            }
        }
        Ok(())
    }

    fn commit_and_run(
        &mut self,
        py: Python<'_>,
        work_limit: u64,
        observation: Observation,
    ) -> PyResult<()> {
        self.maneuver.transition(2, &observation);
        self.handoff = Some(observation.clone());
        let mut controller = ArrivalLandingController::with_explicit_candidates_from_tick(
            &self.scenario,
            ArrivalLandingProgram {
                arrival: None,
                land: true,
            },
            self.candidate_grid.clone(),
            observation.physics_step,
            self.measurements.is_some(),
        )
        .map_err(error)?;
        if self.no_plan_recovery {
            controller.enable_no_plan_recovery().map_err(error)?;
        }
        self.controller = Some(controller);
        while self.live()?.stop().is_none() {
            py.check_signals()?;
            let available = work_limit.saturating_sub(self.work_used());
            if available < COMMAND_TICKS {
                return Err(error("cumulative approach work limit exhausted"));
            }
            // Keep one live command update available while native forecast work runs.
            let forecast_reservation = available.saturating_sub(COMMAND_TICKS);
            let before = self.last_observation.clone();
            let frame_started = self.measurements.as_ref().map(|_| Instant::now());
            let selection_before = self
                .controller
                .as_ref()
                .and_then(|controller| controller.selection_wall_ns());
            let frame_result = self
                .controller
                .as_mut()
                .unwrap()
                .frame(&before, forecast_reservation);
            self.record_measurement(frame_started, selection_before, true);
            let frame = frame_result.map_err(error)?;
            self.apply_live_frame(frame, work_limit)?;
        }
        Ok(())
    }

    fn record_measurement(
        &mut self,
        frame_started: Option<Instant>,
        selection_before: Option<u64>,
        autoland: bool,
    ) {
        let Some(measurements) = &mut self.measurements else {
            return;
        };
        let Some(started) = frame_started else {
            return;
        };
        let elapsed = started.elapsed().as_nanos() as u64;
        let selection_after = self
            .controller
            .as_ref()
            .and_then(|controller| controller.selection_wall_ns());
        if selection_before.is_none()
            && let Some(selection_ns) = selection_after
        {
            measurements.selection_wall_ns.push(selection_ns);
        }
        if autoland {
            measurements.autoland_frame_wall_ns.push(elapsed);
        } else {
            measurements.policy_frame_wall_ns.push(elapsed);
        }
    }

    fn apply_live_frame(
        &mut self,
        frame: pd_control::ControllerFrame,
        work_limit: u64,
    ) -> PyResult<()> {
        if work_limit.saturating_sub(self.work_used()) < COMMAND_TICKS {
            return Err(error("cumulative approach work limit exhausted"));
        }
        self.fingerprint
            .update(serde_json::to_vec(&frame).map_err(error)?);
        let start_tick = self.last_observation.physics_step;
        let episode = self.episode.as_mut().unwrap();
        let step_result = if let Some(seq) = &mut self.sequential {
            seq.geometry.command(start_tick, frame.command);
            episode.step_frame_observing(frame, None, |state| seq.geometry.sample(state))
        } else {
            episode.step_frame(frame, None)
        };
        self.last_observation = self.live()?.observation();
        let advanced = self
            .last_observation
            .physics_step
            .saturating_sub(start_tick);
        self.live_steps = self.live_steps.saturating_add(advanced);
        self.last_stop = self.live()?.stop();
        let result = step_result.map_err(error)?;
        self.native_success = result.physical_outcome == PhysicalOutcome::LandedOnTarget
            && result.mission_outcome == MissionOutcome::Success;
        self.fingerprint
            .update(serde_json::to_vec(&result).map_err(error)?);
        if matches!(
            result.stop,
            Some(pd_core::BoundedRunStopCauseV1::ExecutionInvalid)
        ) {
            return Err(error("native numerical/execution fault"));
        }
        let used = self.work_used();
        if used > work_limit {
            return Err(error("native work accounting exceeded cumulative limit"));
        }
        Ok(())
    }

    fn refresh_decision(&mut self, index: usize) {
        if let Some(row) = self.decisions.get_mut(index) {
            row.next_observation = Some(self.last_observation.clone());
            row.next_features = Some(features(&self.last_observation, self.end, &self.maneuver));
            row.next_maneuver_state = Some(self.maneuver.clone());
            row.stop = self.last_stop;
        }
    }

    fn mark_fault(&mut self, reason: impl Into<String>) {
        self.faulted = true;
        self.fault_reason = Some(reason.into());
    }

    fn fault<T>(&mut self, error_value: PyErr) -> PyResult<T> {
        let reason = error_value.to_string();
        self.mark_fault(reason);
        Err(error_value)
    }

    fn info(&self) -> PyResult<serde_json::Value> {
        let landing_search = if let Some(controller) = &self.controller {
            let mut value = serde_json::to_value(controller.landing_search()).map_err(error)?;
            let complete = controller.landing_search().explicit_selection_complete == Some(true);
            if !complete {
                for key in [
                    "chosen_coast_ticks",
                    "chosen_duration_ticks",
                    "chosen_first_attitude_rad",
                    "chosen_vertical_shape_mps2",
                    "chosen_horizontal_braking_bias",
                    "chosen_candidate_index",
                    "activation",
                ] {
                    if let Some(object) = value.as_object_mut() {
                        object.remove(key);
                    }
                }
            }
            Some(value)
        } else {
            None
        };
        let feedback = self
            .controller
            .as_ref()
            .and_then(|controller| controller.feedback());
        let features = features(&self.last_observation, self.end, &self.maneuver);
        let work_used = self.work_used();
        let mut info = serde_json::json!({
            "schema_version": 1,
            "physics_steps": self.live_steps,
            "forecast_steps": self.forecast_steps(),
            "work_used": work_used,
            "work_limit": self.work_limit,
            "stop": self.last_stop,
            "native_success": self.native_success,
            "faulted": self.faulted,
            "fault_reason": self.fault_reason,
            "action_version": ACTION_VERSION,
            "feature_version": FEATURE_VERSION,
            "candidate_grid_version": self.candidate_grid_version,
            "candidate_grid_sha256": candidate_grid_sha256(&self.candidate_grid)?,
            "candidate_grid": self.candidate_grid,
            "maneuver_state": self.maneuver,
            "observation": self.last_observation,
            "features": features,
            "decisions": self.decisions,
            "handoff": self.handoff,
            "fingerprint": format!("{:x}", self.fingerprint.clone().finalize()),
            "descriptor": self.descriptor,
            "feedback": feedback,
            "landing_search": landing_search
        });
        if self.course.is_some() || self.course_forecast_steps > 0 {
            info["course"] = serde_json::to_value(&self.course).map_err(error)?;
            info["course_forecast_steps"] = self.course_forecast_steps.into();
        }
        if let Some(seq) = &self.sequential {
            info["sequential"] = seq.info(&self.last_observation);
            info["action_version"] = self.descriptor.configuration["action_version"].clone();
            info["sequential_preview_steps"] = seq.preview_work.into();
        }
        Ok(info)
    }

    fn finish(&mut self) -> PyResult<(pd_run::EpisodeResultV1, serde_json::Value)> {
        if self.faulted {
            return Err(error("faulted episode is closed"));
        }
        if self.finished {
            return Err(error("episode already finalized"));
        }
        if self.live()?.stop().is_none() {
            return Err(error("cannot finish an active physical episode"));
        }
        let final_observation = self.live()?.observation();
        let result = self.episode.take().unwrap().finish().map_err(|e| {
            self.mark_fault(e.to_string());
            error(e)
        })?;
        self.last_observation = final_observation;
        self.last_stop = Some(result.summary.stop);
        if result.summary.failure.is_some() {
            self.mark_fault("native software/numerical failure");
            return Err(error("native software/numerical failure"));
        }
        if let Some(controller) = &mut self.controller {
            controller
                .native_end(&self.last_observation, (&result.summary).into())
                .map_err(|e| {
                    self.mark_fault(e.clone());
                    error(e)
                })?;
        }
        self.finished = true;
        let info = self.info()?;
        Ok((result, info))
    }
}

fn features(observation: &Observation, end: u64, maneuver: &ManeuverState) -> Vec<f64> {
    let held = maneuver.held_attitude(observation);
    let mode = maneuver.feature_values(observation);
    vec![
        observation.target_dx_m / 1_500.0,
        observation.height_above_target_m / 1_000.0,
        observation.velocity_mps.x / 100.0,
        observation.velocity_mps.y / 100.0,
        observation.attitude_rad.sin(),
        observation.attitude_rad.cos(),
        observation.angular_rate_radps / std::f64::consts::FRAC_PI_2,
        observation.fuel_kg / ORIGINAL_FUEL_KG,
        end.saturating_sub(observation.physics_step) as f64 / end as f64,
        mode[0],
        mode[1],
        mode[2],
        mode[3],
        f64::from(maneuver.braking_sign),
        f64::from(maneuver.braking_complete),
        held.sin(),
        held.cos(),
    ]
}

fn feature_scales() -> serde_json::Value {
    serde_json::json!({
        "target_dx_m": 1500.0,
        "height_above_target_m": 1000.0,
        "velocity_mps": 100.0,
        "attitude": "sin_cos",
        "angular_rate_radps": std::f64::consts::FRAC_PI_2,
        "fuel_kg": ORIGINAL_FUEL_KG,
        "remaining_original_time": ORIGINAL_HORIZON_TICKS,
        "maneuver_mode": ["unselected", "coast", "brake", "autoland"],
        "braking_sign": [-1, 0, 1],
        "held_attitude": "sin_cos"
    })
}

fn validate_supported_scenario(scenario: &ScenarioSpec) -> PyResult<()> {
    scenario.validate().map_err(error)?;
    if scenario.sim.physics_hz != PHYSICS_HZ as u32
        || scenario.sim.controller_hz != COMMAND_HZ as u32
        || scenario.sim.max_time_s != 90.0
    {
        return Err(error(
            "approach requires the original 120 Hz physics, 60 Hz commands, and 90 second horizon",
        ));
    }
    let baseline: ScenarioSpec = decode(include_str!(
        "../../../fixtures/scenarios/flat_terminal_descent.json"
    ))?;
    if scenario.vehicle != baseline.vehicle {
        return Err(error("approach input uses an unsupported vehicle"));
    }
    if scenario.world.gravity_mps2 != 9.81
        || scenario
            .world
            .terrain
            .points()
            .iter()
            .any(|point| point.y != 0.0)
    {
        return Err(error(
            "approach input requires flat zero-height Earth terrain",
        ));
    }
    if scenario.world.landing_pads != baseline.world.landing_pads {
        return Err(error(
            "approach input uses unsupported landing-pad geometry",
        ));
    }
    if scenario.mission.transfer_route.is_some()
        || !matches!(&scenario.mission.goal, EvaluationGoal::LandingOnPad { .. })
    {
        return Err(error("approach input requires a landing-on-pad mission"));
    }
    if scenario.vehicle.initial_fuel_kg != ORIGINAL_FUEL_KG
        || scenario.initial_state.angular_rate_radps != 0.0
    {
        return Err(error(
            "approach input requires 6,300 kg initial fuel and zero angular rate",
        ));
    }
    let retrograde = scenario
        .initial_state
        .velocity_mps
        .retrograde_attitude_rad();
    let attitude_error = ((scenario.initial_state.attitude_rad - retrograde
        + std::f64::consts::PI)
        .rem_euclid(std::f64::consts::TAU)
        - std::f64::consts::PI)
        .abs();
    if attitude_error > 1e-12 {
        return Err(error(
            "approach input requires an explicit retrograde attitude",
        ));
    }
    Ok(())
}

fn validate_candidate_grid(
    candidates: &[LandingCandidateV3],
    descriptor_json: Option<&str>,
) -> PyResult<String> {
    if candidates.is_empty() {
        return Err(error("approach candidate grid must not be empty"));
    }
    if candidates.len() > 512 {
        return Err(error("approach candidate grid exceeds the 512-row bound"));
    }
    let mut seen = std::collections::BTreeSet::new();
    for candidate in candidates {
        if !candidate.coast_ticks.is_multiple_of(COMMAND_TICKS)
            || candidate.duration_ticks == 0
            || !candidate.duration_ticks.is_multiple_of(COMMAND_TICKS)
            || candidate
                .coast_ticks
                .checked_add(candidate.duration_ticks)
                .and_then(|ticks| ticks.checked_add(SELECTOR_RESIDUAL_TICKS))
                .is_none_or(|ticks| ticks > ORIGINAL_HORIZON_TICKS)
        {
            return Err(error(
                "candidate clocks must be even and within the original horizon",
            ));
        }
        if candidate.vertical_shape_mps2.is_some()
            || !candidate.horizontal_braking_bias.is_finite()
            || candidate.horizontal_braking_bias.to_bits() != 0.0_f64.to_bits()
        {
            return Err(error(
                "approach candidate grid must be unshaped and use positive zero horizontal bias",
            ));
        }
        if !seen.insert((candidate.coast_ticks, candidate.duration_ticks)) {
            return Err(error("approach candidate grid contains duplicate rows"));
        }
    }
    let production = scripted_braking_grid();
    let version_claim = descriptor_json
        .map(decode::<AgentDescriptorV1>)
        .transpose()?
        .and_then(|descriptor| {
            descriptor
                .configuration
                .get("candidate_grid_version")
                .and_then(serde_json::Value::as_str)
                .map(str::to_owned)
        });
    if candidates == production {
        if version_claim
            .as_deref()
            .is_some_and(|version| version != SCRIPTED_GRID_VERSION)
        {
            return Err(error(
                "descriptor candidate-grid version does not match exact rows",
            ));
        }
        return Ok(SCRIPTED_GRID_VERSION.to_owned());
    }
    if version_claim.as_deref() != Some(EXPLICIT_GRID_VERSION) {
        return Err(error(
            "non-production candidate rows require explicit_candidate_grid_v1 in descriptor",
        ));
    }
    Ok(EXPLICIT_GRID_VERSION.to_owned())
}

pub(super) fn scripted_braking_grid() -> Vec<LandingCandidateV3> {
    use std::collections::BTreeSet;
    let mut pairs = BTreeSet::new();
    for coast_s in [0_u64, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10] {
        for duration_s in [6_u64, 8, 10, 12, 14, 16, 18, 20, 24, 30, 36] {
            pairs.insert((coast_s * PHYSICS_HZ, duration_s * PHYSICS_HZ));
        }
    }
    for coast_ticks in [60_u64, 90, 120, 180, 240, 360] {
        for duration_s in [
            6_u64, 8, 10, 12, 14, 16, 18, 20, 24, 30, 36, 42, 48, 54, 60, 66, 72, 80, 89,
        ] {
            pairs.insert((coast_ticks, duration_s * PHYSICS_HZ));
        }
    }
    pairs
        .into_iter()
        .filter(|(coast, duration)| {
            coast + duration + SELECTOR_RESIDUAL_TICKS <= ORIGINAL_HORIZON_TICKS
        })
        .map(|(coast_ticks, duration_ticks)| LandingCandidateV3 {
            coast_ticks,
            duration_ticks,
            vertical_shape_mps2: None,
            horizontal_braking_bias: 0.0,
        })
        .collect()
}

fn candidate_grid_sha256(candidates: &[LandingCandidateV3]) -> PyResult<String> {
    let mut digest = Sha256::new();
    digest.update(serde_json::to_vec(candidates).map_err(error)?);
    Ok(format!("{:x}", digest.finalize()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use pd_core::TerrainDefinition;

    fn scenario() -> ScenarioSpec {
        serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap()
    }

    fn retrograde_scenario(vx: f64, vy: f64, y: f64) -> ScenarioSpec {
        let mut value = scenario();
        value.sim.max_time_s = 90.0;
        value.initial_state.position_m = pd_core::Vec2::new(-800.0, y);
        value.initial_state.velocity_mps = pd_core::Vec2::new(vx, vy);
        value.initial_state.attitude_rad =
            value.initial_state.velocity_mps.retrograde_attitude_rad();
        value.initial_state.angular_rate_radps = 0.0;
        value.world.terrain = TerrainDefinition::Heightfield {
            points_m: vec![
                pd_core::Vec2::new(-4_000.0, 0.0),
                pd_core::Vec2::new(4_000.0, 0.0),
            ],
        };
        value
    }

    fn small_grid() -> Vec<LandingCandidateV3> {
        vec![LandingCandidateV3 {
            coast_ticks: 0,
            duration_ticks: 720,
            vertical_shape_mps2: None,
            horizontal_braking_bias: 0.0,
        }]
    }

    fn selection_scenario() -> ScenarioSpec {
        let mut value = retrograde_scenario(0.0, -30.0, 800.0);
        value.initial_state.position_m.x = 0.0;
        value
    }

    fn first_feasible_candidate(scenario: &ScenarioSpec) -> LandingCandidateV3 {
        let context = pd_core::RunContext::from_scenario(scenario).unwrap();
        let observation = pd_core::SimulationState::new(&context)
            .unwrap()
            .build_observation(&context);
        let mut controller = ArrivalLandingController::new(
            scenario,
            ArrivalLandingProgram {
                arrival: None,
                land: true,
            },
        )
        .unwrap();
        controller.use_minimum_fuel_timing().unwrap();
        controller.frame(&observation, 2_500_000).unwrap();
        let search = controller.landing_search();
        assert!(
            !search.no_plan,
            "test fixture must admit a native landing candidate"
        );
        LandingCandidateV3 {
            coast_ticks: search.chosen_coast_ticks.unwrap(),
            duration_ticks: search.chosen_duration_ticks.unwrap(),
            vertical_shape_mps2: search.chosen_vertical_shape_mps2,
            horizontal_braking_bias: search.chosen_horizontal_braking_bias.unwrap_or(0.0),
        }
    }

    fn descriptor_for(grid_version: &str) -> String {
        json(&AgentDescriptorV1 {
            schema_version: 1,
            implementation: "approach-test-v1".into(),
            checkpoint_sha256: None,
            configuration: serde_json::json!({
                "candidate_grid_version": grid_version
            }),
        })
        .unwrap()
    }

    fn episode_json(scenario: &ScenarioSpec, grid: &[LandingCandidateV3]) -> ApproachEpisode {
        ApproachEpisode::new(
            &json(scenario).unwrap(),
            &json(&grid.to_vec()).unwrap(),
            false,
            Some(&descriptor_for(EXPLICIT_GRID_VERSION)),
            None,
            false,
            false,
        )
        .unwrap()
    }

    fn run_until_done(episode: &mut ApproachEpisode, first_action: u8, limit: u64) {
        Python::attach(|py| {
            let mut action = first_action;
            loop {
                let (_, _, done, _) = episode.step(py, action, limit).unwrap();
                if done {
                    break;
                }
                action = 2;
            }
        });
    }

    #[test]
    fn catalog_identity_cache_and_forced_preview_bind_the_native_prefix() {
        let mut sc = retrograde_scenario(40.0, -15.0, 900.0);
        sc.sim.sample_hz = Some(120);
        let make = |captured| {
            ApproachEpisode::new(
                &json(&sc).unwrap(),
                &json(&small_grid()).unwrap(),
                captured,
                Some(&descriptor_for(EXPLICIT_GRID_VERSION)),
                None,
                false,
                false,
            )
            .unwrap()
        };
        let req = r#"{"lateral":null,"min_time_gain_s":0.0}"#;
        let limit = 2_000_000;
        Python::attach(|py| {
            let mut e = make(true);
            let fixed_raw = e.course_endpoints_v2(py, req, "fixed97_v1", limit).unwrap();
            let c: serde_json::Value = decode(&fixed_raw).unwrap();
            let searched = e.course_forecast_steps;
            assert_eq!(c["profiles_evaluated"], 97);
            assert_eq!(e.last_observation.physics_step, 0);
            assert_eq!(
                fixed_raw,
                e.course_endpoints_v2(py, req, "fixed97_v1", limit).unwrap()
            );
            assert_eq!(e.course_forecast_steps, searched);
            assert!(
                e.course_endpoints_v2(py, req, "fixed97_plus_retro_v1", limit)
                    .is_err()
            );
            let first = &c["endpoints"][0];
            assert_eq!(first["status"], "reached");
            let id = first["endpoint_id"].as_str().unwrap();
            let (_, _, done, _) = e
                .run_course_endpoint_v2(py, req, "fixed97_v1", id, limit)
                .unwrap();
            assert!(done);
            assert_eq!(e.course_forecast_steps, searched);
            let p: serde_json::Value = decode(&e.finish_course_preview_json().unwrap()).unwrap();
            assert_eq!(
                p["geometry"]["sample_count"].as_u64().unwrap(),
                1 + p["geometry"]["physical_steps"].as_u64().unwrap()
            );
            assert_eq!(
                p["info"]["course"]["command_sha256"],
                first["command_sha256"]
            );
            assert_eq!(
                p["info"]["course"]["actual_handoff"],
                first["predicted_handoff"]
            );
            assert_eq!(p["info"]["course"]["selected_endpoint_id"], id);
            assert_eq!(p["info"]["course"]["errors"], first["errors"]);
            assert!(e.finish_course_preview_json().is_err());

            let mut augmented = make(false);
            let v: serde_json::Value = decode(
                &augmented
                    .course_endpoints_v2(py, req, "fixed97_plus_retro_v1", limit)
                    .unwrap(),
            )
            .unwrap();
            assert_eq!(v["profiles_evaluated"], 98);
            assert_ne!(v["endpoints"][0]["endpoint_id"], id);
            assert_eq!(v["endpoints"][0]["command_sha256"], first["command_sha256"]);
            assert!(
                augmented
                    .run_course_endpoint_v2(py, req, "fixed97_plus_retro_v1", id, limit)
                    .is_err()
            );
            assert_eq!(augmented.last_observation.physics_step, 0);
            let retro = v["endpoints"]
                .as_array()
                .unwrap()
                .iter()
                .find(|row| row["profile"]["kind"] == "retrograde" && row["status"] == "reached")
                .unwrap();
            assert!(
                augmented
                    .run_course_endpoint_v2(
                        py,
                        req,
                        "fixed97_plus_retro_v1",
                        retro["endpoint_id"].as_str().unwrap(),
                        limit
                    )
                    .unwrap()
                    .2
            );
            assert!(augmented.finish_course_preview_json().is_err());
            assert!(augmented.finish_json().is_ok());

            let mut fresh = make(true);
            assert!(
                fresh
                    .run_course_endpoint_v2(py, req, "fixed97_v1", id, limit)
                    .unwrap()
                    .2
            );
            let again: serde_json::Value =
                decode(&fresh.finish_course_preview_json().unwrap()).unwrap();
            assert_eq!(again["geometry"], p["geometry"]);
            assert_eq!(again["info"], p["info"]);
        });
    }

    const SEQ_LIMIT: u64 = 20_000_000;
    const TIME_REQ: &str = r#"{"lateral":null,"min_time_gain_s":0.4}"#;
    const BANK: &str = "fixed97_plus_retro_v1";

    fn sequential_fixture(captured: bool) -> ApproachEpisode {
        let mut sc = retrograde_scenario(15.0, -30.0, 850.0);
        sc.initial_state.position_m.x = -100.0;
        sc.sim.sample_hz = Some(120);
        ApproachEpisode::new(
            &json(&sc).unwrap(),
            &json(&scripted_braking_grid()).unwrap(),
            captured,
            None,
            None,
            false,
            true,
        )
        .unwrap()
    }

    fn sequential_episode(scenario: &ScenarioSpec) -> ApproachEpisode {
        ApproachEpisode::new(
            &json(scenario).unwrap(),
            &json(&scripted_braking_grid()).unwrap(),
            false,
            None,
            None,
            false,
            true,
        )
        .unwrap()
    }

    fn late_steep_undershoot_21() -> ScenarioSpec {
        let mut scenario =
            retrograde_scenario(147.11977350546675, -48.374807386839024, 522.2197426542438);
        scenario.initial_state.position_m.x = -1013.0128126379523;
        scenario.sim.sample_hz = Some(120);
        scenario.seed = 11_736_309;
        scenario
    }

    fn safe_vertical_landing_scenario() -> ScenarioSpec {
        let mut scenario = retrograde_scenario(0.0, -30.0, 800.0);
        scenario.initial_state.position_m.x = 0.0;
        scenario.sim.sample_hz = Some(120);
        scenario
    }

    fn admit_test_prefix(
        py: Python<'_>,
        e: &mut ApproachEpisode,
    ) -> (serde_json::Value, serde_json::Value) {
        let origin = e.last_observation.clone();
        let c: serde_json::Value =
            decode(&e.sequential_catalog(py, TIME_REQ, BANK, SEQ_LIMIT).unwrap()).unwrap();
        let candidate = c["endpoints"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|row| row["status"] == "reached" && row["fuel_used_kg"].as_f64().unwrap() > 0.0)
            .min_by(|a, b| {
                a["fuel_used_kg"]
                    .as_f64()
                    .unwrap()
                    .total_cmp(&b["fuel_used_kg"].as_f64().unwrap())
                    .then_with(|| a["cutoff_tick"].as_u64().cmp(&b["cutoff_tick"].as_u64()))
                    .then_with(|| {
                        a["profile"]["index"]
                            .as_u64()
                            .cmp(&b["profile"]["index"].as_u64())
                    })
            })
            .unwrap()
            .clone();
        let id = candidate["endpoint_id"].as_str().unwrap();
        assert!(e.sequential_apply(py, id, SEQ_LIMIT).is_err());
        assert!(e.sequential_preview(py, Some(id), SEQ_LIMIT).is_err());
        let work = e.work_used();
        let comparator: serde_json::Value =
            decode(&e.sequential_preview(py, None, SEQ_LIMIT).unwrap()).unwrap();
        assert_eq!(
            Some(e.work_used() - work),
            comparator["branch_work"].as_u64()
        );
        let before_candidate = e.work_used();
        let trial: serde_json::Value =
            decode(&e.sequential_preview(py, Some(id), SEQ_LIMIT).unwrap()).unwrap();
        assert_eq!(
            Some(e.work_used() - before_candidate),
            trial["branch_work"].as_u64()
        );
        assert_eq!(e.last_observation, origin);
        assert_eq!(trial["origin_tick"], origin.physics_step);
        assert_eq!(trial["handoff"], candidate["predicted_handoff"]);
        assert_eq!(trial["landed"], true);
        assert!(e.sequential_reject(py, SEQ_LIMIT).is_err());
        let applied: serde_json::Value =
            decode(&e.sequential_apply(py, id, SEQ_LIMIT).unwrap()).unwrap();
        assert_eq!(applied["observation"], candidate["predicted_handoff"]);
        assert_eq!(applied["stop"], serde_json::Value::Null);
        assert!(e.controller.is_none());
        assert!(e.handoff.is_none());
        assert!(e.last_observation.physics_step.is_multiple_of(POLICY_TICKS));
        assert!(e.sequential_catalog(py, TIME_REQ, BANK, SEQ_LIMIT).is_err());
        (candidate, trial)
    }

    #[test]
    fn sequential_zero_tick_direct_and_course_commit_have_legacy_flight_parity() {
        Python::attach(|py| {
            for correction in [false, true] {
                let mut e = sequential_fixture(false);
                e.sequential_start(py, 0, SEQ_LIMIT, false).unwrap();
                let mut old = sequential_fixture(true);
                if correction {
                    let (candidate, trial) = admit_test_prefix(py, &mut e);
                    old.run_course_endpoint_v2(
                        py,
                        TIME_REQ,
                        BANK,
                        candidate["endpoint_id"].as_str().unwrap(),
                        SEQ_LIMIT,
                    )
                    .unwrap();
                    assert_eq!(trial["physical_steps"], old.last_observation.physics_step);
                } else {
                    old.step(py, 2, SEQ_LIMIT).unwrap();
                }
                e.sequential_commit(py, SEQ_LIMIT).unwrap();
                let actual: serde_json::Value = decode(&e.finish_json().unwrap()).unwrap();
                let original: serde_json::Value =
                    decode(&old.finish_course_preview_json().unwrap()).unwrap();
                assert_eq!(actual["summary"], original["summary"]);
                assert_eq!(
                    actual["info"]["fingerprint"],
                    original["info"]["fingerprint"]
                );
                assert_eq!(
                    actual["info"]["sequential"]["geometry"],
                    original["geometry"]
                );
                assert_eq!(actual["info"]["handoff"], original["info"]["handoff"]);
            }
        });
    }

    #[test]
    fn sequential_offset_course_wait_commit_captures_continuous_clocks_geometry_and_replay() {
        Python::attach(|py| {
            let mut production = sequential_fixture(true);
            production
                .sequential_start(py, 60, SEQ_LIMIT, false)
                .unwrap();
            let mut reference = sequential_fixture(false);
            reference.sequential_start(py, 0, SEQ_LIMIT, false).unwrap();
            reference.sequential_wait(py, SEQ_LIMIT).unwrap();
            assert_eq!(
                production.physical_json().unwrap(),
                reference.physical_json().unwrap()
            );
            let mut proof = None;
            for e in [&mut reference, &mut production] {
                let (candidate, _) = admit_test_prefix(py, e);
                let cutoff = e.last_observation.clone();
                let work = e.work_used();
                e.sequential_wait(py, SEQ_LIMIT).unwrap();
                assert_eq!(e.work_used() - work, POLICY_TICKS);
                assert_eq!(
                    e.last_observation.physics_step,
                    cutoff.physics_step + POLICY_TICKS
                );
                assert_eq!(e.last_observation.fuel_kg, cutoff.fuel_kg);
                assert_eq!(e.maneuver.held_attitude_rad, Some(cutoff.attitude_rad));
                let commit_origin = e.last_observation.clone();
                e.sequential_commit(py, SEQ_LIMIT).unwrap();
                let info = e.info().unwrap();
                assert_eq!(
                    info["course"]["actual_handoff"],
                    candidate["predicted_handoff"]
                );
                assert_eq!(
                    info["course"]["command_sha256"],
                    candidate["command_sha256"]
                );
                assert_eq!(e.handoff.as_ref(), Some(&commit_origin));
                if let Some((fingerprint, geometry)) = &proof {
                    assert_eq!(fingerprint, &info["fingerprint"]);
                    assert_eq!(geometry, &info["sequential"]["geometry"]);
                } else {
                    proof = Some((
                        info["fingerprint"].clone(),
                        info["sequential"]["geometry"].clone(),
                    ));
                }
            }
            let path = std::env::temp_dir().join(format!(
                "pd-sequential-replay-{}-{}",
                std::process::id(),
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap()
                    .as_nanos()
            ));
            let sealed: serde_json::Value =
                decode(&production.save_capture(path.to_str().unwrap()).unwrap()).unwrap();
            assert_eq!(sealed["integrity_passed"], true);
            assert_eq!(sealed["replay"]["complete_episode_verified"], true);
            assert_eq!(sealed["replay"]["physical_prefix_verified"], true);
            assert_eq!(sealed["neutral_replay_passes"], 3);
            let ev: serde_json::Value =
                serde_json::from_slice(&std::fs::read(path.join("evaluation.json")).unwrap())
                    .unwrap();
            let capture: pd_core::BoundedRunArtifactsV1 =
                serde_json::from_value(ev["execution"]["episode"].clone()).unwrap();
            assert_eq!(
                course::preview_geometry(&capture, 0.0).unwrap(),
                sealed["info"]["sequential"]["geometry"]
            );
            std::fs::remove_dir_all(path).unwrap();
        });
    }

    #[test]
    fn sequential_wait_holds_the_unwrapped_post_correction_attitude_on_both_sides() {
        Python::attach(|py| {
            for sign in [1.0, -1.0] {
                // A turn across the angle seam leaves the live craft at +/-3π/2.
                let mut sc = retrograde_scenario(
                    sign * 122.48744033366623,
                    5.831476799755919,
                    550.2961512497182,
                );
                sc.initial_state.position_m.x = -sign * 1349.4131579403795;
                sc.sim.sample_hz = Some(120);
                let mut e = ApproachEpisode::new(
                    &json(&sc).unwrap(),
                    &json(&scripted_braking_grid()).unwrap(),
                    true,
                    None,
                    None,
                    false,
                    true,
                )
                .unwrap();
                e.sequential_start(py, 0, SEQ_LIMIT, false).unwrap();
                e.sequential_wait(py, SEQ_LIMIT).unwrap();
                let request = json(&serde_json::json!({"lateral":{
                    "center_shift_m":-sign * 13.057441423997444, "half_width_m":25.0
                }, "min_time_gain_s":0.0}))
                .unwrap();
                let catalog: serde_json::Value =
                    decode(&e.sequential_catalog(py, &request, BANK, SEQ_LIMIT).unwrap()).unwrap();
                let target = sign * std::f64::consts::FRAC_PI_2;
                let candidate = catalog["endpoints"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .find(|row| {
                        row["cutoff_tick"] == 300
                            && row["profile"]["target_attitude_rad"].as_f64() == Some(target)
                            && row["profile"]["turn_before_power"] == true
                            && row["profile"]["throttle_frac"] == 0.5
                    })
                    .unwrap();
                let id = candidate["endpoint_id"].as_str().unwrap();
                e.sequential_preview(py, None, SEQ_LIMIT).unwrap();
                e.sequential_preview(py, Some(id), SEQ_LIMIT).unwrap();
                e.sequential_apply(py, id, SEQ_LIMIT).unwrap();
                let cutoff = e.last_observation.clone();
                assert_eq!(cutoff.physics_step, 300);
                assert_eq!(cutoff.attitude_rad, -3.0 * target);
                for expected_tick in [360, 420] {
                    e.sequential_wait(py, SEQ_LIMIT).unwrap();
                    let held = e.live().unwrap().forecast_origin().1.held_command;
                    assert_eq!(held.target_attitude_rad, target);
                    assert_eq!(held.throttle_frac, 0.0);
                    assert_eq!(e.last_observation.physics_step, expected_tick);
                    assert_eq!(e.last_observation.attitude_rad, cutoff.attitude_rad);
                    assert_eq!(e.last_observation.fuel_kg, cutoff.fuel_kg);
                }
                e.sequential_commit(py, SEQ_LIMIT).unwrap();
                let (result, _) = e.finish().unwrap();
                let capture = result.capture.unwrap();
                let commands = capture
                    .run
                    .actions
                    .iter()
                    .filter(|a| (300..420).contains(&a.physics_step));
                assert_eq!(commands.clone().count(), 60);
                assert!(
                    commands
                        .into_iter()
                        .all(|a| a.command.target_attitude_rad == target
                            && a.command.throttle_frac == 0.0)
                );
            }
        });
    }

    #[test]
    fn sequential_rejection_advances_once_and_catalog_spans_relative_four_seconds() {
        Python::attach(|py| {
            let mut e = sequential_fixture(false);
            e.sequential_start(py, 540, SEQ_LIMIT, false).unwrap();
            let req = r#"{"lateral":null,"min_time_gain_s":1000.0}"#;
            let c: serde_json::Value =
                decode(&e.sequential_catalog(py, req, BANK, SEQ_LIMIT).unwrap()).unwrap();
            assert!(
                c["endpoints"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .all(|r| r["status"] != "reached")
            );
            assert!(
                c["endpoints"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .any(|r| r["cutoff_tick"] == 1020)
            );
            assert_eq!(e.last_observation.physics_step, 540);
            assert!(e.step(py, 2, SEQ_LIMIT).is_err());
            assert!(e.sequential_wait(py, SEQ_LIMIT).is_err());
            e.sequential_reject(py, SEQ_LIMIT).unwrap();
            let info = e.info().unwrap();
            let row = &info["sequential"]["transitions"][1];
            assert_eq!(row["action"], "reject");
            assert_eq!(row["start_tick"], 540);
            assert_eq!(row["end_tick"], 600);
            assert_eq!(row["selection"]["request"]["min_time_gain_s"], 1000.0);
            assert_eq!(e.last_observation.fuel_kg, ORIGINAL_FUEL_KG);
            assert!(e.course.is_none());
            assert!(e.sequential_catalog(py, TIME_REQ, BANK, SEQ_LIMIT).is_ok());
        });
    }

    #[test]
    fn sequential_reject_guard_commits_tick_300_landing_before_tick_360_crash() {
        Python::attach(|py| {
            let mut e = sequential_episode(&late_steep_undershoot_21());
            e.sequential_start(py, 300, 24_000_000, false).unwrap();
            let origin = e.last_observation.clone();
            assert_eq!(origin.physics_step, 300);
            assert!((origin.position_m.x + 645.2133788742904).abs() < 1e-9);
            assert!((origin.position_m.y - 370.52428668714634).abs() < 1e-9);
            assert!((origin.velocity_mps.y + 72.89980738683889).abs() < 1e-9);

            let empty: serde_json::Value = decode(
                &e.sequential_catalog(
                    py,
                    r#"{"lateral":null,"min_time_gain_s":1000.0}"#,
                    BANK,
                    24_000_000,
                )
                .unwrap(),
            )
            .unwrap();
            assert!(
                empty["endpoints"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .all(|row| row["status"] != "reached")
            );

            let receipt: serde_json::Value =
                decode(&e.sequential_reject(py, 24_000_000).unwrap()).unwrap();
            let guard = &receipt["rejection_guard"];
            assert_eq!(guard["decision"], "commit_current");
            assert_eq!(guard["reason"], "one_interval_delayed_direct_did_not_land");
            assert_eq!(guard["origin_tick"], 300);
            assert_eq!(guard["direct_landed"], true);

            let info = e.info().unwrap();
            let transition = &info["sequential"]["transitions"][1];
            let direct = &transition["selection"]["direct"];
            assert_eq!(direct["origin_tick"], 300);
            assert_eq!(direct["handoff"]["physics_step"], 300);
            assert_eq!(direct["landed"], true);
            assert_eq!(direct["outcome"], "landed_on_target");
            assert_eq!(direct["mission"], "success");
            assert_eq!(
                guard["direct_execution_ceiling"],
                direct["execution_ceiling"]
            );
            assert!(
                direct["execution_ceiling"].as_u64().unwrap()
                    >= direct["branch_work"].as_u64().unwrap()
            );
            assert_eq!(
                transition["selection"]["attempts"]
                    .as_array()
                    .unwrap()
                    .len(),
                0
            );

            let delayed = &guard["delayed_direct"];
            assert_eq!(delayed["origin_tick"], 300);
            assert_eq!(delayed["handoff"]["physics_step"], 360);
            assert_eq!(delayed["landed"], false);
            assert_eq!(delayed["outcome"], "crashed");
            assert_eq!(delayed["mission"], "failed_crash");
            assert_eq!(guard["delayed_preview_work"], delayed["branch_work"]);

            assert!(e.native_success);
            assert!(e.last_stop.is_some());
            assert_eq!(e.handoff.as_ref().unwrap().physics_step, 300);
            assert_eq!(
                e.last_observation.physics_step,
                direct["physical_steps"].as_u64().unwrap()
            );
            assert_eq!(
                (ORIGINAL_FUEL_KG - e.last_observation.fuel_kg).to_bits(),
                direct["fuel_kg"].as_f64().unwrap().to_bits()
            );
            assert!(e.work_used() <= 24_000_000);
            assert_eq!(receipt["work_used"].as_u64(), Some(e.work_used()));
            assert_eq!(transition["rejection_guard"], *guard);
            assert_eq!(transition["selection"]["direct"], *direct);
            assert_eq!(
                info["sequential_preview_steps"].as_u64().unwrap(),
                direct["branch_work"].as_u64().unwrap() + delayed["branch_work"].as_u64().unwrap()
            );
            let finished: serde_json::Value = decode(&e.finish_json().unwrap()).unwrap();
            assert_eq!(
                finished["summary"]["final_state"]["physical_outcome"],
                "landed_on_target"
            );
            assert_eq!(
                finished["summary"]["final_state"]["mission_outcome"],
                "success"
            );
        });
    }

    #[test]
    fn sequential_reject_guard_keeps_a_real_safe_60_tick_retry() {
        let scenario = safe_vertical_landing_scenario();
        Python::attach(|py| {
            let mut e = sequential_episode(&scenario);
            e.sequential_start(py, 0, 24_000_000, false).unwrap();
            let origin = e.last_observation.clone();
            let empty: serde_json::Value = decode(
                &e.sequential_catalog(
                    py,
                    r#"{"lateral":null,"min_time_gain_s":1000.0}"#,
                    BANK,
                    24_000_000,
                )
                .unwrap(),
            )
            .unwrap();
            assert!(
                empty["endpoints"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .all(|row| row["status"] != "reached")
            );

            let receipt: serde_json::Value =
                decode(&e.sequential_reject(py, 24_000_000).unwrap()).unwrap();
            let guard = &receipt["rejection_guard"];
            assert_eq!(guard["decision"], "continue_retry");
            assert_eq!(guard["reason"], "one_interval_delayed_direct_landed");
            assert_eq!(guard["direct_landed"], true);
            assert_eq!(guard["delayed_direct"]["landed"], true);
            assert_eq!(guard["delayed_direct"]["handoff"]["physics_step"], 60);
            assert_eq!(guard["delayed_direct"]["origin_tick"], 0);
            assert_eq!(receipt["observation"]["physics_step"], 60);
            assert_eq!(e.last_observation.physics_step, 60);
            assert_eq!(e.last_observation.sim_time_s, 0.5);
            assert_eq!(e.last_observation.fuel_kg, origin.fuel_kg);
            assert_eq!(
                e.last_observation,
                serde_json::from_value(guard["delayed_direct"]["handoff"].clone()).unwrap()
            );
            assert!(e.last_stop.is_none() && e.controller.is_none());
            let info = e.info().unwrap();
            assert_eq!(
                info["sequential"]["transitions"][1]["rejection_guard"],
                *guard
            );
            assert!(e.sequential_catalog(py, TIME_REQ, BANK, 24_000_000).is_ok());
        });
    }

    #[test]
    fn sequential_reject_guard_retries_when_current_direct_is_infeasible() {
        Python::attach(|py| {
            let mut e = sequential_episode(&late_steep_undershoot_21());
            e.sequential_start(py, 360, 24_000_000, false).unwrap();
            let origin = e.last_observation.clone();
            assert_eq!(origin.physics_step, 360);
            let empty: serde_json::Value = decode(
                &e.sequential_catalog(
                    py,
                    r#"{"lateral":null,"min_time_gain_s":1000.0}"#,
                    BANK,
                    24_000_000,
                )
                .unwrap(),
            )
            .unwrap();
            assert!(
                empty["endpoints"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .all(|row| row["status"] != "reached")
            );

            let receipt: serde_json::Value =
                decode(&e.sequential_reject(py, 24_000_000).unwrap()).unwrap();
            let guard = &receipt["rejection_guard"];
            assert_eq!(guard["decision"], "continue_retry");
            assert_eq!(guard["reason"], "current_direct_not_landed");
            assert_eq!(guard["origin_tick"], 360);
            assert_eq!(guard["direct_landed"], false);
            let info = e.info().unwrap();
            let transition = &info["sequential"]["transitions"][1];
            assert_eq!(transition["selection"]["direct"]["landed"], false);
            assert_eq!(transition["selection"]["direct"]["outcome"], "crashed");
            assert!(guard["delayed_direct"].is_null());
            assert_eq!(guard["delayed_preview_work"], 0);

            assert_eq!(receipt["observation"]["physics_step"], 420);
            assert_eq!(e.last_observation.physics_step, 420);
            assert_eq!(e.last_observation.sim_time_s, 3.5);
            assert_eq!(e.last_observation.fuel_kg, origin.fuel_kg);
            assert!(e.last_stop.is_none() && !e.native_success);
            assert_eq!(receipt["work_used"].as_u64(), Some(e.work_used()));
            assert_eq!(transition["rejection_guard"], *guard);
            assert!(e.sequential_catalog(py, TIME_REQ, BANK, 24_000_000).is_ok());
        });
    }

    #[test]
    fn sequential_reject_guard_preserves_current_landing_when_future_preview_is_limited() {
        const LARGE_LIMIT: u64 = 24_000_000;
        let scenario = safe_vertical_landing_scenario();
        let request = r#"{"lateral":null,"min_time_gain_s":1000.0}"#;
        let (work_before_direct, direct_branch_work) = Python::attach(|py| {
            let mut probe = sequential_episode(&scenario);
            probe.sequential_start(py, 300, LARGE_LIMIT, false).unwrap();
            probe
                .sequential_catalog(py, request, BANK, LARGE_LIMIT)
                .unwrap();
            let before_direct = probe.work_used();
            let direct: serde_json::Value =
                decode(&probe.sequential_preview(py, None, LARGE_LIMIT).unwrap()).unwrap();
            assert_eq!(direct["landed"], true);
            (before_direct, direct["branch_work"].as_u64().unwrap())
        });
        let direct_ceiling = direct_branch_work + direct_branch_work / 2;
        let limit = work_before_direct + 2 * direct_ceiling;
        assert!(limit < LARGE_LIMIT);

        Python::attach(|py| {
            let mut e = sequential_episode(&scenario);
            e.sequential_start(py, 300, limit, false).unwrap();
            e.sequential_catalog(py, request, BANK, limit).unwrap();
            assert_eq!(e.work_used(), work_before_direct);
            let direct: serde_json::Value =
                decode(&e.sequential_preview(py, None, limit).unwrap()).unwrap();
            assert_eq!(
                direct["landed"], true,
                "low-budget direct={direct}, pre={work_before_direct}, branch={direct_branch_work}, limit={limit}"
            );
            assert_eq!(direct["branch_work"], direct_branch_work);
            assert_eq!(direct["execution_ceiling"].as_u64(), Some(direct_ceiling));

            let receipt: serde_json::Value =
                decode(&e.sequential_reject(py, limit).unwrap()).unwrap();
            let guard = &receipt["rejection_guard"];
            assert_eq!(guard["decision"], "commit_current");
            assert_eq!(guard["reason"], "delayed_preview_work_limited");
            assert_eq!(guard["direct_landed"], true);
            assert_eq!(
                guard["direct_execution_ceiling"],
                direct["execution_ceiling"]
            );
            let delayed_ceiling =
                (limit - work_before_direct - direct_branch_work - direct_ceiling) / 2;
            let delayed_work = guard["delayed_preview_work"].as_u64().unwrap();
            assert!(delayed_ceiling >= POLICY_TICKS + COMMAND_TICKS);
            assert!(delayed_work > 0 && delayed_work <= delayed_ceiling);
            assert!(guard["delayed_direct"].is_null());
            assert_eq!(
                receipt["observation"]["physics_step"],
                direct["physical_steps"]
            );
            assert_eq!(
                e.last_observation.physics_step,
                direct["physical_steps"].as_u64().unwrap()
            );
            assert!(e.native_success);
            assert_eq!(
                (ORIGINAL_FUEL_KG - e.last_observation.fuel_kg).to_bits(),
                direct["fuel_kg"].as_f64().unwrap().to_bits()
            );
            assert!(e.work_used() <= limit);
            assert_eq!(receipt["work_used"].as_u64(), Some(e.work_used()));

            let info = e.info().unwrap();
            assert_eq!(
                info["sequential_preview_steps"].as_u64().unwrap(),
                direct_branch_work + delayed_work
            );
            assert_eq!(
                e.work_used(),
                info["physics_steps"].as_u64().unwrap()
                    + info["forecast_steps"].as_u64().unwrap()
                    + info["course_forecast_steps"].as_u64().unwrap()
                    + info["sequential_preview_steps"].as_u64().unwrap()
            );
            assert_eq!(
                info["sequential"]["transitions"][1]["rejection_guard"],
                *guard
            );
            let finished: serde_json::Value = decode(&e.finish_json().unwrap()).unwrap();
            assert_eq!(
                finished["summary"]["final_state"]["physical_outcome"],
                "landed_on_target"
            );
        });
    }

    #[test]
    fn sequential_single_decision_comparator_declines_into_same_tick_commit() {
        Python::attach(|py| {
            let mut baseline = sequential_fixture(false);
            let mut direct = sequential_fixture(false);
            baseline.sequential_start(py, 60, SEQ_LIMIT, true).unwrap();
            direct.sequential_start(py, 60, SEQ_LIMIT, false).unwrap();
            let req = r#"{"lateral":null,"min_time_gain_s":1000.0}"#;
            baseline
                .sequential_catalog(py, req, BANK, SEQ_LIMIT)
                .unwrap();
            direct.sequential_catalog(py, req, BANK, SEQ_LIMIT).unwrap();
            assert!(direct.sequential_decline_and_commit(py, SEQ_LIMIT).is_err());
            assert!(baseline.sequential_reject(py, SEQ_LIMIT).is_err());
            let preview: serde_json::Value =
                decode(&baseline.sequential_preview(py, None, SEQ_LIMIT).unwrap()).unwrap();
            let receipt: serde_json::Value = decode(
                &baseline
                    .sequential_decline_and_commit(py, SEQ_LIMIT)
                    .unwrap(),
            )
            .unwrap();
            assert!(receipt.get("rejection_guard").is_none());
            let info = baseline.info().unwrap();
            assert_eq!(info["handoff"]["physics_step"], 60);
            assert_eq!(
                info["sequential"]["transitions"][1]["action"],
                "decline_and_commit"
            );
            assert!(
                info["sequential"]["transitions"][1]
                    .get("rejection_guard")
                    .is_none()
            );
            assert_eq!(
                info["sequential"]["geometry"]["commands_sha256"],
                preview["commands_sha256"]
            );
            assert_eq!(
                info["sequential"]["geometry"]["physical_steps"],
                preview["physical_steps"]
            );
        });
    }

    #[test]
    fn sequential_catalog_and_branch_faults_charge_budget_without_live_advancement() {
        Python::attach(|py| {
            for limit in [61, 48_000] {
                let mut e = sequential_fixture(false);
                e.sequential_start(py, 60, limit, false).unwrap();
                let origin = e.last_observation.clone();
                if limit == 61 {
                    assert!(e.sequential_catalog(py, TIME_REQ, BANK, limit).is_err());
                } else {
                    e.sequential_catalog(py, TIME_REQ, BANK, limit).unwrap();
                    assert!(e.sequential_preview(py, None, limit).is_err());
                }
                let info: serde_json::Value = decode(&e.status_json().unwrap()).unwrap();
                assert_eq!(info["faulted"], true);
                assert!(info["fault_reason"].as_str().is_some());
                assert_eq!(info["physics_steps"], 60);
                let work_used = e.work_used();
                assert!(work_used <= limit && work_used > origin.physics_step);
                assert_eq!(info["work_used"].as_u64(), Some(work_used));
                if limit == 61 {
                    assert!(work_used >= limit - 2);
                } else {
                    assert!(work_used < limit - 2);
                    assert!(info["sequential_preview_steps"].as_u64().unwrap() > 0);
                }
                assert_eq!(e.last_observation, origin);
                assert!(e.sequential_wait(py, limit).is_err());
            }
        });
    }

    #[test]
    fn production_grid_is_the_exact_ordered_198_candidate_scripted_bank() {
        let grid = scripted_braking_grid();
        assert_eq!(grid.len(), 198);
        let mut descriptor = AgentDescriptorV1 {
            schema_version: 1,
            implementation: "approach-test-v1".into(),
            checkpoint_sha256: None,
            configuration: serde_json::json!({}),
        };
        descriptor.configuration.as_object_mut().unwrap().insert(
            "candidate_grid_version".into(),
            SCRIPTED_GRID_VERSION.into(),
        );
        assert_eq!(
            validate_candidate_grid(&grid, Some(&json(&descriptor).unwrap())).unwrap(),
            SCRIPTED_GRID_VERSION
        );
        let mut changed = grid.clone();
        changed.swap(0, 1);
        assert!(validate_candidate_grid(&changed, Some(&json(&descriptor).unwrap())).is_err());
    }

    #[test]
    fn candidate_grid_requires_an_explicit_version_and_unshaped_zero_bias_rows() {
        let grid = small_grid();
        assert!(validate_candidate_grid(&grid, None).is_err());
        let mut shaped = grid.clone();
        shaped[0].vertical_shape_mps2 = Some(0.5);
        assert!(
            validate_candidate_grid(&shaped, Some(&descriptor_for(EXPLICIT_GRID_VERSION))).is_err()
        );
        let mut biased = grid.clone();
        biased[0].horizontal_braking_bias = 0.1;
        assert!(
            validate_candidate_grid(&biased, Some(&descriptor_for(EXPLICIT_GRID_VERSION))).is_err()
        );
    }

    #[test]
    fn support_contract_rejects_changed_vehicle_clock_terrain_and_attitude() {
        validate_supported_scenario(&retrograde_scenario(140.0, -20.0, 450.0)).unwrap();
        let mut unsupported = retrograde_scenario(140.0, -20.0, 450.0);
        unsupported.sim.controller_hz = 30;
        assert!(validate_supported_scenario(&unsupported).is_err());
        let mut unsupported = retrograde_scenario(140.0, -20.0, 450.0);
        unsupported.vehicle.max_thrust_n += 1.0;
        assert!(validate_supported_scenario(&unsupported).is_err());
        let mut unsupported = retrograde_scenario(140.0, -20.0, 450.0);
        unsupported.world.terrain = TerrainDefinition::Heightfield {
            points_m: vec![
                pd_core::Vec2::new(-4_000.0, 0.0),
                pd_core::Vec2::new(4_000.0, 1.0),
            ],
        };
        assert!(validate_supported_scenario(&unsupported).is_err());
        let mut unsupported = retrograde_scenario(140.0, -20.0, 450.0);
        unsupported.initial_state.attitude_rad += 0.1;
        assert!(validate_supported_scenario(&unsupported).is_err());
        let value = serde_json::to_value(retrograde_scenario(140.0, -20.0, 450.0)).unwrap();
        let mut missing_attitude = value;
        missing_attitude["initial_state"]
            .as_object_mut()
            .unwrap()
            .remove("attitude_rad");
        assert!(
            ApproachEpisode::new(
                &missing_attitude.to_string(),
                &json(&small_grid()).unwrap(),
                false,
                Some(&descriptor_for(EXPLICIT_GRID_VERSION)),
                None,
                false,
                false,
            )
            .is_err()
        );
    }

    #[test]
    fn immediate_commit_selects_once_at_actual_initial_state_and_runs_to_native_end() {
        let scenario = selection_scenario();
        let grid = vec![first_feasible_candidate(&scenario)];
        let mut episode = episode_json(&scenario, &grid);
        Python::attach(|py| {
            let (features, reward, done, info) = episode.step(py, 2, 2_500_000).unwrap();
            assert!(done);
            assert_eq!(features.len(), 17);
            let info: serde_json::Value = decode(&info).unwrap();
            assert_eq!(info["decisions"].as_array().unwrap().len(), 1);
            assert_eq!(info["decisions"][0]["physics_step"], 0);
            assert_eq!(info["handoff"]["physics_step"], 0);
            assert_eq!(
                info["landing_search"]["selection_observation"],
                info["handoff"]
            );
            assert_eq!(info["landing_search"]["explicit_selection_complete"], true);
            assert_eq!(
                info["forecast_steps"],
                info["landing_search"]["forecast_steps"]
            );
            assert_eq!(info["stop"], "mission_terminal");
            assert_eq!(info["landing_search"]["no_plan"], false);
            assert!(info["feedback"].is_object());
            assert_eq!(
                reward,
                if info["native_success"] == true {
                    1.0
                } else {
                    0.0
                }
            );
        });
        let (result, info) = episode.finish().unwrap();
        assert!(result.summary.failure.is_none());
        assert_eq!(
            info["feedback"]["native_end"]["physics_step"],
            result.summary.final_state.physics_step
        );
    }

    #[test]
    fn repeated_coast_holds_captured_attitude_and_brake_repetition_does_not_rearm() {
        let mut s = retrograde_scenario(140.0, -20.0, 450.0);
        s.initial_state.attitude_rad += 0.05;
        let mut s = s.clone();
        s.initial_state.attitude_rad = s.initial_state.velocity_mps.retrograde_attitude_rad();
        let mut episode = episode_json(&s, &small_grid());
        Python::attach(|py| {
            let start = s.initial_state.attitude_rad;
            episode.step(py, 0, 2_500_000).unwrap();
            assert_eq!(episode.maneuver.held_attitude_rad, Some(start));
            let saved_target = episode.maneuver.held_attitude_rad;
            episode.step(py, 0, 2_500_000).unwrap();
            assert_eq!(episode.maneuver.held_attitude_rad, saved_target);

            episode.step(py, 1, 2_500_000).unwrap();
            assert_eq!(episode.maneuver.braking_sign, 1);
            let sign = episode.maneuver.braking_sign;
            let target = episode.maneuver.held_attitude_rad;
            episode.step(py, 1, 2_500_000).unwrap();
            assert_eq!(episode.maneuver.braking_sign, sign);
            assert_eq!(episode.maneuver.held_attitude_rad, target);
        });
        let info = episode.info().unwrap();
        assert_eq!(info["decisions"].as_array().unwrap().len(), 4);
    }

    #[test]
    fn brake_cutoff_is_latched_and_reentry_needs_speed_above_one_in_both_directions() {
        for direction in [-1.0, 1.0] {
            let mut maneuver = ManeuverState::new(0.3);
            let observation = |vx: f64, attitude: f64| {
                let mut value = retrograde_scenario(vx, -2.0, 100.0);
                value.initial_state.attitude_rad = attitude;
                let context = pd_core::RunContext::from_scenario(&value).unwrap();
                pd_core::SimulationState::new(&context)
                    .unwrap()
                    .build_observation(&context)
            };
            let entry = observation(20.0 * direction, 0.3);
            maneuver.transition(1, &entry);
            assert_eq!(maneuver.braking_sign, direction as i8);
            assert_eq!(
                maneuver
                    .command(&observation(1.0 * direction, 0.4))
                    .0
                    .throttle_frac,
                0.0
            );
            assert!(maneuver.braking_complete);
            let cutoff_attitude = maneuver.held_attitude_rad.unwrap();
            maneuver.command(&observation(20.0 * direction, -0.2));
            assert_eq!(maneuver.held_attitude_rad, Some(cutoff_attitude));

            maneuver.transition(0, &observation(0.5 * direction, -0.1));
            maneuver.transition(1, &observation(0.5 * direction, -0.1));
            assert_eq!(maneuver.braking_sign, 0);
            assert!(maneuver.braking_complete);
            assert_eq!(
                maneuver
                    .command(&observation(0.5 * direction, -0.1))
                    .0
                    .throttle_frac,
                0.0
            );

            maneuver.transition(0, &observation(10.0 * direction, -0.1));
            maneuver.transition(1, &observation(10.0 * direction, -0.1));
            assert_eq!(maneuver.braking_sign, direction as i8);
            assert!(!maneuver.braking_complete);
        }
    }

    #[test]
    fn reflected_braking_flights_reflect_full_final_state_and_held_attitude_command() {
        let positive = retrograde_scenario(140.0, -20.0, 450.0);
        let mut negative = retrograde_scenario(-140.0, -20.0, 450.0);
        negative.initial_state.position_m.x = 800.0;
        let mut positive_episode = episode_json(&positive, &small_grid());
        let mut negative_episode = episode_json(&negative, &small_grid());
        Python::attach(|py| {
            for episode in [&mut positive_episode, &mut negative_episode] {
                episode.step(py, 1, 2_500_000).unwrap();
                let (_, _, done, _) = episode.step(py, 2, 2_500_000).unwrap();
                assert!(done);
            }
        });
        let (positive_result, positive_info) = positive_episode.finish().unwrap();
        let (negative_result, negative_info) = negative_episode.finish().unwrap();
        let left = positive_result.summary.final_state;
        let right = negative_result.summary.final_state;
        assert_eq!(left.physics_step, right.physics_step);
        assert_eq!(left.sim_time_s, right.sim_time_s);
        assert!((left.position_m.x + right.position_m.x).abs() < 1e-8);
        assert!((left.position_m.y - right.position_m.y).abs() < 1e-8);
        assert!((left.velocity_mps.x + right.velocity_mps.x).abs() < 1e-8);
        assert!((left.velocity_mps.y - right.velocity_mps.y).abs() < 1e-8);
        assert!((left.attitude_rad + right.attitude_rad).abs() < 1e-8);
        assert_eq!(left.fuel_kg, right.fuel_kg);
        assert_eq!(left.physical_outcome, right.physical_outcome);
        assert_eq!(left.mission_outcome, right.mission_outcome);
        assert_eq!(
            left.held_command.throttle_frac,
            right.held_command.throttle_frac
        );
        assert!(
            (left.held_command.target_attitude_rad + right.held_command.target_attitude_rad).abs()
                < 1e-8
        );
        let positive_handoff_vx =
            positive_info["landing_search"]["selection_observation"]["velocity_mps"]["x"]
                .as_f64()
                .unwrap();
        let negative_handoff_vx =
            negative_info["landing_search"]["selection_observation"]["velocity_mps"]["x"]
                .as_f64()
                .unwrap();
        assert!((positive_handoff_vx + negative_handoff_vx).abs() < 1e-8);
    }

    #[test]
    fn noncommitting_contact_can_stop_between_policy_ticks() {
        let mut episode = episode_json(&retrograde_scenario(0.0, -12.0, 10.0), &small_grid());
        Python::attach(|py| {
            let (_, reward, done, info) = episode.step(py, 0, 2_500_000).unwrap();
            assert!(done);
            assert_eq!(reward, 0.0);
            let info: serde_json::Value = decode(&info).unwrap();
            let tick = info["physics_steps"].as_u64().unwrap();
            assert!(tick < POLICY_TICKS);
            assert!(!tick.is_multiple_of(POLICY_TICKS));
        });
    }

    #[test]
    fn no_plan_keeps_original_initial_attitude_without_resetting_live_state() {
        let mut scenario = retrograde_scenario(140.0, -20.0, 450.0);
        scenario.initial_state.position_m.x = -3_500.0;
        let tiny_impossible = small_grid();
        let custom_descriptor = descriptor_for(EXPLICIT_GRID_VERSION);
        let mut episode = ApproachEpisode::new(
            &json(&scenario).unwrap(),
            &json(&tiny_impossible).unwrap(),
            true,
            Some(&custom_descriptor),
            None,
            false,
            false,
        )
        .unwrap();
        Python::attach(|py| {
            episode.step(py, 1, 2_500_000).unwrap();
            episode.step(py, 2, 2_500_000).unwrap();
            let search = episode.controller.as_ref().unwrap().landing_search();
            assert_eq!(search.explicit_selection_complete, Some(true));
            assert!(search.no_plan);
            assert_eq!(
                search.selection_observation.as_ref().unwrap().physics_step,
                POLICY_TICKS
            );
            assert_eq!(episode.maneuver.mode, ApproachMode::Autoland);
        });
        let (result, info) = episode.finish().unwrap();
        let first_after_handoff = result
            .agent_updates
            .as_ref()
            .unwrap()
            .iter()
            .find(|update| update.physics_step == POLICY_TICKS)
            .unwrap();
        assert_eq!(
            first_after_handoff.frame.command.target_attitude_rad,
            scenario.initial_state.attitude_rad
        );
        assert_eq!(info["landing_search"]["no_plan"], true);
        assert!(result.summary.final_state.physics_step <= ORIGINAL_HORIZON_TICKS);
        assert!(result.summary.final_state.fuel_kg < scenario.vehicle.initial_fuel_kg);
    }

    #[test]
    fn original_deadline_and_fuel_continue_without_clock_reset() {
        let mut scenario = retrograde_scenario(0.0, 1_000.0, 1_000.0);
        scenario.initial_state.position_m.x = 0.0;
        let mut episode = episode_json(&scenario, &small_grid());
        Python::attach(|py| {
            let mut done = false;
            for _ in 0..(ORIGINAL_HORIZON_TICKS / POLICY_TICKS) {
                let (_, _, current_done, _) = episode.step(py, 0, 250_000).unwrap();
                done = current_done;
                if done {
                    break;
                }
            }
            assert!(done);
        });
        let (result, info) = episode.finish().unwrap();
        assert_eq!(info["physics_steps"], ORIGINAL_HORIZON_TICKS);
        assert_eq!(
            result.summary.final_state.physics_step,
            ORIGINAL_HORIZON_TICKS
        );
        assert_eq!(
            result.summary.final_state.fuel_kg,
            scenario.vehicle.initial_fuel_kg
        );
        assert_eq!(result.summary.final_state.sim_time_s, 90.0);
        assert_eq!(info["stop"], "scenario_horizon_reached");
    }

    #[test]
    fn inadequate_selector_work_fails_closed_and_keeps_charged_forecasts_visible() {
        let scenario = selection_scenario();
        let first = first_feasible_candidate(&scenario);
        let mut grid = vec![first.clone()];
        grid.extend((1..9).map(|index| LandingCandidateV3 {
            coast_ticks: first.coast_ticks,
            duration_ticks: first.duration_ticks + index * 120,
            vertical_shape_mps2: None,
            horizontal_braking_bias: 0.0,
        }));
        let mut episode = episode_json(&scenario, &grid);
        let error_value = Python::attach(|py| episode.step(py, 2, 1_000).unwrap_err());
        assert!(error_value.to_string().contains("resource limit"));
        let status: serde_json::Value = decode(&episode.status_json().unwrap()).unwrap();
        assert!(status["faulted"].as_bool().unwrap());
        assert_eq!(status["physics_steps"], 0);
        assert_eq!(status["forecast_steps"], 998);
        assert_eq!(status["work_used"], 998);
        assert_eq!(
            status["landing_search"]["explicit_selection_complete"],
            false
        );
        assert!(status["landing_search"]["chosen_candidate_index"].is_null());
        assert_eq!(status["decisions"][0]["action"], 2);
        assert!(episode.observation().is_err());
        assert!(episode.finish_json().is_err());
        assert!(episode.save_capture("unused").is_err());
        Python::attach(|py| assert!(episode.step(py, 0, 1_000).is_err()));
    }

    #[test]
    fn summary_and_capture_share_final_summary_feedback_and_upper_decisions() {
        let scenario = selection_scenario();
        let grid = vec![first_feasible_candidate(&scenario)];
        let mut summary = episode_json(&scenario, &grid);
        let descriptor = descriptor_for(EXPLICIT_GRID_VERSION);
        let mut captured = ApproachEpisode::new(
            &json(&scenario).unwrap(),
            &json(&grid).unwrap(),
            true,
            Some(&descriptor),
            None,
            false,
            false,
        )
        .unwrap();
        Python::attach(|py| {
            for action in [2] {
                let a = summary.step(py, action, 2_500_000).unwrap();
                let b = captured.step(py, action, 2_500_000).unwrap();
                assert_eq!(a.0, b.0);
                assert_eq!(a.1, b.1);
                assert_eq!(a.2, b.2);
                assert_eq!(a.3, b.3);
                if a.2 {
                    break;
                }
            }
        });
        let (summary_result, summary_info) = summary.finish().unwrap();
        let capture_path = std::env::temp_dir().join(format!(
            "pd-approach-capture-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let receipt: serde_json::Value = decode(
            &captured
                .save_capture(capture_path.to_str().unwrap())
                .unwrap(),
        )
        .unwrap();
        let capture_info = &receipt["info"];
        assert_eq!(summary_info, capture_info.clone());
        assert_eq!(
            receipt["native_replay_steps"],
            summary_result.summary.final_state.physics_step
        );
        assert_eq!(receipt["integrity_passed"], true);
        assert_eq!(receipt["replay"]["complete_episode_verified"], true);
        assert_eq!(receipt["neutral_replay_passes"], 3);
        assert_eq!(
            capture_info["feedback"]["native_end"]["physics_step"],
            summary_result.summary.final_state.physics_step
        );
        assert_eq!(capture_info["decisions"].as_array().unwrap().len(), 1);
        assert_eq!(capture_info["handoff"]["physics_step"], 0);
        std::fs::remove_dir_all(capture_path).unwrap();
    }

    #[test]
    fn invalid_action_off_grid_and_closed_calls_do_not_advance() {
        let mut episode = episode_json(&retrograde_scenario(140.0, -20.0, 450.0), &small_grid());
        Python::attach(|py| {
            assert!(episode.step(py, 3, 2_500_000).is_err());
            assert_eq!(episode.live().unwrap().observation().physics_step, 0);
            episode.last_observation.physics_step = 1;
            assert!(episode.step(py, 0, 2_500_000).is_err());
            assert_eq!(episode.live().unwrap().observation().physics_step, 0);
            episode.last_observation = episode.live().unwrap().observation();
        });
        run_until_done(&mut episode, 2, 2_500_000);
        let tick = episode.live().unwrap().observation().physics_step;
        Python::attach(|py| assert!(episode.step(py, 0, 2_500_000).is_err()));
        assert_eq!(episode.live().unwrap().observation().physics_step, tick);
    }
}
