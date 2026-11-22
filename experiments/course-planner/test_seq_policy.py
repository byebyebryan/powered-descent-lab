import unittest

import torch

from seq_policy import SEQUENTIAL_ACTIONS, SEQUENTIAL_FEATURES, SequentialPPO, SequentialPolicy
from seq_metrics import summarize, timing


class SequentialPlannerTest(unittest.TestCase):
    def test_update_uses_terminal_return_at_both_decisions_and_preserves_mask(self):
        torch.set_num_threads(1)
        policy = SequentialPPO(401)
        start = [-.5] + [0.] * (len(SEQUENTIAL_FEATURES)-1)
        next_state = [.5] + [0.] * (len(SEQUENTIAL_FEATURES)-1)
        only_wait = [True, False, False, False, False]
        only_commit = [False, True, False, False, False]
        steps = []
        for state, eligible in ((start,only_wait),(next_state,only_commit)):
            action, logp, value = policy.model.act(state,eligible,torch.Generator().manual_seed(7))
            self.assertEqual(SEQUENTIAL_ACTIONS[action],"wait" if state==start else "direct")
            steps.append(dict(features=state,eligible=eligible,action_index=action,logp=logp,value=value))
        before = policy.model.weights()["critic.weight"]
        # The sole landing return is credited to both eligible observations.
        result = policy.update([dict(steps=steps,reward=1.5)])
        self.assertEqual(result["decisions"],2)
        self.assertNotEqual(policy.model.weights()["critic.weight"],before)
        restored = SequentialPolicy.restored(policy.model.weights())
        self.assertEqual(restored.act(start,only_wait),policy.model.act(start,only_wait))

    def test_offsets_share_one_arc_and_count_one_timing_window(self):
        def row(origin, offset, step):
            return dict(origin=origin,offset=offset,strategies={"ppo":dict(steps=[step])})
        act = dict(tick=240,next_tick=300,action="combined",applied=True)
        early = row("same",0,act)
        late = row("same",180,act)
        expected = timing([early,late],"ppo")
        self.assertEqual((expected["paired_arcs"],expected["shared_window"],expected["same_action_and_tick"]),(1,1,1))

    def test_declined_single_decision_request_also_counts_as_actual_commit(self):
        outcome = dict(landed=True, fuel_kg=100., overshoot_edge_m=0., reverse_travel_m=0.,
                       requests=1, applied=0, rejected=1, work=1200, handoff={"physics_step":180})
        flight = dict(outcome=outcome, steps=[dict(action="time",tick=180)])
        row = dict(origin="arc",offset=180,family="family",strategies={"prior":flight})
        result = summarize([row],("prior",),(),())["all"]["strategies"]["prior"]
        self.assertEqual((result["mean_commit_tick"],result["delayed_commit"]),(180,0))
