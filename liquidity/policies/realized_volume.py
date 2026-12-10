"""Realized-volume participation scenario (RV) — EX-POST.

q_t = floor(alpha * V_t) using the session's FINAL volume, which is only
knowable after the close. ex_post = True permanently: this is an ex-post
scenario, never an executable daily trading algorithm, and every rendering of
its results must carry the badge.
"""

from __future__ import annotations

from typing import Protocol

from ..exact import floor_div
from .interface import (
    AllocationPolicy,
    BlockCode,
    DecisionInput,
    ExPostInput,
    PolicyDecision,
    PolicyParams,
)


class RealizedVolumePolicy(AllocationPolicy):
    policy_id = "RV"
    display_name = "Realized-volume participation (ex-post scenario)"
    ex_post = True
    halts_on_confirmed_no_trade = True
    version = "1.0"

    def __init__(self, params: PolicyParams) -> None:
        self.params = params

    def decide(self, decision: DecisionInput) -> PolicyDecision:
        raise TypeError("RealizedVolumePolicy must be decided ex post")

    def decide_ex_post(self, decision: ExPostInput) -> PolicyDecision:
        volume = decision.final_volume
        if volume is None:
            return PolicyDecision(
                allocated_shares=0, block=BlockCode.MISSING_VOLUME, advisories=(), capacity_used=None
            )
        if volume <= 0:
            return PolicyDecision(
                allocated_shares=0, block=BlockCode.CONFIRMED_NO_TRADE, advisories=(), capacity_used=None
            )
        k, d = self.params.alpha.numerator, self.params.alpha.denominator
        allocated = floor_div(k * volume, d)
        return PolicyDecision(allocated_shares=allocated, block=None, advisories=(), capacity_used=allocated)