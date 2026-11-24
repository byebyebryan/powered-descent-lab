"""Categorical PPO over a sequence of sampled high-level flight decisions."""
import torch
from torch import nn

SEQUENTIAL_ACTIONS = ("wait", "direct", "lateral", "time", "combined")
SEQUENTIAL_FEATURES = (
    "target_dx", "height", "vx", "vy", "sin_attitude", "cos_attitude",
    "angular_rate", "fuel", "coast_crossing_x", "coast_crossing_time",
    "crossing_valid", "used_correction", "last_request_rejected",
)
SETTINGS = dict(width=48, rate=.003, epochs=4, clip=.2, entropy=.02, value=.5,
                gradient_limit=1., initial_wait_logit=1.25)


class SequentialPolicy(nn.Module):
    def __init__(self, *, inputs=len(SEQUENTIAL_FEATURES), actions=len(SEQUENTIAL_ACTIONS),
                 initial_first_logit=SETTINGS["initial_wait_logit"]):
        super().__init__()
        width = SETTINGS["width"]
        self.body = nn.Sequential(
            nn.Linear(inputs, width), nn.Tanh(), nn.Linear(width, width), nn.Tanh()
        )
        self.actor = nn.Linear(width, actions)
        self.critic = nn.Linear(width, 1)
        with torch.no_grad():
            self.actor.weight.mul_(.1)
            self.actor.bias.zero_()
            self.actor.bias[0] = initial_first_logit

    def forward(self, observations, mask):
        hidden = self.body(observations)
        unmasked = self.actor(hidden)
        logits = unmasked.masked_fill(~mask, torch.finfo(unmasked.dtype).min)
        return logits, self.critic(hidden).squeeze(-1)

    def weights(self):
        return {key: value.detach().tolist() for key, value in self.state_dict().items()}

    @classmethod
    def restored(cls, weights):
        model = cls()
        model.load_state_dict({key: torch.tensor(value) for key, value in weights.items()}, strict=True)
        return model.eval()

    @torch.no_grad()
    def act(self, observation, eligible, generator=None):
        logits, value = self(torch.tensor(observation, dtype=torch.float32), torch.tensor(eligible))
        logp = logits.log_softmax(-1)
        index = logits.argmax().item() if generator is None else torch.multinomial(
            logp.exp(), 1, generator=generator
        ).item()
        return index, logp[index].item(), value.item()


class SequentialPPO:
    def __init__(self, seed, policy_type=SequentialPolicy):
        torch.manual_seed(seed)
        self.model = policy_type()
        self.optimizer = torch.optim.Adam(self.model.parameters(), lr=SETTINGS["rate"])

    def update(self, flights):
        steps = [step for flight in flights for step in flight["steps"]]
        returns = [flight["reward"] for flight in flights for _ in flight["steps"]]
        x = torch.tensor([step["features"] for step in steps], dtype=torch.float32)
        mask = torch.tensor([step["eligible"] for step in steps])
        actions = torch.tensor([step["action_index"] for step in steps], dtype=torch.int64)
        old = torch.tensor([step["logp"] for step in steps], dtype=torch.float32)
        baseline = torch.tensor([step["value"] for step in steps], dtype=torch.float32)
        target = torch.tensor(returns, dtype=torch.float32)
        advantage = target - baseline
        advantage = (advantage - advantage.mean()) / advantage.std(unbiased=False).clamp_min(.1)
        for _ in range(SETTINGS["epochs"]):
            logits, value = self.model(x, mask)
            dist = torch.distributions.Categorical(logits=logits)
            ratio = (dist.log_prob(actions) - old).exp()
            clip = SETTINGS["clip"]
            actor_loss = -torch.minimum(ratio * advantage, ratio.clamp(1 - clip, 1 + clip) * advantage).mean()
            value_loss = (value - target).square().mean()
            loss = actor_loss + SETTINGS["value"] * value_loss - SETTINGS["entropy"] * dist.entropy().mean()
            if not torch.isfinite(loss):
                raise ValueError("nonfinite sequential PPO loss")
            self.optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(self.model.parameters(), SETTINGS["gradient_limit"])
            self.optimizer.step()
        return dict(loss=loss.item(), decisions=len(steps))
