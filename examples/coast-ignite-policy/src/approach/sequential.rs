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
    #[serde(flatten)]
    metrics: Metrics,
}

impl Trial {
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
    ) -> PyResult<String> {
        let work = self.work_used();
        let end = &self.last_observation;
        let record = value!({
            "action": action, "start_tick": observation.physics_step, "end_tick": end.physics_step,
            "observation": observation, "next_observation": end, "work_before": work_before,
            "work_after": work, "selection": selection, "stop": self.last_stop,
        });
        self.sequential.as_mut().unwrap().transitions.push(record);
        json(
            &value!({"observation":end, "stop":self.last_stop, "work_used":work,
            "applied":self.course.is_some(), "faulted":self.faulted}),
        )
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
        self.transition_receipt("start", initial, 0, None)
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
        let prefix = if let Some(id) = id {
            if r.direct.is_none()
                || r.selected_endpoint_id.is_some()
                || r.attempts.len() >= 6
                || r.attempts
                    .iter()
                    .any(|a| a.endpoint_id.as_deref() == Some(id))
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
        let mut branch = self.fork_for_preview()?;
        let available = limit.saturating_sub(self.work_used());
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
        self.sequential.as_mut().unwrap().preview_work += branch_work;
        let summary = match result {
            Ok(x) => x,
            Err(err) => return self.fault(err),
        };
        let trial = Trial {
            origin_tick: self.last_observation.physics_step,
            endpoint_id: id.map(str::to_owned),
            landed: branch.native_success,
            outcome: summary.final_state.physical_outcome,
            mission: summary.final_state.mission_outcome,
            stop: summary.stop,
            handoff: branch.handoff.clone().unwrap(),
            branch_work,
            work_used: self.work_used(),
            metrics: branch.seq()?.geometry.metrics(&branch.last_observation),
        };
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

    pub(super) fn sequential_action(
        &mut self,
        py: Python<'_>,
        action: &str,
        id: Option<&str>,
        limit: u64,
    ) -> PyResult<String> {
        self.check_sequential(limit)?;
        let review = self.seq()?.pending.as_ref();
        let before = review.map_or_else(|| self.work_used(), |r| r.work_before);
        let origin = self.last_observation.clone();
        let single = self.seq()?.single_decision_baseline;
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
                self.maneuver.transition(0, &origin);
                self.advance_policy_action(py, limit)
            }
            ("wait", None) if !single => {
                self.maneuver.transition(0, &origin);
                // Core integrates attitude continuously across the angle seam.
                // Only the hold command needs a bounded, equivalent target.
                if self.course.is_some()
                    && let Some(held) = &mut self.maneuver.held_attitude_rad
                    && held.abs() > std::f64::consts::PI
                {
                    *held = (*held + std::f64::consts::PI).rem_euclid(std::f64::consts::TAU)
                        - std::f64::consts::PI;
                }
                self.advance_policy_action(py, limit)
            }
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
        self.transition_receipt(action, origin, before, selection)
    }
}
