"""Equal-share schedule (EW).

floor(N/S) per session with the remainder distributed one share per session to
the earliest sessions. The schedule is exactly S sessions, fixed pre-start, and
ignores volume: its posture is halts_on_confirmed_no_trade = False, so it keeps
proposing into thin sessions and the engine raises participation breaches.
Per ADR-1 a blocked session's allocation is forfeited, never rolled forward.
"""

from __future__ import annotations

from typing import Protocol

from ..exact import exceeds_alpha
from .interface import (
    AllocationPolicy,
    BlockCode,
    DecisionInput,
    ExPostInput,
    PolicyDecision,
    PolicyParams,
)


def build_equal_share_schedule(order_shares: int, sessions: int) -> tuple[int, ...]:
    """floor(N/S) per session; the remainder lands one share per session on the earliest sessions."""
    if sessions < 1:
        raise ValueError("sessions must be >= 1")
    if order_shares < 0:
        raise ValueError("order_shares must be >= 0")
    base = order_shares // sessions
    remainder = order_shares - base * sessions
    return tuple(base + (1 if i < remainder else 0) for i in range(sessions))


class EqualSharePolicy(AllocationPolicy):
    policy_id = "EW"
    display_name = "Equal-share schedule"
    ex_post = False
    halts_on_confirmed_no_trade = False
    version = "1.0"

    def __init__(self, params: PolicyParams) -> None:
        self.params = params

    def decide(self, decision: DecisionInput) -> PolicyDecision:
        if decision.schedule is None:
            raise ValueError("EW requires a pre-built schedule")
        if decision.remaining <= 0:
            return PolicyDecision(allocated_shares=0, block=None, advisories=(), capacity_used=None)
        idx = decision.t - 1
        proposed = decision.schedule[idx] if 0 <= idx < len(decision.schedule) else 0
        advisories: tuple[str, ...] = ()
        return PolicyDecision(allocated_shares=proposed, block=None, advisories=advisories, capacity_used=proposed)

    def decide_ex_post(self, decision: ExPostInput) -> PolicyDecision:
        raise TypeError("EqualSharePolicy is not an ex-post policy")