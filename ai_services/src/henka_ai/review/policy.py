"""Hard cumulative limits include transport retries, repairs and verification."""

from dataclasses import dataclass
from typing import Literal

from henka_ai.budgets import BudgetLimits
from henka_ai.config import ProviderProfile

ReviewPolicyName = Literal["quick", "standard", "deep"]


@dataclass(frozen=True)
class ReviewPolicy:
    name: str
    max_groups: int
    max_calls: int
    input_tokens: int
    output_tokens: int
    output_per_call: int
    input_per_call: int
    tool_calls: int
    rounds: int
    followup: bool

    def limits(self, supplied: BudgetLimits | None = None) -> BudgetLimits:
        base = supplied or BudgetLimits(
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            model_calls=self.max_calls,
            tool_calls=self.tool_calls,
        )
        return base.model_copy(
            update={
                "input_tokens": min(base.input_tokens, self.input_tokens),
                "output_tokens": min(base.output_tokens, self.output_tokens),
                "model_calls": min(base.model_calls, self.max_calls),
                "tool_calls": min(base.tool_calls, self.tool_calls),
            }
        )


POLICIES = {
    "quick": ReviewPolicy("quick", 2, 4, 16000, 4096, 1024, 4096, 4, 2, False),
    "standard": ReviewPolicy("standard", 4, 12, 60000, 12000, 1536, 8192, 16, 3, True),
    "deep": ReviewPolicy("deep", 8, 24, 120000, 24000, 2048, 12000, 40, 4, True),
}


def get_policy(name: str) -> ReviewPolicy:
    if name not in POLICIES:
        raise ValueError("review_policy must be quick, standard, or deep")
    return POLICIES[name]


def bounded_profile(profile: ProviderProfile, policy: ReviewPolicy) -> ProviderProfile:
    return profile.model_copy(
        update={
            "max_input_tokens_per_request": min(
                profile.max_input_tokens_per_request or policy.input_per_call,
                policy.input_per_call,
                profile.context_window_tokens - profile.context_safety_margin_tokens - 128,
            )
        }
    )


def output_limit(profile: ProviderProfile, policy: ReviewPolicy) -> int:
    window_allowance = profile.context_window_tokens // (
        8 if profile.context_window_tokens < 8192 else 4
    )
    return min(profile.max_output_tokens, policy.output_per_call, max(128, window_allowance))


def bounded_critic_profile(profile: ProviderProfile, policy: ReviewPolicy) -> ProviderProfile:
    # A concise analyst result becomes additional mandatory input for the critic.
    # Protect that headroom without increasing cumulative token or cost limits.
    limit = 6144 if policy.name == "quick" else policy.input_per_call
    return profile.model_copy(
        update={
            "max_input_tokens_per_request": min(
                profile.max_input_tokens_per_request or limit,
                limit,
                profile.context_window_tokens - profile.context_safety_margin_tokens - 128,
            )
        }
    )
