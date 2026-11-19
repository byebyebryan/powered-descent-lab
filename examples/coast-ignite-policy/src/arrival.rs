//! Full native episodes for the opt-in arrival/composition characterization.
use super::calibration::{WitnessMonitor, WitnessRecipe, witness_command};
use super::*;
use pd_control::arrival_actuation::{AllocationRegime, ArrivalActuationProfile, ArrivalAllocation};
use pd_control::maneuver::{ArrivalLandingController, ArrivalLandingProgram, LandingCandidateV3};

enum Executor {
    Guidance(Box<ArrivalLandingController>),
    Witness {
        ctx: Box<pd_core::RunContext>,
        continuation_scenario: Option<Box<ScenarioSpec>>,
        continuation: Option<Box<ArrivalLandingController>>,
        recipe: WitnessRecipe,
        monitor: Box<WitnessMonitor>,
    },
}
impl Executor {
    fn frame(
        &mut self,
        o: &Observation,
        remaining: u64,
    ) -> Result<pd_control::ControllerFrame, String> {
        match self {
            Self::Guidance(c) => c.frame(o, remaining),
            Self::Witness {
                ctx,
                continuation_scenario,
                continuation,
                recipe,
                monitor,
            } => {
                monitor.inspect(o);
                if monitor.status != pd_control::ArrivalStatus::Active
                    && let Some(scenario) = continuation_scenario
                {
                    if continuation.is_none() {
                        *continuation = Some(Box::new(
                            ArrivalLandingController::landing_from_tick(scenario, o.physics_step)?,
                        ));
                    }
                    return continuation.as_mut().unwrap().frame(o, remaining);
                }
                let mut f =
                    pd_control::ControllerFrame::command_only(witness_command(ctx, o, recipe)?);
                f.phase = Some(
                    if o.physics_step < recipe.physics_ticks {
                        "independent_witness_prefix"
                    } else {
                        "witness_observation_tail"
                    }
                    .into(),
                );
                Ok(f)
            }
        }
    }
    fn feedback(&self) -> Option<ManeuverFeedbackV2> {
        match self {
            Self::Guidance(c) => c.feedback(),
            Self::Witness { continuation, .. } => continuation.as_ref().and_then(|c| c.feedback()),
        }
    }
    fn arrival(&self) -> serde_json::Value {
        match self {
            Self::Guidance(c) => serde_json::to_value(c.arrival_feedback()).unwrap(),
            Self::Witness { monitor, .. } => monitor.json(),
        }
    }
    fn model_steps(&self) -> u64 {
        match self {
            Self::Guidance(c) => c.arrival_feedback().map_or(0, |a| a.model_steps),
            _ => 0,
        }
    }
    fn forecast_steps(&self) -> u64 {
        match self {
            Self::Guidance(c) => c.landing_search().forecast_steps,
            Self::Witness { continuation, .. } => continuation
                .as_ref()
                .map_or(0, |c| c.landing_search().forecast_steps),
        }
    }
    fn work_steps(&self) -> u64 {
        self.model_steps() + self.forecast_steps()
    }
    fn selection_wall_ns(&self) -> Option<u64> {
        match self {
            Self::Guidance(c) => c.selection_wall_ns(),
            Self::Witness { continuation, .. } => {
                continuation.as_ref().and_then(|c| c.selection_wall_ns())
            }
        }
    }
    fn landing_search(&self) -> serde_json::Value {
        match self {
            Self::Guidance(c) => serde_json::to_value(c.landing_search()).unwrap(),
            Self::Witness { continuation, .. } => continuation.as_ref().map_or_else(
                || serde_json::to_value(LandingSearchFeedback::default()).unwrap(),
                |c| serde_json::to_value(c.landing_search()).unwrap(),
            ),
        }
    }
    fn allocation(&self) -> Option<ArrivalAllocation> {
        match self {
            Self::Guidance(c) => c.arrival_feedback()?.actuation.as_ref()?.last,
            _ => None,
        }
    }
    fn native_end(&mut self, o: &Observation, end: NativeEndV1) -> Result<(), String> {
        match self {
            Self::Guidance(c) => c.native_end(o, end),
            Self::Witness {
                monitor,
                continuation,
                ..
            } => {
                monitor.inspect(o);
                if monitor.status == pd_control::ArrivalStatus::Active {
                    monitor.status = pd_control::ArrivalStatus::NativeEnd;
                    monitor.resolution = Some(o.clone());
                }
                if let Some(c) = continuation {
                    c.native_end(o, end)?;
                }
                Ok(())
            }
        }
    }
}

#[derive(Default, Serialize)]
struct ExecutionMeasurements {
    selection_wall_ns: Vec<u64>,
    planning_frame_wall_ns: Vec<u64>,
    ordinary_frame_wall_ns: Vec<u64>,
}

#[derive(Default, Serialize)]
struct PlantAllocation {
    updates: u64,
    aligned_updates: u64,
    aligned_tracking_updates: u64,
    maximum_aligned_forward_error_mps2: f64,
    maximum_aligned_requested_error_mps2: f64,
    maximum_aligned_tracking_error_mps2: f64,
    maximum_vector_projection_error_mps2: f64,
}
impl PlantAllocation {
    fn observe(
        &mut self,
        before: &Observation,
        after: &Observation,
        steps: u64,
        a: ArrivalAllocation,
    ) {
        if steps != 2 {
            return;
        }
        self.updates += 1;
        let actual = pd_core::Vec2::new(
            (after.velocity_mps.x - before.velocity_mps.x) * 60.0,
            (after.velocity_mps.y - before.velocity_mps.y) * 60.0 + before.gravity_mps2,
        );
        self.maximum_vector_projection_error_mps2 = self
            .maximum_vector_projection_error_mps2
            .max((actual - a.projected_accel_mps2).length());
        if (before.attitude_rad - a.command.target_attitude_rad).abs() < 1e-9
            && (after.attitude_rad - a.command.target_attitude_rad).abs() < 1e-9
        {
            self.aligned_updates += 1;
            self.maximum_aligned_forward_error_mps2 = self
                .maximum_aligned_forward_error_mps2
                .max((actual.length() - a.aligned_mean_accel_mps2).abs());
            self.maximum_aligned_requested_error_mps2 = self
                .maximum_aligned_requested_error_mps2
                .max((actual.length() - a.projected_magnitude_mps2).abs());
            if a.regime == AllocationRegime::Tracking {
                self.aligned_tracking_updates += 1;
                self.maximum_aligned_tracking_error_mps2 = self
                    .maximum_aligned_tracking_error_mps2
                    .max((actual.length() - a.projected_magnitude_mps2).abs());
            }
        }
    }
}

#[pyclass]
pub struct ArrivalEpisode {
    scenario: ScenarioSpec,
    episode: Option<Episode>,
    controller: Executor,
    profile: Option<ArrivalActuationProfile>,
    witness_recipe: Option<WitnessRecipe>,
    plant: Option<PlantAllocation>,
    descriptor: AgentDescriptorV1,
    fingerprint: Sha256,
    started: Instant,
    scope: Option<EvidenceScope>,
    before: Option<EvidenceSnapshotV1>,
    native_success: bool,
    minimum_fuel_timing: bool,
    extended_timing_bank: bool,
    recovery_timing: bool,
    no_plan_recovery: bool,
    explicit_timing_selection: Option<String>,
    candidate_grid: Option<Vec<LandingCandidateV3>>,
    measurements: Option<ExecutionMeasurements>,
}

#[pymethods]
impl ArrivalEpisode {
    #[new]
    #[allow(clippy::too_many_arguments)] // Preserve the existing Python argument order.
    #[pyo3(signature=(scenario_json, program_json, captured=false, descriptor_json=None, input_files=None, actuation_profile=None, witness_recipe_json=None, timing_selection=None, measure_timing=false, candidate_grid_json=None, no_plan_recovery=false))]
    fn new(
        scenario_json: &str,
        program_json: &str,
        captured: bool,
        descriptor_json: Option<&str>,
        input_files: Option<Vec<String>>,
        actuation_profile: Option<&str>,
        witness_recipe_json: Option<&str>,
        timing_selection: Option<&str>,
        measure_timing: bool,
        candidate_grid_json: Option<&str>,
        no_plan_recovery: bool,
    ) -> PyResult<Self> {
        let scenario: ScenarioSpec = decode(scenario_json)?;
        let program: ArrivalLandingProgram = decode(program_json)?;
        let profile: Option<ArrivalActuationProfile> = actuation_profile
            .map(|s| decode(&format!("\"{s}\"")))
            .transpose()?;
        let recipe: Option<WitnessRecipe> = witness_recipe_json.map(decode).transpose()?;
        let (minimum_fuel_timing, extended_timing_bank, recovery_timing) = match timing_selection {
            None | Some("first_feasible_v1") => (false, false, false),
            Some("minimum_fuel_grid_v1") => (true, false, false),
            Some("minimum_fuel_extended_grid_v1") => (true, true, false),
            Some("extended_grid_with_recovery_v2") => (true, true, true),
            Some("explicit_candidate_grid_v3" | "explicit_recovery_grid_v3") => {
                (false, false, false)
            }
            Some(_) => return Err(error("unknown timing selection profile")),
        };
        let explicit_timing_selection = timing_selection
            .filter(|selection| {
                matches!(
                    *selection,
                    "explicit_candidate_grid_v3" | "explicit_recovery_grid_v3"
                )
            })
            .map(str::to_owned);
        let candidate_grid: Option<Vec<LandingCandidateV3>> =
            candidate_grid_json.map(decode).transpose()?;
        if explicit_timing_selection.is_some() != candidate_grid.is_some() {
            return Err(error(
                "explicit timing selection and candidate_grid_json must be supplied together",
            ));
        }
        if no_plan_recovery
            && (explicit_timing_selection.as_deref() != Some("explicit_candidate_grid_v3")
                || program.arrival.is_some()
                || !program.land
                || recipe.is_some())
        {
            return Err(error(
                "NoPlan recovery requires a landing-only explicit candidate program",
            ));
        }
        if explicit_timing_selection.is_some() && recipe.is_some() {
            return Err(error(
                "explicit candidate timing requires the guidance executor",
            ));
        }
        if minimum_fuel_timing && recipe.is_some() {
            return Err(error("fuel-ranked timing requires the guidance executor"));
        }
        if measure_timing && recipe.is_some() {
            return Err(error("timing measurement requires the guidance executor"));
        }
        if profile.is_some() && recipe.is_some() {
            return Err(error(
                "witness and guidance profiles are mutually exclusive",
            ));
        }
        let mut controller = if let Some(recipe) = &recipe {
            if recipe.physics_ticks == 0
                || recipe.physics_ticks > 2400
                || !recipe.physics_ticks.is_multiple_of(2)
                || !recipe.prepare_ticks.is_multiple_of(2)
                || recipe.prepare_ticks >= recipe.physics_ticks
            {
                return Err(error("invalid bounded witness program"));
            }
            let ctx = pd_core::RunContext::from_scenario(&scenario).map_err(error)?;
            let o = pd_core::SimulationState::new(&ctx)
                .map_err(error)?
                .build_observation(&ctx);
            let request = program
                .arrival
                .clone()
                .ok_or_else(|| error("witness requires a bound arrival request"))?;
            let mut admission =
                pd_control::AirborneArrivalController::new(&scenario, 0).map_err(error)?;
            if admission.submit(&request, &o).map_err(error)? != AdmissionV2::Accepted {
                return Err(error("witness request admission failed"));
            }
            Executor::Witness {
                ctx: Box::new(ctx),
                continuation_scenario: program.land.then(|| Box::new(scenario.clone())),
                continuation: None,
                recipe: recipe.clone(),
                monitor: Box::new(WitnessMonitor::new(request, o)),
            }
        } else if let Some(profile) = profile {
            Executor::Guidance(Box::new(
                ArrivalLandingController::with_actuation_profile(
                    &scenario,
                    program.clone(),
                    profile,
                )
                .map_err(error)?,
            ))
        } else {
            Executor::Guidance(Box::new(
                ArrivalLandingController::new(&scenario, program.clone()).map_err(error)?,
            ))
        };
        if minimum_fuel_timing && let Executor::Guidance(c) = &mut controller {
            if recovery_timing {
                c.use_recovery_timing().map_err(error)?;
            } else if extended_timing_bank {
                c.use_extended_minimum_fuel_timing().map_err(error)?;
            } else {
                c.use_minimum_fuel_timing().map_err(error)?;
            }
        }
        if let Some(candidates) = &candidate_grid
            && let Executor::Guidance(c) = &mut controller
        {
            if explicit_timing_selection.as_deref() == Some("explicit_recovery_grid_v3") {
                c.use_explicit_recovery_candidates(candidates.clone())
                    .map_err(error)?;
            } else {
                c.use_explicit_candidates(candidates.clone())
                    .map_err(error)?;
            }
        }
        if measure_timing && let Executor::Guidance(c) = &mut controller {
            c.enable_timing_measurement().map_err(error)?;
        }
        if no_plan_recovery && let Executor::Guidance(c) = &mut controller {
            c.enable_no_plan_recovery().map_err(error)?;
        }
        let mut descriptor =
            descriptor_json
                .map(decode)
                .transpose()?
                .unwrap_or(AgentDescriptorV1 {
                    schema_version: 1,
                    implementation: "airborne-arrival-composition-v1".into(),
                    checkpoint_sha256: None,
                    configuration: serde_json::to_value(program).map_err(error)?,
                });
        if minimum_fuel_timing {
            descriptor
                .configuration
                .as_object_mut()
                .ok_or_else(|| error("timing descriptor configuration must be an object"))?
                .insert(
                    "timing_selection".into(),
                    if recovery_timing {
                        "extended_grid_with_recovery_v2"
                    } else if extended_timing_bank {
                        "minimum_fuel_extended_grid_v1"
                    } else {
                        "minimum_fuel_grid_v1"
                    }
                    .into(),
                );
        }
        if let Some(selection) = &explicit_timing_selection {
            let configuration = descriptor.configuration.as_object_mut().ok_or_else(|| {
                error("candidate timing descriptor configuration must be an object")
            })?;
            configuration.insert("timing_selection".into(), selection.clone().into());
            configuration.insert(
                "candidate_grid".into(),
                serde_json::to_value(candidate_grid.as_ref().unwrap()).map_err(error)?,
            );
        }
        if let Some(bound) = descriptor.configuration.get("no_plan_recovery")
            && bound.as_bool() != Some(no_plan_recovery)
        {
            return Err(error(
                "arrival descriptor recovery does not match the episode option",
            ));
        }
        if no_plan_recovery {
            descriptor
                .configuration
                .as_object_mut()
                .ok_or_else(|| error("recovery descriptor configuration must be an object"))?
                .insert("no_plan_recovery".into(), true.into());
        }
        descriptor.validate().map_err(error)?;
        let end = (scenario.sim.max_time_s * 120.0).floor() as u64;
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
            return Err(error("arrival requires active airborne original"));
        }
        let scope = captured.then(|| super::scope(input_files.unwrap_or_default()));
        let before = scope.as_ref().map(checked_snapshot).transpose()?;
        Ok(Self {
            scenario,
            episode: Some(episode),
            controller,
            descriptor,
            fingerprint: Sha256::new(),
            started: Instant::now(),
            scope,
            before,
            native_success: false,
            minimum_fuel_timing,
            extended_timing_bank,
            recovery_timing,
            no_plan_recovery,
            explicit_timing_selection,
            candidate_grid,
            measurements: measure_timing.then(ExecutionMeasurements::default),
            profile,
            witness_recipe: recipe,
            plant: profile.map(|_| PlantAllocation::default()),
        })
    }

    fn execute(&mut self, py: Python<'_>, work_limit: u64) -> PyResult<String> {
        while self.live()?.stop().is_none() {
            py.check_signals()?;
            let o = self.live()?.observation();
            let used = o.physics_step + self.controller.work_steps();
            // Preserve the legacy arrival-kernel reservation. The opt-in path
            // is landing-only and charges every forecast against the remaining
            // allowance passed to the controller.
            let reservation = if self.no_plan_recovery { 2 } else { 2_000_002 };
            if work_limit.saturating_sub(used) < reservation {
                return Err(error("insufficient per-update work reservation"));
            }
            let frame_started = self.measurements.as_ref().map(|_| Instant::now());
            let selection_before = self.controller.selection_wall_ns();
            let frame_result = self.controller.frame(&o, work_limit - used - 2);
            if let Some(measurements) = &mut self.measurements {
                let frame_ns = frame_started.unwrap().elapsed().as_nanos() as u64;
                if selection_before.is_none()
                    && let Some(selection_ns) = self.controller.selection_wall_ns()
                {
                    measurements.selection_wall_ns.push(selection_ns);
                    measurements.planning_frame_wall_ns.push(frame_ns);
                } else {
                    measurements.ordinary_frame_wall_ns.push(frame_ns);
                }
            }
            let frame = frame_result.map_err(error)?;
            let allocation = if frame.phase.as_deref() == Some("airborne_arrival") {
                self.controller.allocation()
            } else {
                None
            };
            self.fingerprint
                .update(serde_json::to_vec(&frame).map_err(error)?);
            let result = self
                .episode
                .as_mut()
                .unwrap()
                .step_frame(frame, None)
                .map_err(error)?;
            if let (Some(plant), Some(allocation)) = (&mut self.plant, allocation) {
                plant.observe(
                    &o,
                    &result.observation,
                    result.physics_steps_advanced,
                    allocation,
                );
            }
            self.fingerprint
                .update(serde_json::to_vec(&result).map_err(error)?);
            self.native_success = result.physical_outcome == PhysicalOutcome::LandedOnTarget
                && result.mission_outcome == MissionOutcome::Success;
            if matches!(
                result.stop,
                Some(pd_core::BoundedRunStopCauseV1::ExecutionInvalid)
            ) {
                return Err(error("native execution fault"));
            }
        }
        json(&self.info()?)
    }
    fn status_json(&self) -> PyResult<String> {
        json(&self.info()?)
    }
    fn measurements_json(&self) -> PyResult<String> {
        json(&self.measurements)
    }
    fn finish_json(&mut self) -> PyResult<String> {
        let (r, info) = self.finish()?;
        json(&serde_json::json!({"summary":r.summary,"info":info}))
    }
    fn save_capture(&mut self, output: &str) -> PyResult<String> {
        let before = self
            .before
            .clone()
            .ok_or_else(|| error("Summary has no capture scope"))?;
        let (result, info) = self.finish()?;
        let execution = BoundedAgentRunArtifactsV1 {
            descriptor: self.descriptor.clone(),
            episode: result.capture.ok_or_else(|| error("missing capture"))?,
            controller_updates: result.agent_updates.unwrap(),
            performance: RunPerformanceStats {
                wall_time_us: self.started.elapsed().as_micros() as u64,
                thread_cpu_time_us: None,
            },
        };
        if replay_fingerprint(&self.scenario, &execution).map_err(error)?
            != format!("{:x}", self.fingerprint.clone().finalize())
        {
            return Err(error("capture fingerprint differs"));
        }
        let evaluation = pd_eval::assess_execution(
            &self.scenario,
            execution,
            before,
            checked_snapshot(self.scope.as_ref().unwrap())?,
            true,
        )
        .map_err(error)?;
        if !evaluation.integrity_passed || !evaluation.replay.complete_episode_verified {
            return Err(error("physical/integrity proof failed"));
        }
        pd_eval::save_evaluation(Path::new(output), &evaluation).map_err(error)?;
        write_new(
            &Path::new(output).join("decisions.json"),
            json(&info)?.as_bytes(),
        )
        .map_err(error)?;
        json(
            &serde_json::json!({"info":info,"verified_target_landing":evaluation.verified_target_landing,"integrity_passed":evaluation.integrity_passed,"replay":evaluation.replay,"native_replay_steps":evaluation.execution.episode.final_state.physics_step,"neutral_replay_passes":3}),
        )
    }
}

impl ArrivalEpisode {
    fn live(&self) -> PyResult<&Episode> {
        self.episode
            .as_ref()
            .ok_or_else(|| error("episode consumed"))
    }
    fn info(&self) -> PyResult<serde_json::Value> {
        let e = self.live()?;
        let o = e.observation();
        let mut value = serde_json::json!({"physics_steps":o.physics_step,"stop":e.stop(),"fingerprint":format!("{:x}",self.fingerprint.clone().finalize()),"native_success":self.native_success,"observation":o,"feedback":self.controller.feedback(),"arrival":self.controller.arrival(),"landing_search":self.controller.landing_search(),"model_steps":self.controller.model_steps(),"forecast_steps":self.controller.forecast_steps()});
        if let Some(selection) = &self.explicit_timing_selection {
            value["timing_selection"] = selection.clone().into();
            value["candidate_grid"] =
                serde_json::to_value(self.candidate_grid.as_ref().unwrap()).map_err(error)?;
        } else if self.minimum_fuel_timing {
            value["timing_selection"] = if self.recovery_timing {
                "extended_grid_with_recovery_v2"
            } else if self.extended_timing_bank {
                "minimum_fuel_extended_grid_v1"
            } else {
                "minimum_fuel_grid_v1"
            }
            .into();
        }
        if let Some(profile) = self.profile {
            value["actuation_profile"] = serde_json::to_value(profile).map_err(error)?;
            value["plant_allocation"] = serde_json::to_value(&self.plant).map_err(error)?;
        }
        if let Some(recipe) = &self.witness_recipe {
            value["witness_recipe"] = serde_json::to_value(recipe).map_err(error)?;
        }
        Ok(value)
    }
    fn finish(&mut self) -> PyResult<(pd_run::EpisodeResultV1, serde_json::Value)> {
        if self.live()?.stop().is_none() {
            return Err(error("cannot finish active episode"));
        }
        let mut info = self.info()?;
        let observation = self.live()?.observation();
        let result = self.episode.take().unwrap().finish().map_err(error)?;
        if result.summary.failure.is_some() {
            return Err(error("native software fault"));
        }
        self.controller
            .native_end(&observation, (&result.summary).into())
            .map_err(error)?;
        info["feedback"] = serde_json::to_value(self.controller.feedback()).map_err(error)?;
        info["arrival"] = self.controller.arrival();
        if self.no_plan_recovery {
            info["landing_search"] = self.controller.landing_search();
        }
        Ok((result, info))
    }
}

#[cfg(test)]
mod explicit_timing_tests {
    use super::*;

    #[test]
    fn explicit_grid_binds_exact_order_to_descriptor_and_episode_info() {
        let scenario: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        let scenario_json = serde_json::to_string(&scenario).unwrap();
        let program = ArrivalLandingProgram {
            arrival: None,
            land: true,
        };
        let program_json = serde_json::to_string(&program).unwrap();
        let candidates = vec![
            LandingCandidateV3 {
                coast_ticks: 90,
                duration_ticks: 5_760,
                vertical_shape_mps2: None,
                horizontal_braking_bias: 0.0,
            },
            LandingCandidateV3 {
                coast_ticks: 90,
                duration_ticks: 5_760,
                vertical_shape_mps2: Some(0.5),
                horizontal_braking_bias: 0.25,
            },
        ];
        let candidate_grid_json = serde_json::to_string(&candidates).unwrap();
        let episode = ArrivalEpisode::new(
            &scenario_json,
            &program_json,
            false,
            None,
            None,
            None,
            None,
            Some("explicit_candidate_grid_v3"),
            false,
            Some(&candidate_grid_json),
            false,
        )
        .unwrap();
        assert_eq!(
            episode.descriptor.configuration["timing_selection"],
            "explicit_candidate_grid_v3"
        );
        assert_eq!(
            episode.descriptor.configuration["candidate_grid"],
            serde_json::to_value(&candidates).unwrap()
        );
        let info = episode.info().unwrap();
        assert_eq!(info["timing_selection"], "explicit_candidate_grid_v3");
        assert_eq!(
            info["candidate_grid"],
            serde_json::to_value(&candidates).unwrap()
        );
    }

    #[test]
    fn explicit_grid_requires_its_named_selector_and_grid_payload() {
        let scenario: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        let scenario_json = serde_json::to_string(&scenario).unwrap();
        let program_json = serde_json::to_string(&ArrivalLandingProgram {
            arrival: None,
            land: true,
        })
        .unwrap();
        let grid = r#"[{"coast_ticks":90,"duration_ticks":5760,"vertical_shape_mps2":null,"horizontal_braking_bias":0.0}]"#;
        assert!(
            ArrivalEpisode::new(
                &scenario_json,
                &program_json,
                false,
                None,
                None,
                None,
                None,
                Some("explicit_candidate_grid_v3"),
                false,
                None,
                false,
            )
            .is_err()
        );
        assert!(
            ArrivalEpisode::new(
                &scenario_json,
                &program_json,
                false,
                None,
                None,
                None,
                None,
                Some("minimum_fuel_grid_v1"),
                false,
                Some(grid),
                false,
            )
            .is_err()
        );
    }
}
