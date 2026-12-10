"""Policy registry. Order matters for display: EW, HC, AT, RV."""

from __future__ import annotations

from typing import Callable

from .adaptive_trailing import AdaptiveTrailingPolicy, trailing_capacity
from .equal_share import EqualSharePolicy, build_equal_share_schedule
from .historical_capacity import HistoricalCapacityPolicy
from .interface import (
    AllocationPolicy,
    BlockCode,
    DecisionInput,
    ExPostInput,
    PolicyDecision,
    PolicyParams,
    SessionObservation,
)
from .realized_volume import RealizedVolumePolicy

POLICY_REGISTRY: dict[str, Callable[[PolicyParams], AllocationPolicy]] = {
    "EW": lambda p: EqualSharePolicy(p),
    "HC": lambda p: HistoricalCapacityPolicy(p),
    "AT": lambda p: AdaptiveTrailingPolicy(p),
    "RV": lambda p: RealizedVolumePolicy(p),
}

__all__ = [
    "POLICY_REGISTRY",
    "AllocationPolicy",
    "BlockCode",
    "DecisionInput",
    "ExPostInput",
    "PolicyDecision",
    "PolicyParams",
    "SessionObservation",
    "EqualSharePolicy",
    "HistoricalCapacityPolicy",
    "AdaptiveTrailingPolicy",
    "RealizedVolumePolicy",
    "build_equal_share_schedule",
    "trailing_capacity",
]