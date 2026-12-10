"""Layer C: deterministic stress scenarios (docs/contracts.md section 6).

A stress scenario is a named, deliberately constructed transformation of a
supplied dataset, never a statistical draw. No invented scenario is assigned a
probability, and every result row produced from this layer is tagged
``stress``.
"""

from __future__ import annotations

from .models import (
    FORBIDDEN_STRESS_TERMS,
    SCENARIO_TAG_OBSERVED,
    SCENARIO_TAG_STRESS,
    ScenarioResult,
    ScenarioRunner,
    StressScenario,
    check_stress_vocabulary,
    scenario_from_params,
    scenario_id_for,
    scenario_results_tagged,
)
from .runner import check_scenario_strings, run_scenarios, scenario_ids
from .sweeps import (
    alternate_start_dates,
    available_sweeps,
    describe_alpha,
    max_horizon_cap,
    order_size_grid,
    participation_grid,
    trailing_window_grid,
)
from .volume import (
    TRANSFORM_SCENARIOS,
    append_flag,
    available_transforms,
    consecutive_no_trade,
    derive_dataset,
    missing_interruption,
    reduced_volume,
    scenario_for_transform,
    volume_floor,
)

__all__ = [
    "FORBIDDEN_STRESS_TERMS",
    "SCENARIO_TAG_OBSERVED",
    "SCENARIO_TAG_STRESS",
    "TRANSFORM_SCENARIOS",
    "ScenarioResult",
    "ScenarioRunner",
    "StressScenario",
    "alternate_start_dates",
    "append_flag",
    "available_sweeps",
    "available_transforms",
    "check_scenario_strings",
    "check_stress_vocabulary",
    "consecutive_no_trade",
    "derive_dataset",
    "describe_alpha",
    "max_horizon_cap",
    "missing_interruption",
    "order_size_grid",
    "participation_grid",
    "reduced_volume",
    "run_scenarios",
    "scenario_for_transform",
    "scenario_from_params",
    "scenario_id_for",
    "scenario_ids",
    "scenario_results_tagged",
    "trailing_window_grid",
    "volume_floor",
]