"""Adaptive trailing-volume schedule (AT).

Capacity is recomputed each session from the rolling window ending strictly
before it: C_t = floor(kappa * median(V_{t-W..t-1})). Population per ADR-3:
nulls (missing) excluded, confirmed zeros included; the denominator is the count
of non-null sessions in the window. Requires min_prior data sessions, else
insufficient history. Decision time = end of session t-1.
"""

from __future__ import annotations

from typing import Protocol

from ..exact import floor_div, median_fraction
from .interface import (
    AllocationPolicy,
    BlockCode,
    DecisionInput,
    ExPostInput,
    PolicyDecision,
    PolicyParams,
    SessionObservation,
)


def trailing_capacity(
    prior: tuple[SessionObservation, ...], *, window: int, min_prior: int, kappa
) -> tuple[int | None, int]:
    """Return (capacity, sample_size). capacity is None when history is insufficient.

    Population: non-null volumes from the last `window` prior sessions; zeros
    included. Ordering/median is exact (fractions), never float.
    """
    recent = [o.volume_shares for o in prior[-window:] if o.volume_shares is not None]
    sample_size = len(recent)
    if sample_size < min_prior:
        return None, sample_size
    median = median_fraction(recent)
    assert median is not None
    scaled = kappa * median
    capacity = floor_div(scaled.numerator, scaled.denominator)
    return capacity, sample_size


class AdaptiveTrailingPolicy(AllocationPolicy):
    policy_id = "AT"
    display_name = "Adaptive trailing-volume schedule"
    ex_post = False
    halts_on_confirmed_no_trade = True
    version = "1.0"

    def __init__(self, params: PolicyParams) -> None:
        self.params = params

    def decide(self, decision: DecisionInput) -> PolicyDecision:
        capacity, _sample = trailing_capacity(
            decision.prior,
            window=self.params.window,
            min_prior=self.params.min_prior,
            kappa=self.params.kappa,
        )
        if capacity is None:
            return PolicyDecision(
                allocated_shares=0,
                block=BlockCode.INSUFFICIENT_HISTORY,
                advisories=("insufficient_history",),
                capacity_used=None,
            )
        return PolicyDecision(allocated_shares=capacity, block=None, advisories=(), capacity_used=capacity)

    def decide_ex_post(self, decision: ExPostInput) -> PolicyDecision:
        raise TypeError("AdaptiveTrailingPolicy is not an ex-post policy")