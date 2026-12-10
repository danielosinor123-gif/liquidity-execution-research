"""Layer C entry point: :func:`run_scenarios`.

Runs stress ``ReplayRequest`` objects through the engine
(``liquidity.engine.replay.replay``, imported lazily so this layer stays
importable while the engine is being written) and returns one
:class:`ScenarioResult` per request, every one tagged ``stress``.

The replay engine is imported lazily on purpose: ``liquidity/engine`` is a
concurrent deliverable and this layer must not import it at module import time.
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from ..dataset.models import AnalyticalDataset
from .models import (
    SCENARIO_TAG_STRESS,
    ScenarioRunner,
    ScenarioResult,
    StressScenario,
    check_stress_vocabulary,
    scenario_from_params,
    scenario_id_for,
    scenario_results_tagged,
)


def run_scenarios(
    dataset: AnalyticalDataset,
    requests: Sequence[Any],
    replay_fn: Any = None,
) -> tuple[ScenarioResult, ...]:
    """Replay ``requests`` (each tagged ``stress``) against ``dataset``.

    ``replay_fn`` is an injection point for tests; it defaults to
    ``liquidity.engine.replay.replay``. Returns one :class:`ScenarioResult` per
    request, in request order, all carrying ``scenario_tag == "stress"``.
    """
    runner = ScenarioRunner(replay_fn=replay_fn)
    return runner.run(dataset, requests)


def check_scenario_strings(scenarios: Iterable[StressScenario]) -> list[str]:
    """Vocabulary gate over scenario labels/descriptions (must return empty)."""
    hits: list[str] = []
    for scenario in scenarios:
        for text in (scenario.label, scenario.description):
            hits.extend(check_stress_vocabulary(text))
    return hits


def scenario_ids(requests: Iterable[Any]) -> tuple[str, ...]:
    """Deterministic scenario ids of a request list, in order."""
    return tuple(getattr(request, "scenario_id", "") or "" for request in requests)


__all__ = [
    "SCENARIO_TAG_STRESS",
    "ScenarioResult",
    "ScenarioRunner",
    "StressScenario",
    "check_scenario_strings",
    "check_stress_vocabulary",
    "run_scenarios",
    "scenario_from_params",
    "scenario_id_for",
    "scenario_ids",
    "scenario_results_tagged",
]