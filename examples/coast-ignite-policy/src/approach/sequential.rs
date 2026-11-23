//! Opt-in planner transitions over a single original bounded episode.
use super::*;
use pd_core::SimulationState;
use serde_json::{Value, json as value};

#[derive(Clone)]
pub(super) struct Geometry {
    sign: f64,
    pad_x: f64,
    prior: f64,
    maximum: f64,
    reverse: f64,
    command_hash: Sha256,
    commands: u64,
    samples: u64,
}

impl Geometry {
    fn new(o: &Observation, pad_x: f64) -> Self {
        let sign = if o.velocity_mps.x > 0.0 { 1.0 } else { -1.0 };
        let x = sign * (o.position_m.x - pad_x);
        Self {
            sign,
            pad_x,
            prior: x,
            maximum: x,
            reverse: 0.0,
            command_hash: Sha256::new(),
            commands: 0,
            samples: 1,
        }
    }

    pub(super) fn command(&mut self, tick: u64, command: Command) {
        course::hash_command(&mut self.command_hash, tick, command.clamped());
        self.commands += 1;
    }

    pub(super) fn sample(&mut self, state: &SimulationState) {
        let x = self.sign * (state.position_m.x - self.pad_x);
        self.maximum = self.maximum.max(x);
        self.reverse += (self.prior - x).max(0.0);
        self.prior = x;
        self.samples += 1;
    }

    fn metrics(&self, o: &Observation) -> Metrics {
        Metrics {
            fuel_kg: ORIGINAL_FUEL_KG - o.fuel_kg,
            overshoot_edge_m: (self.maximum - o.target_pad_half_width_m).max(0.0),
            reverse_travel_m: self.reverse,
            commands_sha256: format!("{:x}", self.command_hash.clone().finalize()),
            physical_steps: o.physics_step,
            command_count: self.commands,
            sample_count: self.samples,
        }
    }
}

#[derive(Clone, Serialize)]
struct Metrics {
    fuel_kg: f64,
    overshoot_edge_m: f64,
    reverse_travel_m: f64,
    commands_sha256: String,
    physical_steps: u64,
    command_count: u64,
    sample_count: u64,
}

#[derive(Clone, Serialize)]
struct Trial {
    origin_tick: u64,
    endpoint_id: Option<String>,
    landed: bool,
    outcome: PhysicalOutcome,
    mission: MissionOutcome,
    stop: BoundedRunStopCauseV1,
    handoff: Observation,
    branch_work: u64,
    work_used: u64,
    #[serde(skip_serializing_if = "Option::is_none")]
    execution_ceiling: Option<u64>,
    #[serde(flatten)]
    metrics: Metrics,
}

struct PreviewFacts {
    outcome: PhysicalOutcome,
    mission: MissionOutcome,
    stop: BoundedRunStopCauseV1,
}

struct PreviewAccounting {
    branch_work: u64,
    execution_ceiling: Option<u64>,
}

impl Trial {
    fn is_verified_landing(&self) -> bool {
        self.landed
            && self.outcome == PhysicalOutcome::LandedOnTarget
            && self.mission == MissionOutcome::Success
    }

    fn comparable_to(&self, direct: &Self) -> bool {
        let a = &self.metrics;
        let d = &direct.metrics;
        self.landed
            && (!direct.landed
                || (a.fuel_kg <= 1.10 * d.fuel_kg + 1e-8
                    && a.overshoot_edge_m <= d.overshoot_edge_m + 25.0 + 1e-8
                    && a.reverse_travel_m <= d.reverse_travel_m + 25.0 + 1e-8))
    }
}

#[derive(Serialize)]
struct RequestReview {
    request: Value,
    bank_id: String,
    scope_sha256: Option<String>,
    reason: Option<String>,
    work_before: u64,
    catalog_work: u64,
    direct: Option<Trial>,
    attempts: Vec<Trial>,
    selected_endpoint_id: Option<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    skipped_previews: Vec<SkippedPreview>,
}

#[derive(Clone, Serialize)]
struct SkippedPreview {
    endpoint_id: String,
    reason: String,
    work_used: u64,
}

#[derive(Clone, Serialize)]
struct RejectionGuard {
    decision: RejectionDecision,
    reason: RejectionReason,
    origin_tick: u64,
    direct_landed: bool,
    direct_execution_ceiling: u64,
    delayed_direct: Option<Trial>,
    delayed_stop: Option<BoundedRunStopCauseV1>,
    delayed_outcome: Option<PhysicalOutcome>,
    delayed_mission: Option<MissionOutcome>,
    delayed_preview_work: u64,
}

#[derive(Clone, Copy, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
enum RejectionDecision {
    ContinueRetry,
    CommitCurrent,
}

#[derive(Clone, Copy, Serialize)]
#[serde(rename_all = "snake_case")]
enum RejectionReason {
    CurrentDirectNotLanded,
    OneIntervalDelayedDirectLanded,
    OneIntervalDelayedDirectDidNotLand,
    RejectionCoastTerminatesBeforeHandoff,
    InsufficientWorkForDelayedPreview,
    DelayedPreviewWorkLimited,
}

pub(super) struct Session {
    start_tick: u64,
    single_decision_baseline: bool,
    pub(super) geometry: Geometry,
    pub(super) preview_work: u64,
    transitions: Vec<Value>,
    pending: Option<RequestReview>,
}

impl Session {
    fn new(start_tick: u64, geometry: Geometry, single_decision_baseline: bool) -> Self {
        Self {
            start_tick,
            single_decision_baseline,
            geometry,
            preview_work: 0,
            transitions: Vec::new(),
            pending: None,
        }
    }

    pub(super) fn info(&self, o: &Observation) -> Value {
        value!({
            "schema": "sequential-flat-approach-v1", "start_tick": self.start_tick,
            "geometry": self.geometry.metrics(o), "preview_work": self.preview_work,
            "single_decision_baseline":self.single_decision_baseline,
            "transitions": self.transitions, "pending": self.pending,
        })
    }
}

impl ApproachEpisode {
    fn seq(&self) -> PyResult<&Session> {
        self.sequential
            .as_ref()
            .ok_or_else(|| error("sequential session has not started"))
    }

    fn check_sequential(&self, limit: u64) -> PyResult<()> {
        self.ensure_observable()?;
        self.seq()?;
        if self.last_stop.is_some()
            || !self
                .last_observation
                .physics_step
                .is_multiple_of(POLICY_TICKS)
        {
            return Err(error("no eligible sequential decision"));
        }
        if self.work_limit != Some(limit) {
            return Err(error("cumulative work limit is fixed for the episode"));
        }
        Ok(())
    }

    fn transition_receipt(
        &mut self,
        action: &str,
        observation: Observation,
        work_before: u64,
        selection: Option<RequestReview>,
        rejection_guard: Option<RejectionGuard>,
    ) -> PyResult<String> {
        let work = self.work_used();
        let end = &self.last_observation;
        let rejection_guard = rejection_guard
            .as_ref()
            .map(serde_json::to_value)
            .transpose()
            .map_err(error)?;
        let mut record = value!({
            "action": action, "start_tick": observation.physics_step, "end_tick": end.physics_step,
            "observation": observation, "next_observation": end, "work_before": work_before,
            "work_after": work, "selection": selection, "stop": self.last_stop,
        });
        if let Some(guard) = &rejection_guard {
            record["rejection_guard"] = guard.clone();
        }
        self.sequential.as_mut().unwrap().transitions.push(record);
        let mut receipt = value!({"observation":end, "stop":self.last_stop, "work_used":work,
            "applied":self.course.is_some(), "faulted":self.faulted});
        if let Some(guard) = rejection_guard {
            receipt["rejection_guard"] = guard;
        }
        json(&receipt)
    }

    pub(super) fn start_sequential(
        &mut self,
        py: Python<'_>,
        start_tick: u64,
        limit: u64,
        single_decision_baseline: bool,
    ) -> PyResult<String> {
        self.ensure_observable()?;
        if self.work_limit.is_some()
            || self.last_observation.physics_step != 0
            || self.last_stop.is_some()
            || !start_tick.is_multiple_of(POLICY_TICKS)
            || start_tick >= self.end
        {
            return Err(error(
                "sequential start needs an untouched episode and an eligible absolute offset",
            ));
        }
        let initial = self.last_observation.clone();
        let pad_x = self.live()?.mission().target_pad.center_x_m;
        let config = &mut self.descriptor.configuration;
        if config
            .get("policy_start_tick")
            .is_some_and(|v| v.as_u64() != Some(start_tick))
            || config
                .get("single_decision_baseline")
                .is_some_and(|v| v.as_bool() != Some(single_decision_baseline))
        {
            return Err(error(
                "declared sequential offset or baseline mode differs from session",
            ));
        }
        config["action_version"] = "sequential-flat-approach-v1".into();
        config["action_map"] =
            value!({"0":"wait","1":"direct","2":"lateral","3":"time","4":"combined"});
        config["native_sequential"] = value!({
            "start_tick":start_tick, "planner_interval_ticks":POLICY_TICKS,
            "single_decision_baseline":single_decision_baseline, "max_applied_corrections":1,
        });
        self.sequential = Some(Session::new(
            start_tick,
            Geometry::new(&initial, pad_x),
            single_decision_baseline,
        ));
        self.work_limit = Some(limit);
        if start_tick > 0 {
            self.maneuver.transition(0, &initial);
            while self.last_stop.is_none() && self.last_observation.physics_step < start_tick {
                if let Err(err) = self.advance_policy_action(py, limit) {
                    return self.fault(err);
                }
            }
        }
        self.transition_receipt("start", initial, 0, None, None)
    }

    pub(super) fn open_request(
        &mut self,
        py: Python<'_>,
        request_json: &str,
        bank: &str,
        limit: u64,
    ) -> PyResult<String> {
        self.check_sequential(limit)?;
        if self.course.is_some() || self.seq()?.pending.is_some() {
            return Err(error("sequential correction unavailable or pending"));
        }
        let before = self.work_used();
        let request: Value = decode(request_json)?;
        let (raw, scope, reason) = if course::has_crossing(&self.last_observation) {
            self.build_course_catalog(py, request_json, bank, limit)?;
            let c = self.course_catalog.as_ref().unwrap();
            (json(c)?, Some(c.scope_sha256().to_owned()), None)
        } else {
            course::validate_request(request_json, bank)?;
            let reason = "no_projected_crossing";
            (
                json(
                    &value!({"schema":"course-endpoint-catalog-v2","bank_id":bank,"request":request,
                         "endpoints":[],"forecast_steps":0,"reason":reason}),
                )?,
                None,
                Some(reason.to_owned()),
            )
        };
        let catalog_work = self.work_used() - before;
        self.sequential.as_mut().unwrap().pending = Some(RequestReview {
            request,
            bank_id: bank.to_owned(),
            scope_sha256: scope,
            reason,
            work_before: before,
            catalog_work,
            direct: None,
            attempts: Vec::new(),
            selected_endpoint_id: None,
            skipped_previews: Vec::new(),
        });
        Ok(raw)
    }

    fn fork_for_preview(&self) -> PyResult<Self> {
        let seq = self.seq()?;
        Ok(Self {
            scenario: self.scenario.clone(),
            end: self.end,
            episode: Some(self.live()?.fork_summary()),
            controller: None,
            maneuver: self.maneuver.clone(),
            decisions: Vec::new(),
            handoff: None,
            descriptor: self.descriptor.clone(),
            candidate_grid: self.candidate_grid.clone(),
            candidate_grid_version: self.candidate_grid_version.clone(),
            no_plan_recovery: self.no_plan_recovery,
            evidence_scope: None,
            evidence_before: None,
            fingerprint: self.fingerprint.clone(),
            started: Instant::now(),
            native_success: false,
            live_steps: 0,
            course_forecast_steps: 0,
            course: None,
            course_catalog: None,
            sequential: Some(Session::new(
                seq.start_tick,
                seq.geometry.clone(),
                seq.single_decision_baseline,
            )),
            last_observation: self.last_observation.clone(),
            last_stop: None,
            work_limit: None,
            faulted: false,
            fault_reason: None,
            finished: false,
            measurements: None,
        })
    }

    fn trial_from_preview(
        &self,
        branch: &Self,
        origin_tick: u64,
        endpoint_id: Option<&str>,
        accounting: PreviewAccounting,
        facts: PreviewFacts,
    ) -> PyResult<Trial> {
        Ok(Trial {
            origin_tick,
            endpoint_id: endpoint_id.map(str::to_owned),
            landed: branch.native_success,
            outcome: facts.outcome,
            mission: facts.mission,
            stop: facts.stop,
            handoff: branch
                .handoff
                .clone()
                .ok_or_else(|| error("completed preview has no Poly handoff"))?,
            branch_work: accounting.branch_work,
            work_used: self.work_used(),
            execution_ceiling: accounting.execution_ceiling,
            metrics: branch.seq()?.geometry.metrics(&branch.last_observation),
        })
    }

    fn record_skipped_preview(
        &mut self,
        endpoint_id: &str,
        reason: &str,
        work_used: u64,
    ) -> PyResult<String> {
        let record = SkippedPreview {
            endpoint_id: endpoint_id.to_owned(),
            reason: reason.to_owned(),
            work_used,
        };
        self.sequential
            .as_mut()
            .and_then(|session| session.pending.as_mut())
            .ok_or_else(|| error("skipped preview has no pending request"))?
            .skipped_previews
            .push(record);
        json(&value!({
            "preview_skipped": true,
            "reason": reason,
            "work_used": work_used,
        }))
    }

    pub(super) fn preview_request(
        &mut self,
        py: Python<'_>,
        id: Option<&str>,
        limit: u64,
    ) -> PyResult<String> {
        self.check_sequential(limit)?;
        let r = self
            .seq()?
            .pending
            .as_ref()
            .ok_or_else(|| error("preview needs a bound correction request"))?;
        if let Some(direct) = &r.direct
            && id.is_none()
        {
            return json(direct);
        }
        let single = self.seq()?.single_decision_baseline;
        let prefix = if let Some(id) = id {
            if r.direct.is_none()
                || r.selected_endpoint_id.is_some()
                || r.attempts.len() + r.skipped_previews.len() >= 6
                || r.attempts
                    .iter()
                    .any(|a| a.endpoint_id.as_deref() == Some(id))
                || r.skipped_previews.iter().any(|a| a.endpoint_id == id)
            {
                return Err(error(
                    "preview requires the direct comparator and a new eligible candidate",
                ));
            }
            Some(
                self.course_catalog
                    .as_ref()
                    .ok_or_else(|| error("no supported course endpoints"))?
                    .prefix(id, true)?,
            )
        } else {
            None
        };
        let direct_probe_ceiling =
            id.is_none() && !single && r.direct.is_none() && r.selected_endpoint_id.is_none();
        let work_available = limit.saturating_sub(self.work_used());
        let fallback_reserve = if id.is_some() && !single {
            self.seq()?
                .pending
                .as_ref()
                .and_then(|r| r.direct.as_ref())
                .filter(|direct| direct.is_verified_landing())
                .and_then(|direct| direct.execution_ceiling)
                .unwrap_or(0)
        } else {
            0
        };
        let available = if direct_probe_ceiling {
            work_available / 2
        } else {
            work_available.saturating_sub(fallback_reserve)
        };
        if fallback_reserve > 0 && available < COMMAND_TICKS {
            let endpoint_id =
                id.ok_or_else(|| error("fallback-preserving preview has no endpoint"))?;
            return self.record_skipped_preview(
                endpoint_id,
                "insufficient_work_preserving_direct_fallback",
                0,
            );
        }
        let mut branch = self.fork_for_preview()?;
        let result = (|| {
            if let Some(prefix) = prefix {
                branch.fly_prefix(py, prefix, available)?;
            }
            branch.commit_and_run(py, available, branch.last_observation.clone())?;
            let result = branch.episode.take().unwrap().finish().map_err(error)?;
            if result.summary.failure.is_some() {
                return Err(error("native continuation encountered a bounded failure"));
            }
            branch
                .controller
                .as_mut()
                .unwrap()
                .native_end(&branch.last_observation, (&result.summary).into())
                .map_err(error)?;
            Ok(result.summary)
        })();
        let branch_work = branch.work_used();
        if fallback_reserve > 0
            && result
                .as_ref()
                .is_err_and(|err| is_preview_budget_error(py, err))
        {
            self.sequential
                .as_mut()
                .ok_or_else(|| error("sequential session has not started"))?
                .preview_work += branch_work;
            let endpoint_id =
                id.ok_or_else(|| error("fallback-preserving preview has no endpoint"))?;
            return self.record_skipped_preview(
                endpoint_id,
                "preview_work_limit_preserving_direct_fallback",
                branch_work,
            );
        }
        self.sequential.as_mut().unwrap().preview_work += branch_work;
        let summary = match result {
            Ok(x) => x,
            Err(err) => return self.fault(err),
        };
        let trial = self.trial_from_preview(
            &branch,
            self.last_observation.physics_step,
            id,
            PreviewAccounting {
                branch_work,
                execution_ceiling: direct_probe_ceiling.then_some(available),
            },
            PreviewFacts {
                outcome: summary.final_state.physical_outcome,
                mission: summary.final_state.mission_outcome,
                stop: summary.stop,
            },
        )?;
        let r = self.sequential.as_mut().unwrap().pending.as_mut().unwrap();
        if let Some(id) = id {
            if trial.comparable_to(r.direct.as_ref().unwrap()) {
                r.selected_endpoint_id = Some(id.to_owned());
            }
            r.attempts.push(trial.clone());
        } else {
            r.direct = Some(trial.clone());
        }
        json(&trial)
    }

    fn coast_one_policy_interval(
        &mut self,
        py: Python<'_>,
        limit: u64,
        origin: &Observation,
    ) -> PyResult<()> {
        self.maneuver.transition(0, origin);
        // Core integrates attitude continuously across the angle seam. Only the
        // hold command needs a bounded, equivalent target.
        if self.course.is_some()
            && let Some(held) = &mut self.maneuver.held_attitude_rad
            && held.abs() > std::f64::consts::PI
        {
            *held = (*held + std::f64::consts::PI).rem_euclid(std::f64::consts::TAU)
                - std::f64::consts::PI;
        }
        self.advance_policy_action(py, limit)
    }

    fn preview_rejection_delay(
        &mut self,
        py: Python<'_>,
        origin: &Observation,
        ceiling: u64,
    ) -> PyResult<RejectionDelayPreview> {
        let mut branch = self.fork_for_preview()?;
        let result = (|| {
            branch.coast_one_policy_interval(py, ceiling, origin)?;
            if branch.last_stop.is_some() {
                let (result, _) = branch.finish()?;
                if result.summary.failure.is_some() {
                    return Err(error(
                        "native delayed rejection coast encountered a bounded failure",
                    ));
                }
                return Ok(RejectionDelayRun::Terminal {
                    stop: result.summary.stop,
                    outcome: result.summary.final_state.physical_outcome,
                    mission: result.summary.final_state.mission_outcome,
                });
            }

            branch.commit_and_run(py, ceiling, branch.last_observation.clone())?;
            let result = branch.episode.take().unwrap().finish().map_err(error)?;
            if result.summary.failure.is_some() {
                return Err(error(
                    "native delayed continuation encountered a bounded failure",
                ));
            }
            branch
                .controller
                .as_mut()
                .unwrap()
                .native_end(&branch.last_observation, (&result.summary).into())
                .map_err(error)?;
            Ok(RejectionDelayRun::Completed(PreviewFacts {
                outcome: result.summary.final_state.physical_outcome,
                mission: result.summary.final_state.mission_outcome,
                stop: result.summary.stop,
            }))
        })();
        let branch_work = branch.work_used();
        self.sequential.as_mut().unwrap().preview_work += branch_work;
        match result {
            Ok(RejectionDelayRun::Completed(facts)) => Ok(RejectionDelayPreview {
                outcome: RejectionDelayOutcome::Completed(Box::new(self.trial_from_preview(
                    &branch,
                    origin.physics_step,
                    None,
                    PreviewAccounting {
                        branch_work,
                        execution_ceiling: Some(ceiling.saturating_sub(POLICY_TICKS)),
                    },
                    facts,
                )?)),
                work_used: branch_work,
            }),
            Ok(RejectionDelayRun::Terminal {
                stop,
                outcome,
                mission,
            }) => Ok(RejectionDelayPreview {
                outcome: RejectionDelayOutcome::Terminal {
                    stop,
                    outcome,
                    mission,
                },
                work_used: branch_work,
            }),
            Err(err) if is_preview_budget_error(py, &err) => Ok(RejectionDelayPreview {
                outcome: RejectionDelayOutcome::BudgetInsufficient,
                work_used: branch_work,
            }),
            Err(err) => Err(err),
        }
    }

    fn prepare_rejection_guard(
        &mut self,
        py: Python<'_>,
        limit: u64,
        origin: &Observation,
    ) -> PyResult<RejectionGuard> {
        if self
            .seq()?
            .pending
            .as_ref()
            .is_some_and(|request| request.direct.is_none())
        {
            self.preview_request(py, None, limit)?;
        }
        let (direct_origin_tick, direct_handoff_matches, direct_landed, direct_ceiling) = {
            let direct = self
                .seq()?
                .pending
                .as_ref()
                .and_then(|request| request.direct.as_ref())
                .ok_or_else(|| error("rejection guard did not retain its direct preview"))?;
            (
                direct.origin_tick,
                direct.handoff == *origin,
                direct.is_verified_landing(),
                direct.execution_ceiling,
            )
        };
        if direct_origin_tick != origin.physics_step || !direct_handoff_matches {
            return Err(error(
                "rejection guard direct preview does not bind the current handoff",
            ));
        }

        let mut guard = RejectionGuard {
            decision: RejectionDecision::ContinueRetry,
            reason: RejectionReason::CurrentDirectNotLanded,
            origin_tick: origin.physics_step,
            direct_landed,
            direct_execution_ceiling: direct_ceiling.unwrap_or(0),
            delayed_direct: None,
            delayed_stop: None,
            delayed_outcome: None,
            delayed_mission: None,
            delayed_preview_work: 0,
        };

        if direct_landed {
            let direct_ceiling = direct_ceiling
                .ok_or_else(|| error("verified direct preview has no live execution ceiling"))?;
            let remaining = limit.saturating_sub(self.work_used());
            let delayed_ceiling = remaining.saturating_sub(direct_ceiling) / 2;
            if delayed_ceiling < POLICY_TICKS + COMMAND_TICKS {
                guard.decision = RejectionDecision::CommitCurrent;
                guard.reason = RejectionReason::InsufficientWorkForDelayedPreview;
            } else {
                let preview = self.preview_rejection_delay(py, origin, delayed_ceiling)?;
                guard.delayed_preview_work = preview.work_used;
                match preview.outcome {
                    RejectionDelayOutcome::Completed(delayed) => {
                        if delayed.is_verified_landing() {
                            guard.decision = RejectionDecision::ContinueRetry;
                            guard.reason = RejectionReason::OneIntervalDelayedDirectLanded;
                        } else {
                            guard.decision = RejectionDecision::CommitCurrent;
                            guard.reason = RejectionReason::OneIntervalDelayedDirectDidNotLand;
                        }
                        guard.delayed_direct = Some(*delayed);
                    }
                    RejectionDelayOutcome::Terminal {
                        stop,
                        outcome,
                        mission,
                    } => {
                        guard.decision = RejectionDecision::CommitCurrent;
                        guard.reason = RejectionReason::RejectionCoastTerminatesBeforeHandoff;
                        guard.delayed_stop = Some(stop);
                        guard.delayed_outcome = Some(outcome);
                        guard.delayed_mission = Some(mission);
                    }
                    RejectionDelayOutcome::BudgetInsufficient => {
                        guard.decision = RejectionDecision::CommitCurrent;
                        guard.reason = RejectionReason::DelayedPreviewWorkLimited;
                    }
                }
            }
        }

        Ok(guard)
    }

    pub(super) fn sequential_action(
        &mut self,
        py: Python<'_>,
        action: &str,
        id: Option<&str>,
        limit: u64,
    ) -> PyResult<String> {
        self.check_sequential(limit)?;
        let before = self
            .seq()?
            .pending
            .as_ref()
            .map_or_else(|| self.work_used(), |r| r.work_before);
        let origin = self.last_observation.clone();
        let single = self.seq()?.single_decision_baseline;
        let rejection_guard = if action == "reject" && !single {
            let pending = self
                .seq()?
                .pending
                .as_ref()
                .ok_or_else(|| error("rejection guard needs a bound correction request"))?;
            if pending.selected_endpoint_id.is_some() {
                return Err(error("cannot reject a request with an admitted endpoint"));
            }
            match self.prepare_rejection_guard(py, limit, &origin) {
                Ok(guard) => Some(guard),
                Err(err) => return self.fault(err),
            }
        } else {
            None
        };
        let review = self.seq()?.pending.as_ref();
        let result = match (action, review) {
            ("apply", Some(r)) if id.is_some() && r.selected_endpoint_id.as_deref() == id => {
                let prefix = self
                    .course_catalog
                    .as_ref()
                    .unwrap()
                    .prefix(id.unwrap(), true)?;
                let result = self.fly_prefix(py, prefix, limit);
                if result.is_ok() {
                    // The next coast transition must acquire the actual post-course attitude.
                    self.maneuver = ManeuverState::new(self.last_observation.attitude_rad);
                }
                result
            }
            ("decline_and_commit", Some(r)) if single && r.selected_endpoint_id.is_none() => {
                self.commit_and_run(py, limit, origin.clone())
            }
            ("reject", Some(r)) if !single && r.selected_endpoint_id.is_none() => {
                if rejection_guard
                    .as_ref()
                    .is_some_and(|guard| guard.decision == RejectionDecision::CommitCurrent)
                {
                    let direct_ceiling = rejection_guard
                        .as_ref()
                        .map_or(0, |guard| guard.direct_execution_ceiling);
                    let live_ceiling = self.work_used().saturating_add(direct_ceiling);
                    self.commit_and_run(py, live_ceiling, origin.clone())
                } else {
                    self.coast_one_policy_interval(py, limit, &origin)
                }
            }
            ("wait", None) if !single => self.coast_one_policy_interval(py, limit, &origin),
            ("commit", None) => self.commit_and_run(py, limit, origin.clone()),
            _ => {
                return Err(error(
                    "action inconsistent with bound request and admission",
                ));
            }
        };
        if let Err(err) = result {
            return self.fault(err);
        }
        self.course_catalog = None;
        let selection = self.sequential.as_mut().unwrap().pending.take();
        self.transition_receipt(action, origin, before, selection, rejection_guard)
    }
}

struct RejectionDelayPreview {
    outcome: RejectionDelayOutcome,
    work_used: u64,
}

enum RejectionDelayOutcome {
    Completed(Box<Trial>),
    Terminal {
        stop: BoundedRunStopCauseV1,
        outcome: PhysicalOutcome,
        mission: MissionOutcome,
    },
    BudgetInsufficient,
}

enum RejectionDelayRun {
    Completed(PreviewFacts),
    Terminal {
        stop: BoundedRunStopCauseV1,
        outcome: PhysicalOutcome,
        mission: MissionOutcome,
    },
}

fn is_preview_budget_error(py: Python<'_>, err: &PyErr) -> bool {
    err.is_instance_of::<PyValueError>(py)
        && err
            .value(py)
            .getattr("args")
            .and_then(|args| args.extract::<(String,)>())
            .is_ok_and(|(message,)| {
                matches!(
                    message.as_str(),
                    "cumulative approach work limit exhausted" | "landing forecast resource limit"
                )
            })
}
