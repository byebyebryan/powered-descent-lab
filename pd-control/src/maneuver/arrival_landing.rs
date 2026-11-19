//! Experimental composition. Selection is a new, named finite search; the
//! accepted finite Poly Landing burn and original episode remain unchanged.
use super::*;
use crate::{
    AirborneArrivalController, ArrivalFeedback, ArrivalFrame, ArrivalRequest, ControllerFrame,
};
use pd_core::{
    Command, ContactClassification, Observation, RunContext, ScenarioSpec, SimulationState,
};
use serde::{Deserialize, Serialize};
use std::time::Instant;

mod no_plan_recovery;
use no_plan_recovery::{NoPlanRecoveryFeedback, RecoveryPhase};

const RESIDUAL_TICKS: u64 = 4;

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ArrivalLandingProgram {
    pub arrival: Option<ArrivalRequest>,
    pub land: bool,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LandingCandidateV3 {
    pub coast_ticks: u64,
    pub duration_ticks: u64,
    pub vertical_shape_mps2: Option<f64>,
    pub horizontal_braking_bias: f64,
}

impl LandingCandidateV3 {
    fn validate(&self, horizon: u64) -> Result<(), String> {
        if !self.coast_ticks.is_multiple_of(2)
            || self.duration_ticks == 0
            || !self.duration_ticks.is_multiple_of(2)
            || self
                .coast_ticks
                .checked_add(self.duration_ticks)
                .and_then(|ticks| ticks.checked_add(RESIDUAL_TICKS))
                .is_none_or(|ticks| ticks > horizon)
        {
            return Err(
                "candidate clocks must be complete even ticks within the original horizon".into(),
            );
        }
        if self
            .vertical_shape_mps2
            .is_some_and(|shape| !shape.is_finite() || shape <= 0.0 || shape > 4.0)
        {
            return Err("candidate vertical shape must be finite and in (0, 4]".into());
        }
        if !self.horizontal_braking_bias.is_finite()
            || !(0.0..=2.0).contains(&self.horizontal_braking_bias)
        {
            return Err("candidate horizontal braking bias must be finite and in [0, 2]".into());
        }
        if self.vertical_shape_mps2.is_some() && self.duration_ticks < 4 {
            return Err("shaped candidate duration must contain at least four ticks".into());
        }
        if self.horizontal_braking_bias > 0.0 && self.duration_ticks < 4 {
            return Err("biased candidate duration must contain at least four ticks".into());
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn shallow_entry(direction: f64) -> ScenarioSpec {
        let mut s: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        s.initial_state.position_m = pd_core::Vec2::new(-800.0 * direction, 450.0);
        s.initial_state.velocity_mps = pd_core::Vec2::new(180.0 * direction, -20.0);
        s.initial_state.attitude_rad = 0.0;
        s.initial_state.angular_rate_radps = 0.0;
        s.sim.max_time_s = 90.0;
        s
    }

    #[test]
    fn recovery_executes_the_native_forecast_for_both_shallow_entry_directions() {
        for direction in [-1.0, 1.0] {
            let s = shallow_entry(direction);
            let ctx = RunContext::from_scenario(&s).unwrap();
            let mut live = SimulationState::new(&ctx).unwrap();
            let original = live.build_observation(&ctx);
            let program = ArrivalLandingProgram {
                arrival: None,
                land: true,
            };
            let mut old = ArrivalLandingController::new(&s, program.clone()).unwrap();
            old.use_extended_minimum_fuel_timing().unwrap();
            old.frame(&original, 2_000_000).unwrap();
            assert!(old.landing_search().no_plan);
            let mut c = ArrivalLandingController::new(&s, program).unwrap();
            c.use_recovery_timing().unwrap();
            let mut frame = c.frame(&original, 2_000_000).unwrap();
            assert_eq!(live.build_observation(&ctx), original);
            assert!(!c.landing_search().no_plan);
            assert_eq!(c.landing_search().chosen_vertical_shape_mps2, Some(0.5));
            let expected = c.landing_search().candidates.last().unwrap().clone();
            loop {
                live.set_command(frame.command);
                for _ in 0..2 {
                    let contact = live.step_physics_and_classify_contact(&ctx);
                    if contact != ContactClassification::None {
                        assert_eq!(
                            contact,
                            ContactClassification::StableTouchdown { on_target: true }
                        );
                        assert_eq!(
                            live.physics_step,
                            expected["contact_tick"].as_u64().unwrap()
                        );
                        assert_eq!(
                            live.fuel_kg,
                            expected["remaining_fuel_kg"].as_f64().unwrap()
                        );
                        assert!(live.physics_step < c.deadline);
                        break;
                    }
                }
                if live.contact_diagnostics(&ctx).classification != ContactClassification::None {
                    break;
                }
                frame = c.frame(&live.build_observation(&ctx), 2_000_000).unwrap();
            }
        }
    }

    #[test]
    fn recovery_resource_exhaustion_closes_without_issuing_a_partial_plan() {
        let s = shallow_entry(1.0);
        let ctx = RunContext::from_scenario(&s).unwrap();
        let o = SimulationState::new(&ctx).unwrap().build_observation(&ctx);
        let p = ArrivalLandingProgram {
            arrival: None,
            land: true,
        };
        let mut old = ArrivalLandingController::new(&s, p.clone()).unwrap();
        old.use_extended_minimum_fuel_timing().unwrap();
        old.frame(&o, 2_000_000).unwrap();
        let mut c = ArrivalLandingController::new(&s, p).unwrap();
        c.use_recovery_timing().unwrap();
        assert!(
            c.frame(&o, old.landing_search().forecast_steps)
                .unwrap_err()
                .contains("resource limit")
        );
        assert!(c.landing_search().activation.is_none());
        assert!(c.frame(&o, 2_000_000).unwrap_err().contains("closed"));
    }

    #[test]
    fn extended_bank_contains_the_original_and_timing_measurements_do_not_change_decisions() {
        let mut s: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        s.initial_state.position_m = pd_core::Vec2::new(0.0, 800.0);
        s.initial_state.velocity_mps = pd_core::Vec2::new(0.0, -30.0);
        s.sim.max_time_s = 90.0;
        let ctx = RunContext::from_scenario(&s).unwrap();
        let o = SimulationState::new(&ctx).unwrap().build_observation(&ctx);
        let program = ArrivalLandingProgram {
            arrival: None,
            land: true,
        };
        let mut original = ArrivalLandingController::new(&s, program.clone()).unwrap();
        original.use_minimum_fuel_timing().unwrap();
        original.frame(&o, 2_000_000).unwrap();
        let mut extended = ArrivalLandingController::new(&s, program.clone()).unwrap();
        extended.use_extended_minimum_fuel_timing().unwrap();
        let plain = extended.frame(&o, 2_000_000).unwrap();
        let mut measured = ArrivalLandingController::new(&s, program).unwrap();
        measured.use_extended_minimum_fuel_timing().unwrap();
        measured.enable_timing_measurement().unwrap();
        assert_eq!(measured.frame(&o, 2_000_000).unwrap(), plain);
        assert!(extended.selection_wall_ns().is_none());
        assert!(measured.selection_wall_ns().unwrap() > 0);
        assert_eq!(
            serde_json::to_value(measured.landing_search()).unwrap(),
            serde_json::to_value(extended.landing_search()).unwrap()
        );
        let original_pairs: std::collections::BTreeSet<_> = original
            .selection
            .candidates
            .iter()
            .map(|c| {
                (
                    c["coast_ticks"].as_u64().unwrap(),
                    c["duration_ticks"].as_u64().unwrap(),
                )
            })
            .collect();
        let extended_pairs: std::collections::BTreeSet<_> = extended
            .selection
            .candidates
            .iter()
            .map(|c| {
                (
                    c["coast_ticks"].as_u64().unwrap(),
                    c["duration_ticks"].as_u64().unwrap(),
                )
            })
            .collect();
        assert_eq!(original_pairs.len(), 63);
        assert_eq!(extended_pairs.len(), 132);
        assert!(original_pairs.is_subset(&extended_pairs));
        let best = |c: &ArrivalLandingController| {
            c.selection
                .candidates
                .iter()
                .filter(|p| p["result"] == "predicted_target_landing")
                .map(|p| p["remaining_fuel_kg"].as_f64().unwrap())
                .max_by(f64::total_cmp)
                .unwrap()
        };
        assert!(best(&extended) >= best(&original));
        let mut recovery = ArrivalLandingController::new(
            &s,
            ArrivalLandingProgram {
                arrival: None,
                land: true,
            },
        )
        .unwrap();
        recovery.use_recovery_timing().unwrap();
        assert_eq!(recovery.frame(&o, 2_000_000).unwrap(), plain);
        assert!(recovery.landing_search().recovery_attempted.is_none());
        let mut a = serde_json::to_value(extended.landing_search()).unwrap();
        let mut b = serde_json::to_value(recovery.landing_search()).unwrap();
        a.as_object_mut().unwrap().remove("selector");
        b.as_object_mut().unwrap().remove("selector");
        assert_eq!(a, b);
    }

    #[test]
    fn complete_timing_bank_ranks_native_fuel_and_executes_its_selected_forecast() {
        let mut s: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        s.initial_state.position_m = pd_core::Vec2::new(0.0, 800.0);
        s.initial_state.velocity_mps = pd_core::Vec2::new(0.0, -30.0);
        s.sim.max_time_s = 90.0;
        let ctx = RunContext::from_scenario(&s).unwrap();
        let mut live = SimulationState::new(&ctx).unwrap();
        let original = live.build_observation(&ctx);
        let mut c = ArrivalLandingController::new(
            &s,
            ArrivalLandingProgram {
                arrival: None,
                land: true,
            },
        )
        .unwrap();
        c.use_minimum_fuel_timing().unwrap();
        let mut frame = c.frame(&original, 2_000_000).unwrap();
        assert_eq!(live.build_observation(&ctx), original);
        assert_eq!(c.landing_search().candidates.len(), 63);
        let passing: Vec<_> = c
            .landing_search()
            .candidates
            .iter()
            .filter(|p| p["result"] == "predicted_target_landing")
            .collect();
        assert!(passing.len() > 1);
        let expected = passing
            .iter()
            .copied()
            .min_by(|a, b| {
                b["remaining_fuel_kg"]
                    .as_f64()
                    .unwrap()
                    .total_cmp(&a["remaining_fuel_kg"].as_f64().unwrap())
            })
            .unwrap();
        let expected_fuel = expected["remaining_fuel_kg"].as_f64().unwrap();
        let expected_tick = expected["contact_tick"].as_u64().unwrap();
        assert_eq!(
            c.landing_search().chosen_coast_ticks,
            expected["coast_ticks"].as_u64()
        );
        assert_eq!(
            c.landing_search().chosen_duration_ticks,
            expected["duration_ticks"].as_u64()
        );
        assert!(c.use_minimum_fuel_timing().is_err());
        loop {
            live.set_command(frame.command);
            for _ in 0..2 {
                let contact = live.step_physics_and_classify_contact(&ctx);
                if contact != ContactClassification::None {
                    assert_eq!(
                        contact,
                        ContactClassification::StableTouchdown { on_target: true }
                    );
                    assert_eq!(live.physics_step, expected_tick);
                    assert_eq!(live.fuel_kg, expected_fuel);
                    return;
                }
            }
            frame = c.frame(&live.build_observation(&ctx), 2_000_000).unwrap();
        }
    }

    #[test]
    fn explicit_candidates_validate_bounds_and_budget_failure_has_no_partial_choice() {
        let s = shallow_entry(1.0);
        let ctx = RunContext::from_scenario(&s).unwrap();
        let o = SimulationState::new(&ctx).unwrap().build_observation(&ctx);
        let program = ArrivalLandingProgram {
            arrival: None,
            land: true,
        };
        let candidate = LandingCandidateV3 {
            coast_ticks: 90,
            duration_ticks: 5_760,
            vertical_shape_mps2: None,
            horizontal_braking_bias: 0.0,
        };
        assert!(
            serde_json::from_str::<LandingCandidateV3>(
                r#"{"coast_ticks":0,"duration_ticks":2,"vertical_shape_mps2":null,"horizontal_braking_bias":0,"extra":1}"#
            )
            .is_err()
        );
        let mut empty = ArrivalLandingController::new(&s, program.clone()).unwrap();
        assert!(empty.use_explicit_candidates(Vec::new()).is_err());
        for invalid in [
            LandingCandidateV3 {
                coast_ticks: 91,
                ..candidate.clone()
            },
            LandingCandidateV3 {
                duration_ticks: 5_759,
                ..candidate.clone()
            },
            LandingCandidateV3 {
                coast_ticks: 10_798,
                ..candidate.clone()
            },
            LandingCandidateV3 {
                horizontal_braking_bias: f64::NAN,
                ..candidate.clone()
            },
            LandingCandidateV3 {
                vertical_shape_mps2: Some(f64::INFINITY),
                ..candidate.clone()
            },
            LandingCandidateV3 {
                horizontal_braking_bias: 2.01,
                ..candidate.clone()
            },
        ] {
            let mut c = ArrivalLandingController::new(&s, program.clone()).unwrap();
            assert!(c.use_explicit_candidates(vec![invalid]).is_err());
        }
        let mut too_many = ArrivalLandingController::new(&s, program.clone()).unwrap();
        assert!(
            too_many
                .use_explicit_candidates(vec![candidate.clone(); 513])
                .is_err()
        );
        let mut legacy_first = ArrivalLandingController::new(&s, program.clone()).unwrap();
        legacy_first.use_minimum_fuel_timing().unwrap();
        assert!(
            legacy_first
                .use_explicit_candidates(vec![candidate.clone()])
                .is_err()
        );
        let mut c = ArrivalLandingController::new(&s, program).unwrap();
        c.use_explicit_candidates(vec![candidate]).unwrap();
        assert!(c.frame(&o, 0).unwrap_err().contains("resource limit"));
        assert_eq!(c.landing_search().explicit_selection_complete, Some(false));
        assert_eq!(
            c.landing_search().explicit_candidate_grid_enumerated,
            Some(false)
        );
        assert!(c.landing_search().chosen_candidate_index.is_none());
        assert!(c.landing_search().chosen_coast_ticks.is_none());
        assert!(c.frame(&o, 10_000_000).unwrap_err().contains("closed"));
    }

    #[test]
    fn explicit_recovery_keeps_a_successful_original_timing_flight_unchanged() {
        let mut s: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        s.initial_state.position_m = pd_core::Vec2::new(0.0, 800.0);
        s.initial_state.velocity_mps = pd_core::Vec2::new(0.0, -30.0);
        s.sim.max_time_s = 90.0;
        let ctx = RunContext::from_scenario(&s).unwrap();
        let mut original_live = SimulationState::new(&ctx).unwrap();
        let mut explicit_live = SimulationState::new(&ctx).unwrap();
        let original_o = original_live.build_observation(&ctx);
        let explicit_o = explicit_live.build_observation(&ctx);
        let program = ArrivalLandingProgram {
            arrival: None,
            land: true,
        };
        let mut original = ArrivalLandingController::new(&s, program.clone()).unwrap();
        original.use_recovery_timing().unwrap();
        let mut explicit = ArrivalLandingController::new(&s, program).unwrap();
        let supplied = LandingCandidateV3 {
            coast_ticks: 90,
            duration_ticks: 5_760,
            vertical_shape_mps2: None,
            horizontal_braking_bias: 0.0,
        };
        explicit
            .use_explicit_recovery_candidates(vec![supplied.clone()])
            .unwrap();
        let mut original_frame = original.frame(&original_o, 10_000_000).unwrap();
        let mut explicit_frame = explicit.frame(&explicit_o, 10_000_000).unwrap();
        assert_eq!(original_frame, explicit_frame);
        assert_eq!(
            original.landing_search().chosen_coast_ticks,
            explicit.landing_search().chosen_coast_ticks
        );
        assert_eq!(
            original.landing_search().chosen_duration_ticks,
            explicit.landing_search().chosen_duration_ticks
        );
        assert_eq!(
            explicit.landing_search().explicit_selection_complete,
            Some(true)
        );
        assert_eq!(
            explicit.landing_search().explicit_candidate_grid_enumerated,
            Some(false)
        );
        assert_eq!(
            explicit.landing_search().explicit_candidate_grid,
            Some(vec![supplied])
        );
        assert_eq!(
            original.landing_search().candidates,
            explicit.landing_search().candidates
        );
        assert_eq!(
            original.landing_search().forecast_steps,
            explicit.landing_search().forecast_steps
        );
        loop {
            assert_eq!(original_frame, explicit_frame);
            original_live.set_command(original_frame.command);
            explicit_live.set_command(explicit_frame.command);
            let mut landed = false;
            for _ in 0..2 {
                let original_contact = original_live.step_physics_and_classify_contact(&ctx);
                let explicit_contact = explicit_live.step_physics_and_classify_contact(&ctx);
                assert_eq!(original_contact, explicit_contact);
                assert_eq!(
                    original_live.build_observation(&ctx),
                    explicit_live.build_observation(&ctx)
                );
                if original_contact != ContactClassification::None {
                    assert_eq!(
                        original_contact,
                        ContactClassification::StableTouchdown { on_target: true }
                    );
                    landed = true;
                    break;
                }
            }
            if landed {
                break;
            }
            let original_o = original_live.build_observation(&ctx);
            let explicit_o = explicit_live.build_observation(&ctx);
            original_frame = original.frame(&original_o, 10_000_000).unwrap();
            explicit_frame = explicit.frame(&explicit_o, 10_000_000).unwrap();
        }
    }

    #[test]
    fn explicit_fuel_grid_enumerates_in_order_and_executes_the_selected_shaped_burn() {
        let s = shallow_entry(1.0);
        let ctx = RunContext::from_scenario(&s).unwrap();
        let mut legacy_recovery = ArrivalLandingController::new(
            &s,
            ArrivalLandingProgram {
                arrival: None,
                land: true,
            },
        )
        .unwrap();
        legacy_recovery.use_recovery_timing().unwrap();
        legacy_recovery
            .frame(
                &SimulationState::new(&ctx).unwrap().build_observation(&ctx),
                10_000_000,
            )
            .unwrap();
        assert_eq!(
            legacy_recovery.landing_search().chosen_vertical_shape_mps2,
            Some(0.5)
        );
        let coast = legacy_recovery.landing_search().chosen_coast_ticks.unwrap();
        let duration = legacy_recovery
            .landing_search()
            .chosen_duration_ticks
            .unwrap();
        let candidates = vec![
            LandingCandidateV3 {
                coast_ticks: coast,
                duration_ticks: duration,
                vertical_shape_mps2: Some(0.5),
                horizontal_braking_bias: 0.001,
            },
            LandingCandidateV3 {
                coast_ticks: coast,
                duration_ticks: duration,
                vertical_shape_mps2: Some(0.5),
                horizontal_braking_bias: 0.002,
            },
        ];
        let mut live = SimulationState::new(&ctx).unwrap();
        let original = live.build_observation(&ctx);
        let mut c = ArrivalLandingController::new(
            &s,
            ArrivalLandingProgram {
                arrival: None,
                land: true,
            },
        )
        .unwrap();
        c.use_explicit_candidates(candidates.clone()).unwrap();
        let mut frame = c.frame(&original, 10_000_000).unwrap();
        assert_eq!(live.build_observation(&ctx), original);
        let feedback = c.landing_search();
        assert_eq!(feedback.explicit_selection_complete, Some(true));
        assert_eq!(feedback.explicit_candidate_grid_enumerated, Some(true));
        assert_eq!(feedback.explicit_candidate_grid, Some(candidates.clone()));
        assert_eq!(feedback.candidates.len(), candidates.len());
        for (index, candidate) in feedback.candidates.iter().enumerate() {
            assert_eq!(candidate["candidate_index"].as_u64(), Some(index as u64));
            assert_eq!(
                candidate["horizontal_braking_bias"].as_f64(),
                Some(candidates[index].horizontal_braking_bias)
            );
            assert_eq!(candidate["vertical_shape_mps2"].as_f64(), Some(0.5));
        }
        let expected = feedback
            .candidates
            .iter()
            .enumerate()
            .filter(|(_, candidate)| candidate["result"] == "predicted_target_landing")
            .max_by(|(a_index, a), (b_index, b)| {
                a["remaining_fuel_kg"]
                    .as_f64()
                    .unwrap()
                    .total_cmp(&b["remaining_fuel_kg"].as_f64().unwrap())
                    .then_with(|| b_index.cmp(a_index))
            })
            .unwrap_or_else(|| {
                panic!(
                    "no explicit candidate landed: {}",
                    serde_json::to_string(&feedback.candidates).unwrap()
                )
            });
        let chosen_index = expected.0;
        assert_eq!(feedback.chosen_candidate_index, Some(chosen_index));
        assert_eq!(
            feedback.chosen_horizontal_braking_bias,
            Some(candidates[chosen_index].horizontal_braking_bias)
        );
        assert_eq!(feedback.chosen_vertical_shape_mps2, Some(0.5));
        let expected_tick = expected.1["contact_tick"].as_u64().unwrap();
        let expected_fuel = expected.1["remaining_fuel_kg"].as_f64().unwrap();
        let expected_bias = candidates[chosen_index].horizontal_braking_bias;
        loop {
            live.set_command(frame.command);
            let mut contact = ContactClassification::None;
            for _ in 0..2 {
                contact = live.step_physics_and_classify_contact(&ctx);
                if contact != ContactClassification::None {
                    break;
                }
            }
            if contact != ContactClassification::None {
                assert_eq!(
                    contact,
                    ContactClassification::StableTouchdown { on_target: true }
                );
                assert_eq!(live.physics_step, expected_tick);
                assert_eq!(live.fuel_kg, expected_fuel);
                assert!(expected_bias > 0.0);
                assert_eq!(
                    c.feedback()
                        .unwrap()
                        .accepted
                        .unwrap()
                        .reference
                        .horizontal_braking_bias_beta,
                    Some(expected_bias)
                );
                break;
            }
            frame = c.frame(&live.build_observation(&ctx), 10_000_000).unwrap();
        }
    }

    #[test]
    fn incomplete_timing_enumeration_fails_instead_of_returning_a_partial_optimum() {
        let s: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        let ctx = RunContext::from_scenario(&s).unwrap();
        let live = SimulationState::new(&ctx).unwrap();
        let mut c = ArrivalLandingController::new(
            &s,
            ArrivalLandingProgram {
                arrival: None,
                land: true,
            },
        )
        .unwrap();
        c.use_minimum_fuel_timing().unwrap();
        assert!(
            c.frame(&live.build_observation(&ctx), 1)
                .unwrap_err()
                .contains("resource limit")
        );
        assert!(
            c.frame(&live.build_observation(&ctx), 2_000_000)
                .unwrap_err()
                .contains("closed")
        );
    }

    #[test]
    fn native_forecast_selection_preserves_live_state_and_matches_actual_touchdown() {
        let mut s: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        s.initial_state.position_m = pd_core::Vec2::new(0.0, 600.0);
        s.initial_state.velocity_mps = pd_core::Vec2::new(0.0, -10.0);
        let ctx = RunContext::from_scenario(&s).unwrap();
        let mut live = SimulationState::new(&ctx).unwrap();
        let original = live.build_observation(&ctx);
        let mut c = ArrivalLandingController::new(
            &s,
            ArrivalLandingProgram {
                arrival: None,
                land: true,
            },
        )
        .unwrap();
        let first = c.frame(&original, 2_000_000).unwrap();
        assert_eq!(live.build_observation(&ctx), original);
        assert!(!c.landing_search().no_plan);
        assert!(c.landing_search().forecast_steps > 0);
        let expected = c.landing_search().candidates.last().unwrap()["contact_tick"]
            .as_u64()
            .unwrap();
        assert!(c.frame(&original, 2_000_000).is_err());
        let mut frame = first;
        loop {
            live.set_command(frame.command);
            for _ in 0..2 {
                let contact = live.step_physics_and_classify_contact(&ctx);
                if contact != ContactClassification::None {
                    assert_eq!(
                        contact,
                        ContactClassification::StableTouchdown { on_target: true }
                    );
                    assert_eq!(live.physics_step, expected);
                    return;
                }
            }
            frame = c.frame(&live.build_observation(&ctx), 2_000_000).unwrap();
            assert!(live.physics_step < 7200);
        }
    }

    #[test]
    fn retained_tick_continuation_keeps_native_prefix_and_original_deadline() {
        let mut s: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        s.initial_state.position_m = pd_core::Vec2::new(0.0, 800.0);
        s.initial_state.velocity_mps = pd_core::Vec2::new(0.0, -30.0);
        s.sim.max_time_s = 90.0;
        let ctx = RunContext::from_scenario(&s).unwrap();
        let mut live = SimulationState::new(&ctx).unwrap();
        live.set_command(Command {
            throttle_frac: 0.4,
            target_attitude_rad: 0.15,
        });
        for _ in 0..120 {
            assert_eq!(
                live.step_physics_and_classify_contact(&ctx),
                ContactClassification::None
            );
        }
        let handoff = live.build_observation(&ctx);
        assert!(handoff.fuel_kg < s.vehicle.initial_fuel_kg);
        let mut c = ArrivalLandingController::landing_from_tick(&s, handoff.physics_step).unwrap();
        assert!(ArrivalLandingController::landing_from_tick(&s, 119).is_err());
        assert_eq!(c.deadline, 10800);
        let mut frame = c.frame(&handoff, 2_000_000).unwrap();
        assert_eq!(live.build_observation(&ctx), handoff);
        assert_eq!(
            c.landing_search().selection_observation.as_ref(),
            Some(&handoff)
        );
        assert!(!c.landing_search().no_plan);
        let expected = c.landing_search().candidates.last().unwrap()["contact_tick"]
            .as_u64()
            .unwrap();
        loop {
            live.set_command(frame.command);
            for _ in 0..2 {
                let contact = live.step_physics_and_classify_contact(&ctx);
                if contact != ContactClassification::None {
                    assert_eq!(
                        contact,
                        ContactClassification::StableTouchdown { on_target: true }
                    );
                    assert_eq!(live.physics_step, expected);
                    assert!(live.physics_step < c.deadline);
                    return;
                }
            }
            frame = c.frame(&live.build_observation(&ctx), 2_000_000).unwrap();
        }
    }

    #[test]
    fn explicit_grid_can_be_configured_before_a_retained_tick_clock() {
        let mut s: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        s.initial_state.position_m = pd_core::Vec2::new(0.0, 800.0);
        s.initial_state.velocity_mps = pd_core::Vec2::new(0.0, -30.0);
        s.sim.max_time_s = 90.0;
        let ctx = RunContext::from_scenario(&s).unwrap();
        let mut live = SimulationState::new(&ctx).unwrap();
        for _ in 0..120 {
            live.set_command(Command::idle());
            assert_eq!(
                live.step_physics_and_classify_contact(&ctx),
                ContactClassification::None
            );
        }
        let handoff = live.build_observation(&ctx);
        let candidate = LandingCandidateV3 {
            coast_ticks: 90,
            duration_ticks: 5_760,
            vertical_shape_mps2: None,
            horizontal_braking_bias: 0.0,
        };
        let mut c = ArrivalLandingController::with_explicit_candidates_from_tick(
            &s,
            ArrivalLandingProgram {
                arrival: None,
                land: true,
            },
            vec![candidate.clone()],
            handoff.physics_step,
            true,
        )
        .unwrap();
        assert_eq!(c.deadline, 10_800);
        let _ = c.frame(&handoff, 2_000_000).unwrap();
        assert_eq!(
            c.landing_search().selection_observation.as_ref(),
            Some(&handoff)
        );
        assert_eq!(
            c.landing_search().selector,
            "poly_native_explicit_candidate_grid_v3"
        );
        assert_eq!(
            c.landing_search().explicit_candidate_grid,
            Some(vec![candidate])
        );
        assert!(c.selection_wall_ns().is_some_and(|elapsed| elapsed > 0));
        assert!(
            ArrivalLandingController::with_explicit_candidates_from_tick(
                &s,
                ArrivalLandingProgram {
                    arrival: None,
                    land: true,
                },
                vec![LandingCandidateV3 {
                    coast_ticks: 90,
                    duration_ticks: 5_760,
                    vertical_shape_mps2: None,
                    horizontal_braking_bias: 0.0,
                }],
                121,
                false,
            )
            .is_err()
        );
        assert!(
            ArrivalLandingController::with_explicit_candidates_from_tick(
                &s,
                ArrivalLandingProgram {
                    arrival: Some(ArrivalRequest {
                        waypoint: pd_core::TransferWaypointSpec {
                            id: "invalid-continuation".into(),
                            position_m: pd_core::Vec2::new(0.0, 1.0),
                            handoff_tangent_unit: Some(pd_core::Vec2::new(1.0, 0.0)),
                            capture_radius_m: 1.0,
                            max_cross_track_m: 1.0,
                            max_outbound_heading_error_rad: 0.1,
                            min_outbound_progress_mps: 0.0,
                            max_outbound_cross_speed_mps: None,
                            min_speed_mps: 0.0,
                            max_speed_mps: 1.0,
                            min_vertical_speed_mps: None,
                            max_vertical_speed_mps: None,
                        },
                        deadline_physics_step: 10_000,
                    }),
                    land: true,
                },
                vec![LandingCandidateV3 {
                    coast_ticks: 90,
                    duration_ticks: 5_760,
                    vertical_shape_mps2: None,
                    horizontal_braking_bias: 0.0,
                }],
                handoff.physics_step,
                false,
            )
            .is_err()
        );
    }

    #[test]
    fn explicit_grid_budget_failure_discards_a_partially_ranked_bank() {
        let mut s: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        s.initial_state.position_m = pd_core::Vec2::new(0.0, 800.0);
        s.initial_state.velocity_mps = pd_core::Vec2::new(0.0, -30.0);
        s.sim.max_time_s = 90.0;
        let ctx = RunContext::from_scenario(&s).unwrap();
        let o = SimulationState::new(&ctx).unwrap().build_observation(&ctx);
        let candidate = LandingCandidateV3 {
            coast_ticks: 90,
            duration_ticks: 5_760,
            vertical_shape_mps2: None,
            horizontal_braking_bias: 0.0,
        };
        let mut c = ArrivalLandingController::new(
            &s,
            ArrivalLandingProgram {
                arrival: None,
                land: true,
            },
        )
        .unwrap();
        c.use_explicit_candidates(vec![candidate.clone(), candidate])
            .unwrap();

        assert!(c.frame(&o, 6_500).unwrap_err().contains("resource limit"));
        assert_eq!(c.landing_search().candidates.len(), 1);
        assert_eq!(
            c.landing_search().candidates[0]["result"],
            "predicted_target_landing"
        );
        assert_eq!(c.landing_search().explicit_selection_complete, Some(false));
        assert_eq!(
            c.landing_search().explicit_candidate_grid_enumerated,
            Some(false)
        );
        assert!(c.landing_search().chosen_candidate_index.is_none());
        assert!(c.landing_search().chosen_coast_ticks.is_none());
        assert!(c.burn_start.is_none());
        assert!(c.frame(&o, 10_000_000).unwrap_err().contains("closed"));
    }
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct LandingSearchFeedback {
    pub selector: String,
    pub selection_observation: Option<Observation>,
    pub candidates: Vec<serde_json::Value>,
    pub forecast_steps: u64,
    pub actuation_checks: u64,
    pub chosen_coast_ticks: Option<u64>,
    pub chosen_duration_ticks: Option<u64>,
    pub chosen_first_attitude_rad: Option<f64>,
    pub activation: Option<Observation>,
    pub no_plan: bool,
    pub reference_exhausted: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub recovery_attempted: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub chosen_vertical_shape_mps2: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub explicit_candidate_grid: Option<Vec<LandingCandidateV3>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub explicit_selection_complete: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub explicit_candidate_grid_enumerated: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub chosen_horizontal_braking_bias: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub chosen_candidate_index: Option<usize>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub no_plan_recovery: Option<Box<NoPlanRecoveryFeedback>>,
}

pub struct ArrivalLandingController {
    scenario: ScenarioSpec,
    ctx: RunContext,
    program: ArrivalLandingProgram,
    arrival: Option<AirborneArrivalController>,
    arrival_active: bool,
    landing: Option<PolynomialLandingController>,
    selection: LandingSearchFeedback,
    next_tick: u64,
    deadline: u64,
    burn_start: Option<u64>,
    reference_end: Option<u64>,
    hold_attitude: f64,
    closed: bool,
    minimum_fuel_timing: bool,
    extended_timing_bank: bool,
    recovery_timing: bool,
    explicit_candidates: Option<Vec<LandingCandidateV3>>,
    explicit_recovery: bool,
    measure_timing: bool,
    selection_wall_ns: Option<u64>,
    no_plan_recovery: RecoveryPhase,
}

impl ArrivalLandingController {
    pub fn new(scenario: &ScenarioSpec, program: ArrivalLandingProgram) -> Result<Self, String> {
        let ctx = RunContext::from_scenario(scenario)?;
        let deadline = (ctx.sim.max_time_s * 120.0).floor() as u64;
        PolynomialLandingController::new_checked(scenario, 0, deadline)
            .map_err(|e| format!("{e:?}"))?;
        let arrival = program
            .arrival
            .as_ref()
            .map(|_| AirborneArrivalController::new(scenario, 0))
            .transpose()?;
        Ok(Self {
            scenario: scenario.clone(),
            ctx,
            program,
            arrival,
            arrival_active: false,
            landing: None,
            selection: LandingSearchFeedback::default(),
            next_tick: 0,
            deadline,
            burn_start: None,
            reference_end: None,
            hold_attitude: scenario.initial_state.attitude_rad,
            closed: false,
            minimum_fuel_timing: false,
            extended_timing_bank: false,
            recovery_timing: false,
            explicit_candidates: None,
            explicit_recovery: false,
            measure_timing: false,
            selection_wall_ns: None,
            no_plan_recovery: RecoveryPhase::Disabled,
        })
    }

    pub fn with_actuation_profile(
        scenario: &ScenarioSpec,
        program: ArrivalLandingProgram,
        profile: crate::arrival_actuation::ArrivalActuationProfile,
    ) -> Result<Self, String> {
        let mut c = Self::new(scenario, program)?;
        if c.arrival.is_some() {
            c.arrival = Some(AirborneArrivalController::with_actuation_profile(
                scenario, 0, profile,
            )?);
        }
        Ok(c)
    }

    /// Opt into complete enumeration of the existing timing bank. This changes
    /// only selection; the arrival kernel, preparation and Poly burn are shared.
    /// A resource limit is an error, never a partially searched fuel optimum.
    pub fn use_minimum_fuel_timing(&mut self) -> Result<(), String> {
        if self.next_tick != 0
            || self.selection.selection_observation.is_some()
            || self.closed
            || self.explicit_candidates.is_some()
        {
            return Err("timing selection must be configured before execution".into());
        }
        self.minimum_fuel_timing = true;
        Ok(())
    }

    /// One explicitly declared superset of the original timing bank.
    pub fn use_extended_minimum_fuel_timing(&mut self) -> Result<(), String> {
        self.use_minimum_fuel_timing()?;
        self.extended_timing_bank = true;
        Ok(())
    }

    /// Preserve the full extended-bank selection when it succeeds. Only on
    /// no-plan, try prepared coasts and longer/vertically shaped references.
    /// Recovery stops at its first native-verified landing, not a fuel optimum.
    pub fn use_recovery_timing(&mut self) -> Result<(), String> {
        self.use_extended_minimum_fuel_timing()?;
        self.recovery_timing = true;
        Ok(())
    }

    fn configure_explicit_candidates(
        &mut self,
        candidates: Vec<LandingCandidateV3>,
        recovery: bool,
    ) -> Result<(), String> {
        if self.next_tick != 0
            || self.selection.selection_observation.is_some()
            || self.closed
            || self.minimum_fuel_timing
            || self.extended_timing_bank
            || self.recovery_timing
            || self.explicit_candidates.is_some()
        {
            return Err("explicit candidate selection must be the only timing selector and configured before execution".into());
        }
        if !self.program.land {
            return Err("explicit landing candidates require a landing program".into());
        }
        if candidates.is_empty() || candidates.len() > 512 {
            return Err("explicit candidate grid must contain 1 to 512 candidates".into());
        }
        for candidate in &candidates {
            candidate.validate(self.deadline)?;
        }
        self.explicit_candidates = Some(candidates);
        self.explicit_recovery = recovery;
        if recovery {
            self.minimum_fuel_timing = true;
            self.extended_timing_bank = true;
        }
        Ok(())
    }

    /// Enumerate only the exact caller-supplied finite bank and choose the
    /// verified native forecast with greatest remaining fuel.
    pub fn use_explicit_candidates(
        &mut self,
        candidates: Vec<LandingCandidateV3>,
    ) -> Result<(), String> {
        self.configure_explicit_candidates(candidates, false)
    }

    /// Preserve the unchanged complete 132-candidate timing selector when it
    /// succeeds, then fuel-rank the supplied explicit bank only on no-plan.
    pub fn use_explicit_recovery_candidates(
        &mut self,
        candidates: Vec<LandingCandidateV3>,
    ) -> Result<(), String> {
        self.configure_explicit_candidates(candidates, true)
    }

    /// Measurements are a side channel, never serialized decision feedback.
    pub fn enable_timing_measurement(&mut self) -> Result<(), String> {
        if self.next_tick != 0 || self.selection.selection_observation.is_some() || self.closed {
            return Err("timing measurement must be configured before execution".into());
        }
        self.measure_timing = true;
        Ok(())
    }

    pub fn selection_wall_ns(&self) -> Option<u64> {
        self.selection_wall_ns
    }

    /// Begin the existing landing selector at a retained airborne tick. The
    /// caller keeps the original live plant; this constructor resets no state,
    /// fuel or clocks and introduces no new coast/duration selection policy.
    pub fn landing_from_tick(scenario: &ScenarioSpec, first_tick: u64) -> Result<Self, String> {
        let mut c = Self::new(
            scenario,
            ArrivalLandingProgram {
                arrival: None,
                land: true,
            },
        )?;
        if !first_tick.is_multiple_of(2) || first_tick >= c.deadline {
            return Err("invalid retained landing continuation tick".into());
        }
        c.next_tick = first_tick;
        Ok(c)
    }

    /// Start the exact caller-supplied landing search at a retained airborne
    /// tick. Configure the selector and optional timing side channel before
    /// advancing its clock, while preserving the original plant and deadline.
    pub fn with_explicit_candidates_from_tick(
        scenario: &ScenarioSpec,
        program: ArrivalLandingProgram,
        candidates: Vec<LandingCandidateV3>,
        first_tick: u64,
        measure_timing: bool,
    ) -> Result<Self, String> {
        if program.arrival.is_some() || !program.land {
            return Err(
                "explicit continuation requires landing-only guidance without an arrival goal"
                    .into(),
            );
        }
        let mut c = Self::new(scenario, program)?;
        if !first_tick.is_multiple_of(2) || first_tick >= c.deadline {
            return Err("invalid retained landing continuation tick".into());
        }
        c.use_explicit_candidates(candidates)?;
        if measure_timing {
            c.enable_timing_measurement()?;
        }
        c.next_tick = first_tick;
        Ok(c)
    }

    fn state_at(&self, o: &Observation) -> Result<SimulationState, String> {
        let mut s = SimulationState::new(&self.ctx).map_err(|e| e.to_string())?;
        s.physics_step = o.physics_step;
        s.sim_time_s = o.sim_time_s;
        s.position_m = o.position_m;
        s.velocity_mps = o.velocity_mps;
        s.attitude_rad = o.attitude_rad;
        s.angular_rate_radps = o.angular_rate_radps;
        s.fuel_kg = o.fuel_kg;
        Ok(s)
    }

    fn select(&mut self, o: &Observation, remaining_work: u64) -> Result<(), String> {
        if let Some(candidates) = self.explicit_candidates.clone() {
            self.selection.selector = if self.explicit_recovery {
                "poly_native_explicit_recovery_grid_v3"
            } else {
                "poly_native_explicit_candidate_grid_v3"
            }
            .into();
            self.selection.selection_observation = Some(o.clone());
            self.selection.explicit_candidate_grid = Some(candidates.clone());
            self.selection.explicit_selection_complete = Some(false);
            self.selection.explicit_candidate_grid_enumerated = Some(false);

            if self.explicit_recovery {
                self.select_unchanged_extended_bank(o, remaining_work)?;
                if self.burn_start.is_some() {
                    self.selection.explicit_selection_complete = Some(true);
                    self.selection.no_plan = false;
                    self.selection.chosen_horizontal_braking_bias = Some(0.0);
                    return Ok(());
                }
                self.selection.recovery_attempted = Some(true);
            }

            self.select_explicit_grid(o, remaining_work, &candidates)?;
            self.selection.explicit_candidate_grid_enumerated = Some(true);
            self.selection.explicit_selection_complete = Some(true);
            self.selection.no_plan = self.burn_start.is_none();
            return Ok(());
        }
        self.selection.selector = if self.recovery_timing {
            "poly_native_extended_grid_with_recovery_v2"
        } else if self.extended_timing_bank {
            "poly_native_minimum_fuel_extended_coast_duration_grid_v1"
        } else if self.minimum_fuel_timing {
            "poly_native_minimum_fuel_coast_duration_grid_v1"
        } else {
            "poly_native_first_feasible_coast_duration_grid_v1"
        }
        .into();
        self.selection.selection_observation = Some(o.clone());
        let mut best_remaining_fuel = f64::NEG_INFINITY;
        // Frozen order also breaks exact fuel ties in the opt-in complete bank.
        let coast_times: &[f64] = if self.extended_timing_bank {
            &[0.0, 0.5, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
        } else {
            &[0.0, 0.5, 1.0, 2.0, 3.0, 4.0, 6.0]
        };
        let burn_times: &[u64] = if self.extended_timing_bank {
            &[6, 8, 10, 12, 14, 16, 18, 20, 24, 30, 36]
        } else {
            &[6, 8, 10, 12, 16, 20, 24, 30, 36]
        };
        for &coast_s in coast_times {
            let coast = (coast_s * 120.0) as u64;
            for &duration_s in burn_times {
                let start = o.physics_step + coast;
                let end = start + duration_s * 120;
                if end + 4 > self.deadline {
                    continue;
                }
                if let Some((fuel, attitude)) =
                    self.try_candidate(o, remaining_work, coast, duration_s * 120, None)?
                    && fuel > best_remaining_fuel
                {
                    best_remaining_fuel = fuel;
                    self.selection.chosen_coast_ticks = Some(coast);
                    self.selection.chosen_duration_ticks = Some(duration_s * 120);
                    self.selection.chosen_first_attitude_rad = Some(attitude);
                    self.burn_start = Some(start);
                    self.reference_end = Some(end);
                    self.hold_attitude = attitude;
                    if !self.minimum_fuel_timing {
                        return Ok(());
                    }
                }
            }
        }
        if self.recovery_timing && self.burn_start.is_none() {
            self.selection.recovery_attempted = Some(true);
            // Explicit finite fallback, bounded by the original clock and work
            // allowance. Zero curvature is tried before changing reference shape.
            for shape in [None, Some(0.5), Some(1.0), Some(2.0), Some(4.0)] {
                for coast in [60, 90, 120, 150, 180, 240, 360] {
                    for duration_s in 6..90 {
                        let duration = duration_s * 120;
                        if o.physics_step + coast + duration + 4 > self.deadline {
                            continue;
                        }
                        if let Some((_, attitude)) =
                            self.try_candidate(o, remaining_work, coast, duration, shape)?
                        {
                            self.selection.chosen_coast_ticks = Some(coast);
                            self.selection.chosen_duration_ticks = Some(duration);
                            self.selection.chosen_first_attitude_rad = Some(attitude);
                            self.selection.chosen_vertical_shape_mps2 = shape;
                            self.burn_start = Some(o.physics_step + coast);
                            self.reference_end = Some(o.physics_step + coast + duration);
                            self.hold_attitude = attitude;
                            return Ok(());
                        }
                    }
                }
            }
        }
        self.selection.no_plan = self.burn_start.is_none();
        Ok(())
    }

    fn select_unchanged_extended_bank(
        &mut self,
        o: &Observation,
        remaining_work: u64,
    ) -> Result<(), String> {
        let coast_times: &[f64] = &[0.0, 0.5, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0];
        let burn_times: &[u64] = &[6, 8, 10, 12, 14, 16, 18, 20, 24, 30, 36];
        let mut best: Option<(f64, u64, u64, f64)> = None;
        for &coast_s in coast_times {
            let coast = (coast_s * 120.0) as u64;
            for &duration_s in burn_times {
                let start = o.physics_step + coast;
                let duration = duration_s * 120;
                let end = start + duration;
                if end + RESIDUAL_TICKS > self.deadline {
                    continue;
                }
                if let Some((fuel, attitude)) =
                    self.try_candidate(o, remaining_work, coast, duration, None)?
                    && best
                        .as_ref()
                        .is_none_or(|(best_fuel, ..)| fuel > *best_fuel)
                {
                    best = Some((fuel, coast, duration, attitude));
                }
            }
        }
        if let Some((_, coast, duration, attitude)) = best {
            let start = o.physics_step + coast;
            self.selection.chosen_coast_ticks = Some(coast);
            self.selection.chosen_duration_ticks = Some(duration);
            self.selection.chosen_first_attitude_rad = Some(attitude);
            self.burn_start = Some(start);
            self.reference_end = Some(start + duration);
            self.hold_attitude = attitude;
        }
        Ok(())
    }

    fn select_explicit_grid(
        &mut self,
        o: &Observation,
        remaining_work: u64,
        candidates: &[LandingCandidateV3],
    ) -> Result<(), String> {
        let mut best: Option<(f64, usize, f64)> = None;
        for (index, candidate) in candidates.iter().enumerate() {
            let Some(start) = o.physics_step.checked_add(candidate.coast_ticks) else {
                self.record_explicit_candidate(
                    index,
                    candidate,
                    serde_json::json!({"result":"outside_original_horizon"}),
                );
                continue;
            };
            let Some(end) = start.checked_add(candidate.duration_ticks) else {
                self.record_explicit_candidate(
                    index,
                    candidate,
                    serde_json::json!({"result":"outside_original_horizon"}),
                );
                continue;
            };
            if end
                .checked_add(RESIDUAL_TICKS)
                .is_none_or(|tick| tick > self.deadline)
            {
                self.record_explicit_candidate(
                    index,
                    candidate,
                    serde_json::json!({"result":"outside_original_horizon"}),
                );
                continue;
            }
            if let Some((fuel, attitude)) =
                self.try_candidate_with_bias(o, remaining_work, candidate, Some(index))?
                && best
                    .as_ref()
                    .is_none_or(|(best_fuel, ..)| fuel > *best_fuel)
            {
                best = Some((fuel, index, attitude));
            }
        }
        if let Some((_, index, attitude)) = best {
            let candidate = &candidates[index];
            let start = o.physics_step + candidate.coast_ticks;
            self.selection.chosen_coast_ticks = Some(candidate.coast_ticks);
            self.selection.chosen_duration_ticks = Some(candidate.duration_ticks);
            self.selection.chosen_first_attitude_rad = Some(attitude);
            self.selection.chosen_vertical_shape_mps2 = candidate.vertical_shape_mps2;
            self.selection.chosen_horizontal_braking_bias = Some(candidate.horizontal_braking_bias);
            self.selection.chosen_candidate_index = Some(index);
            self.burn_start = Some(start);
            self.reference_end = Some(start + candidate.duration_ticks);
            self.hold_attitude = attitude;
        }
        Ok(())
    }

    fn record_candidate(&mut self, mut candidate: serde_json::Value, shape: Option<f64>) {
        if self.selection.recovery_attempted.is_some() {
            candidate["search_stage"] = "recovery".into();
            candidate["vertical_shape_mps2"] = shape.into();
        }
        self.selection.candidates.push(candidate);
    }

    fn record_explicit_candidate(
        &mut self,
        index: usize,
        declared: &LandingCandidateV3,
        mut result: serde_json::Value,
    ) {
        result["candidate_index"] = index.into();
        result["vertical_shape_mps2"] = serde_json::json!(declared.vertical_shape_mps2);
        result["horizontal_braking_bias"] = declared.horizontal_braking_bias.into();
        result["search_stage"] = if self.explicit_recovery {
            "explicit_fallback"
        } else {
            "explicit_candidate_grid"
        }
        .into();
        result["coast_ticks"] = declared.coast_ticks.into();
        result["duration_ticks"] = declared.duration_ticks.into();
        self.selection.candidates.push(result);
    }

    fn record_candidate_result(
        &mut self,
        index: Option<usize>,
        shape: Option<f64>,
        candidate: serde_json::Value,
    ) {
        if let Some(index) = index {
            let declared = self
                .explicit_candidates
                .as_ref()
                .and_then(|candidates| candidates.get(index))
                .cloned()
                .expect("explicit result must refer to a declared candidate");
            self.record_explicit_candidate(index, &declared, candidate);
        } else {
            self.record_candidate(candidate, shape);
        }
    }

    fn make_burn(
        &self,
        start: u64,
        shape: Option<f64>,
        horizontal_braking_bias: f64,
    ) -> Result<PolynomialLandingController, String> {
        PolynomialLandingController::new_checked_horizontal_braking_bias(
            &self.scenario,
            start,
            self.deadline,
            shape,
            horizontal_braking_bias,
        )
        .map_err(|e| format!("{e:?}"))
    }

    fn try_candidate(
        &mut self,
        o: &Observation,
        remaining_work: u64,
        coast: u64,
        duration: u64,
        shape: Option<f64>,
    ) -> Result<Option<(f64, f64)>, String> {
        let candidate = LandingCandidateV3 {
            coast_ticks: coast,
            duration_ticks: duration,
            vertical_shape_mps2: shape,
            horizontal_braking_bias: 0.0,
        };
        self.try_candidate_with_bias(o, remaining_work, &candidate, None)
    }

    fn try_candidate_with_bias(
        &mut self,
        o: &Observation,
        remaining_work: u64,
        candidate: &LandingCandidateV3,
        candidate_index: Option<usize>,
    ) -> Result<Option<(f64, f64)>, String> {
        let coast = candidate.coast_ticks;
        let duration = candidate.duration_ticks;
        let shape = candidate.vertical_shape_mps2;
        let horizontal_braking_bias = candidate.horizontal_braking_bias;
        let start = o.physics_step + coast;
        let end = start + duration;
        // Native zero-thrust translation is independent of pointing.
        let mut entry = self.state_at(o)?;
        for _ in 0..coast {
            if self.selection.forecast_steps >= remaining_work {
                return Err("landing forecast resource limit".into());
            }
            entry.set_command(Command {
                throttle_frac: 0.0,
                target_attitude_rad: o.attitude_rad,
            });
            let contact = entry.step_physics_and_classify_contact(&self.ctx);
            self.selection.forecast_steps += 1;
            if contact != ContactClassification::None {
                break;
            }
        }
        if entry.physics_step != start
            || entry.contact_diagnostics(&self.ctx).classification != ContactClassification::None
        {
            self.record_candidate_result(
                candidate_index,
                shape,
                serde_json::json!({"coast_ticks":coast,"duration_ticks":duration,"result":"coast_contact"}),
            );
            return Ok(None);
        }
        let projected = entry.build_observation(&self.ctx);
        let mut burn = self.make_burn(start, shape, horizontal_braking_bias)?;
        let request = ManeuverRequestV2 {
            schema_version: 2,
            id: "arrival-then-poly-once".into(),
            goal: ManeuverGoalV2::LandOnMissionTargetAt {
                target_pad_id: self.ctx.target_pad.id.clone(),
                reference_end_physics_step: end,
            },
        };
        let admission = burn.submit(&request, &projected)?;
        self.selection.actuation_checks += burn.feedback().admission_actuation_checks;
        if admission != AdmissionV2::Accepted {
            self.record_candidate_result(
                candidate_index,
                shape,
                serde_json::json!({"coast_ticks":coast,"duration_ticks":duration,"admission":admission}),
            );
            return Ok(None);
        }
        let reference = burn.feedback().accepted.unwrap().reference;
        let thrust = crate::poly_landing::paired_mean(&reference, &self.ctx, 0);
        let attitude = thrust.x.atan2(thrust.y);
        if candidate_index.is_some() || self.selection.recovery_attempted.is_some() {
            let delta = ((attitude - o.attitude_rad + std::f64::consts::PI)
                .rem_euclid(std::f64::consts::TAU)
                - std::f64::consts::PI)
                .abs();
            if delta > coast as f64 / 120.0 * self.ctx.vehicle.max_rotation_rate_radps {
                self.record_candidate_result(
                    candidate_index,
                    shape,
                    serde_json::json!({"coast_ticks":coast,"duration_ticks":duration,"result":"preparation_too_short"}),
                );
                return Ok(None);
            }
        }
        // Repeat the coast with preparation, then reconstruct the exact
        // adapter at its actual predicted activation observation.
        let mut forecast = self.state_at(o)?;
        let mut contact = ContactClassification::None;
        for _ in 0..coast {
            if self.selection.forecast_steps >= remaining_work {
                return Err("landing forecast resource limit".into());
            }
            forecast.set_command(Command {
                throttle_frac: 0.0,
                target_attitude_rad: attitude,
            });
            contact = forecast.step_physics_and_classify_contact(&self.ctx);
            self.selection.forecast_steps += 1;
            if contact != ContactClassification::None {
                break;
            }
        }
        if contact != ContactClassification::None {
            if candidate_index.is_some() {
                self.record_candidate_result(
                    candidate_index,
                    shape,
                    serde_json::json!({"result":"prepared_coast_contact","contact":contact}),
                );
            }
            return Ok(None);
        }
        let mut burn = self.make_burn(start, shape, horizontal_braking_bias)?;
        if burn.submit(&request, &forecast.build_observation(&self.ctx))? != AdmissionV2::Accepted {
            return Err("deterministic prepared-coast admission changed".into());
        }
        self.selection.actuation_checks += burn.feedback().admission_actuation_checks;
        while forecast.physics_step < end + 4 && contact == ContactClassification::None {
            let ManeuverFrameV2::Command(frame) =
                burn.frame(&forecast.build_observation(&self.ctx))?
            else {
                break;
            };
            forecast.set_command(frame.command);
            for _ in 0..2 {
                if self.selection.forecast_steps >= remaining_work {
                    return Err("landing forecast resource limit".into());
                }
                contact = forecast.step_physics_and_classify_contact(&self.ctx);
                self.selection.forecast_steps += 1;
                if contact != ContactClassification::None {
                    break;
                }
            }
        }
        let pass = contact == ContactClassification::StableTouchdown { on_target: true };
        let mut candidate = serde_json::json!({"coast_ticks":coast,"duration_ticks":duration,"contact":contact,"contact_tick":forecast.physics_step,"result":if pass{"predicted_target_landing"}else{"forecast_failed"}});
        if self.minimum_fuel_timing || candidate_index.is_some() {
            candidate["remaining_fuel_kg"] = forecast.fuel_kg.into();
            candidate["speed_mps"] = forecast.velocity_mps.length().into();
            candidate["attitude_rad"] = forecast.attitude_rad.into();
            candidate["angular_rate_radps"] = forecast.angular_rate_radps.into();
        }
        self.record_candidate_result(candidate_index, shape, candidate);

        Ok(pass.then_some((forecast.fuel_kg, attitude)))
    }

    pub fn frame(
        &mut self,
        o: &Observation,
        remaining_forecast_work: u64,
    ) -> Result<ControllerFrame, String> {
        if self.closed
            || o.physics_step != self.next_tick
            || o.sim_time_s != o.physics_step as f64 / 120.0
        {
            return Err("closed or stale composition observation".into());
        }
        let forecast_ceiling = self
            .selection
            .forecast_steps
            .saturating_add(remaining_forecast_work);
        if self.next_tick == 0
            && let Some(arrival) = &mut self.arrival
        {
            if arrival.submit(self.program.arrival.as_ref().unwrap(), o)? != AdmissionV2::Accepted {
                return Err("arrival program admission failed".into());
            }
            self.arrival_active = true;
        }
        if self.arrival_active {
            match self.arrival.as_mut().unwrap().frame(o)? {
                ArrivalFrame::Command(frame) => {
                    self.next_tick += 2;
                    return Ok(frame);
                }
                ArrivalFrame::Resolved => self.arrival_active = false,
            }
        }
        if self.program.land && self.selection.selection_observation.is_none() {
            if matches!(self.no_plan_recovery, RecoveryPhase::Armed)
                && self
                    .state_at(o)?
                    .contact_diagnostics(&self.ctx)
                    .classification
                    != ContactClassification::None
            {
                self.closed = true;
                return Err(
                    "NoPlan recovery requires an airborne observation before contact".into(),
                );
            }
            let started = self.measure_timing.then(Instant::now);
            let result = self.select(o, remaining_forecast_work);
            self.selection_wall_ns = started.map(|t| t.elapsed().as_nanos() as u64);
            if let Err(error) = result {
                if self.minimum_fuel_timing || self.explicit_candidates.is_some() {
                    self.closed = true;
                }
                return Err(error);
            }
        }
        if self.selection.no_plan && !matches!(self.no_plan_recovery, RecoveryPhase::Disabled) {
            match self.recovery_frame(o, forecast_ceiling) {
                Ok(Some(frame)) => {
                    self.next_tick += 2;
                    return Ok(frame);
                }
                Ok(None) => {}
                Err(error) => {
                    self.closed = true;
                    return Err(error);
                }
            }
        }
        if self.burn_start == Some(o.physics_step) {
            let mut landing = self.make_burn(
                o.physics_step,
                self.selection.chosen_vertical_shape_mps2,
                self.selection.chosen_horizontal_braking_bias.unwrap_or(0.0),
            )?;
            let admission = landing.submit(
                &ManeuverRequestV2 {
                    schema_version: 2,
                    id: "arrival-then-poly-once".into(),
                    goal: ManeuverGoalV2::LandOnMissionTargetAt {
                        target_pad_id: self.ctx.target_pad.id.clone(),
                        reference_end_physics_step: self.reference_end.unwrap(),
                    },
                },
                o,
            )?;
            if admission != AdmissionV2::Accepted {
                return Err("forecast/live Poly admission mismatch".into());
            }
            self.selection.activation = Some(o.clone());
            self.landing = Some(landing);
        }
        let mut frame = ControllerFrame::command_only(Command {
            throttle_frac: 0.0,
            target_attitude_rad: self.hold_attitude,
        });
        frame.phase = Some(
            if self.program.land {
                "landing_guidance_coast"
            } else {
                "arrival_observation_tail"
            }
            .into(),
        );
        if !self.selection.reference_exhausted
            && let Some(landing) = &mut self.landing
        {
            match landing.frame(o)? {
                ManeuverFrameV2::Command(command) => frame = command,
                ManeuverFrameV2::ReferenceExhausted => {
                    self.selection.reference_exhausted = true;
                    frame.phase = Some("poly_reference_exhausted".into());
                }
            }
        }
        self.next_tick += 2;
        Ok(frame)
    }

    pub fn arrival_feedback(&self) -> Option<&ArrivalFeedback> {
        self.arrival.as_ref().map(|a| a.feedback())
    }
    pub fn landing_search(&self) -> &LandingSearchFeedback {
        &self.selection
    }
    pub fn feedback(&self) -> Option<ManeuverFeedbackV2> {
        self.landing.as_ref().map(|p| p.feedback())
    }
    pub fn work_steps(&self) -> u64 {
        self.selection.forecast_steps + self.arrival_feedback().map_or(0, |f| f.model_steps)
    }
    pub fn native_end(&mut self, o: &Observation, end: NativeEndV1) -> Result<(), String> {
        if self.closed {
            return Err("composition already closed".into());
        }
        if let Some(arrival) = &mut self.arrival {
            arrival.native_end(o);
        }
        if let Some(recovery) = self.selection.no_plan_recovery.as_mut() {
            recovery.native_end = Some(end.clone());
        }
        if let Some(landing) = &mut self.landing {
            landing.native_end(end)?;
        }
        self.closed = true;
        Ok(())
    }
}
