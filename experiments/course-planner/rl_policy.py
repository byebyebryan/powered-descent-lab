"""One-step clipped policy-gradient training from sampled simulator outcomes."""
from statistics import mean, pstdev

import torch
from torch import nn

from learner import ACTIONS, FEATURES

SETTINGS = dict(hidden=32, learning_rate=.012, epochs=3, clip=.2, entropy_weight=.025,
                value_weight=.5, max_gradient_norm=1.)


class Policy(nn.Module):
    def __init__(self, centers, scales):
        super().__init__()
        self.register_buffer("centers", torch.tensor(centers, dtype=torch.float32))
        self.register_buffer("scales", torch.tensor(scales, dtype=torch.float32))
        hidden = SETTINGS["hidden"]
        self.shared = nn.Sequential(nn.Linear(len(FEATURES), hidden), nn.Tanh(), nn.Linear(hidden, hidden), nn.Tanh())
        self.actor = nn.Linear(hidden, len(ACTIONS))
        self.critic = nn.Linear(hidden, 1)

    def forward(self, observations):
        state = self.shared((observations - self.centers) / self.scales)
        return self.actor(state), self.critic(state).squeeze(-1)

    def export(self):
        return {key: value.detach().tolist() for key, value in self.state_dict().items()}

    @classmethod
    def restore(cls, weights):
        policy = cls(weights["centers"], weights["scales"])
        policy.load_state_dict({key: torch.tensor(v) for key, v in weights.items()}, strict=True)
        return policy.eval()

    @torch.no_grad()
    def decide(self, observations):
        logits, _ = self(torch.tensor(observations, dtype=torch.float32))
        return [ACTIONS[index] for index in logits.argmax(dim=-1).tolist()]


class PolicyGradient:
    def __init__(self, seed, observations):
        torch.manual_seed(seed)
        self.generator = torch.Generator().manual_seed(seed)
        columns = list(zip(*observations, strict=True))
        self.policy = Policy([mean(c) for c in columns], [max(pstdev(c), 1e-6) for c in columns])
        self.optimizer = torch.optim.Adam(self.policy.parameters(), lr=SETTINGS["learning_rate"])

    @torch.no_grad()
    def sample(self, observations):
        x = torch.tensor(observations, dtype=torch.float32)
        logits, values = self.policy(x)
        log_probabilities = logits.log_softmax(-1)
        action = torch.multinomial(log_probabilities.exp(), 1, generator=self.generator)
        return x, action.squeeze(-1), log_probabilities.gather(1, action).squeeze(-1), values

    def update(self, rollout, rewards):
        x, actions, old_logp, old_values = rollout
        target = torch.tensor(rewards, dtype=torch.float32)
        advantage = target - old_values
        advantage = advantage / advantage.std(unbiased=False).clamp_min(.1)
        for _ in range(SETTINGS["epochs"]):
            logits, values = self.policy(x)
            dist = torch.distributions.Categorical(logits=logits)
            ratio = (dist.log_prob(actions) - old_logp).exp()
            clip = SETTINGS["clip"]
            actor_loss = -torch.minimum(ratio * advantage, ratio.clamp(1 - clip, 1 + clip) * advantage).mean()
            value_loss = (values - target).square().mean()
            loss = actor_loss + SETTINGS["value_weight"] * value_loss - SETTINGS["entropy_weight"] * dist.entropy().mean()
            self.optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(self.policy.parameters(), SETTINGS["max_gradient_norm"])
            self.optimizer.step()
        if not torch.isfinite(loss):
            raise ValueError("policy update produced a nonfinite loss")
        return float(loss.detach())
