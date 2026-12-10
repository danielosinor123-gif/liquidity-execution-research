"""Historical-capacity schedule (HC).

Fixed daily capacity from strictly pre-start trailing volume only:
C = floor(kappa * median(pre-start volumes)). Blind to everything that happens
during the replay; halts on confirmed no-trade sessions. An empty pre-start
window is InsufficientPreStartData, never a silent fallback.
"""

from __future__ import annotations

from typing import Protocol

from .interface import (
    AllocationPolicy,
    BlockCode,
    DecisionInput,
    ExPostInput,
    PolicyDecision,
    PolicyParams,
)


class HistoricalCapacityPolicy(AllocationPolicy):
    policy_id = "HC"
    display_name = "Historical-capacity schedule"
    ex_post = False
    halts_on_confirmed_no_trade = True
    version = "1.0"

    def __init__(self, params: PolicyParams) -> None:
        self.params = params

    def decide(self, decision: DecisionInput) -> PolicyDecision:
        capacity = decision.pre_start_capacity
        if capacity is None:
            return PolicyDecision(
                allocated_shares=0,
                block=BlockCode.INSUFFICIENT_HISTORY,
                advisories=("insufficient_history",),
                capacity_used=None,
            )
        return PolicyDecision(allocated_shares=capacity, block=None, advisories=(), capacity_used=capacity)

    def decide_ex_post(self, decision: ExPostInput) -> PolicyDecision:
        raise TypeError("HistoricalCapacityPolicy is not an ex-post policy")