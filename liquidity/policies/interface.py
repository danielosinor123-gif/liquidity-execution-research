"""The frozen policy/engine boundary (docs/contracts.md section 4).

Policies receive value objects, never a handle to the dataset. The engine
resolves blocked states from the row and zeroes the allocation; each policy
declares halts_on_confirmed_no_trade as an attribute (False only for EW), so
the EW exception is a declared policy posture, not an engine special case.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from fractions import Fraction
from typing import Protocol, Sequence


class BlockCode(str, Enum):
    MISSING_VOLUME = "blocked:missing"
    CONFIRMED_NO_TRADE = "blocked:no_trade"
    SUSPENDED = "blocked:suspended"
    INSUFFICIENT_HISTORY = "blocked:insufficient_history"
    PARTICIPATION_BREACH = "blocked:breach"


@dataclass(frozen=True)
class PolicyParams:
    """One params object; unused fields are inert per policy."""

    policy_id: str  # "EW" | "HC" | "AT" | "RV"
    alpha: Fraction = Fraction(1, 10)  # participation cap
    kappa: Fraction = Fraction(1, 10)  # capacity multiplier
    window: int = 5  # AT trailing window W
    min_prior: int = 1  # AT minimum prior data sessions m
    sessions: int = 30  # EW split count S
    hard_block_on_breach: bool = False
    version: str = "1.0"

    def __post_init__(self) -> None:
        if self.policy_id not in ("EW", "HC", "AT", "RV"):
            raise ValueError(f"unknown policy_id: {self.policy_id!r}")
        if self.window < 1 and self.policy_id == "AT":
            raise ValueError("AT requires window >= 1")
        if self.min_prior < 1 and self.policy_id == "AT":
            raise ValueError("AT requires min_prior >= 1")
        if self.sessions < 1 and self.policy_id == "EW":
            raise ValueError("EW requires sessions >= 1")
        if self.alpha <= 0:
            raise ValueError("alpha must be positive")
        if self.kappa <= 0:
            raise ValueError("kappa must be positive")


@dataclass(frozen=True)
class SessionObservation:
    """Value object. A policy can never reach the dataset through this."""

    session_index: int
    session_date: date
    volume_shares: int | None
    close_kobo: int | None
    quality_flags: tuple[str, ...]
    usable: bool  # False when any blocking-quality flag is present


@dataclass(frozen=True)
class DecisionInput:
    """Strictly pre-session information for session t. prior is sessions 1..t-1 ONLY."""

    t: int
    remaining: int
    prior: tuple[SessionObservation, ...]
    pre_start_capacity: int | None
    schedule: tuple[int, ...] | None


@dataclass(frozen=True)
class ExPostInput:
    """Post-close information. RV only, permanently badged EX-POST."""

    t: int
    remaining: int
    final_volume: int | None
    quality_flags: tuple[str, ...]


@dataclass(frozen=True)
class PolicyDecision:
    """allocated_shares is the pre-clamp proposal; the engine applies min(r_t, .)."""

    allocated_shares: int
    block: BlockCode | None
    advisories: tuple[str, ...] = field(default_factory=tuple)
    capacity_used: int | None = None


class AllocationPolicy(Protocol):
    policy_id: str
    display_name: str
    ex_post: bool  # True ONLY for RV
    halts_on_confirmed_no_trade: bool  # False ONLY for EW
    version: str

    def decide(self, decision: DecisionInput) -> PolicyDecision: ...

    def decide_ex_post(self, decision: ExPostInput) -> PolicyDecision: ...