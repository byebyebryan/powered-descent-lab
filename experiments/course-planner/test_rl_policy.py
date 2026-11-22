import unittest

import torch

from learner import ACTIONS
from rl_policy import Policy, PolicyGradient


class PolicyGradientTests(unittest.TestCase):
    def test_learns_from_one_sampled_reward_and_restores_greedy_decisions(self):
        torch.set_num_threads(1)
        left, right = [-1., 0., 0., 0., 0.], [1., 0., 0., 0., 0.]
        states = [left, right] * 16
        agent = PolicyGradient(101, states)
        before = agent.policy.export()
        for _ in range(24):
            sample = agent.sample(states)
            rewards = [float(ACTIONS[index] == ("lateral" if state[0] < 0 else "combined"))
                       for state, index in zip(states, sample[1].tolist(), strict=True)]
            agent.update(sample, rewards)
        frozen = agent.policy.export()
        self.assertNotEqual(frozen["actor.weight"], before["actor.weight"])
        self.assertEqual(Policy.restore(frozen).decide([left, right]), ["lateral", "combined"])
