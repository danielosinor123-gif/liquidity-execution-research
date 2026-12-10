"""Layer C (stress) data contracts.

See docs/blueprint-phase2.md section "stress/" and docs/contracts.md section 6:
**stress scenarios are deterministic, not statistical**. A scenario is a named,
deliberately constructed transformation of the supplied data. No invented
scenario is ever assigned a probability, and generated report strings carry no
probability language — that rule is enforced mechanically here by
:func:`check_stress_vocabulary`, which every ``StressScenario`` must pass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from typing import Any, Iterable, Sequence

from ..dataset.models import AnalyticalDataset
from ..exact import fraction_to_str

SCENARIO_TAG_STRESS = "stress"
SCENARIO_TAG_OBSERVED = "observed"

#: Terms that must never describe a stress scenario. docs/contracts.md section 6.
FORBIDDEN_STRESS_TERMS: tuple[str, ...] = (
    "likely",
    "likelihood",
    "probability",
    "probable",
    "expected value",
    "expected return",
    "guarantee",
    "guaranteed",
    "predicted",
    "prediction",
    "forecast",
    "chance of",
    "odds of",
    "confidence interval",
    "confidence level",
    "tail risk",
    "value at risk",
)

def check_stress_vocabulary(text: str) -> list[str]:
    """Return the list of forbidden probability phrases found in ``text``.

    Used as a gate on scenario labels/descriptions and by the report layer's
    vocabulary lint. Case-insensitive, whole-text substring scan.
    """
    if not isinstance(text, str):
        raise TypeError(f"check_stress_vocabulary expects str, got {type(text).__name__}")
    lowered = text.lower()
    hits: list[str] = []
    for term in FORBIDDEN_STRESS_TERMS:
        if term in lowered:
            hits.append(term)
    return hits


def _canonical_node(node: Any) -> Any:
    if node is None or isinstance(node, (bool, int, str)):
        return node
    if isinstance(node, Fraction):
        return {"num": node.numerator, "den": node.denominator}
    if isinstance(node, date):
        return node.isoformat()
    if isinstance(node, dict):
        return {str(key): _canonical_node(item) for key, item in node.items()}
    if isinstance(node, (list, tuple, set, frozenset)):
        return [_canonical_node(item) for item in node]
    raise TypeError(f"cannot canonicalise {type(node).__name__}: {node!r}")


def format_parameter(value: Any) -> str:
    """Deterministic text for a scenario parameter (Fraction -> "num/den")."""
    if isinstance(value, Fraction):
        return fraction_to_str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def scenario_id_for(transform: str, **parameters: Any) -> str:
    """Deterministic scenario id from the transform name and its parameters.

    No wall-clock, no randomness: the same transform and parameters always
    produce the same id, so ids are stable across rebuilds (blueprint section 1:
    deterministic ids).
    """
    parts = ",".join(f"{key}={format_parameter(parameters[key])}" for key in sorted(parameters))
    return f"{transform}({parts})" if parts else transform


def scenario_from_params(transform: str, description: str, **parameters: Any) -> "StressScenario":
    """Build a StressScenario with a deterministic id and a vocabulary check."""
    return StressScenario(
        scenario_id=scenario_id_for(transform, **parameters),
        transform=transform,
        label=f"{transform}: {', '.join(f'{k}={format_parameter(parameters[k])}' for k in sorted(parameters))}",
        description=description,
        parameters={key: _canonical_node(value) for key, value in sorted(parameters.items())},
    )


@dataclass(frozen=True)
class StressScenario:
    """A named, deterministic construction of a stress dataset.

    ``label`` and ``description`` must contain no probability language; the
    constructor enforces it (docs/contracts.md section 6).
    """

    scenario_id: str
    transform: str
    label: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)
    touches_prices: bool = False
    lineage_note: str = ""

    def __post_init__(self) -> None:
        for name in ("scenario_id", "transform", "label", "description"):
            text = getattr(self, name)
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"StressScenario requires a non-empty {name}")
        for text in (self.label, self.description):
            hits = check_stress_vocabulary(text)
            if hits:
                raise ValueError(
                    f"probability/vocabulary language in stress scenario {self.scenario_id}: "
                    f"{', '.join(sorted(set(hits)))}"
                )
        if self.touches_prices:
            raise ValueError(
                "stress transforms never touch prices (docs/contracts.md section 2): "
                f"{self.scenario_id}"
            )

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "transform": self.transform,
            "label": self.label,
            "description": self.description,
            "parameters": _canonical_node(self.parameters),
            "touches_prices": self.touches_prices,
            "lineage_note": self.lineage_note,
        }


@dataclass(frozen=True)
class ScenarioResult:
    """One stress replay outcome.

    ``replay_result`` is the engine's ``ReplayResult`` (duck-typed here to keep
    this layer importable while the engine is still being written);
    ``outcome`` carries the headline fields copied structurally so a report can
    render them without importing the engine.
    """

    scenario_id: str
    scenario_tag: str
    dataset_id: str
    request_id: str
    result_id: str
    policy_id: str
    outcome: dict[str, Any] = field(default_factory=dict)
    replay_result: Any = None
    request: Any = None

    def __post_init__(self) -> None:
        if self.scenario_tag != SCENARIO_TAG_STRESS:
            raise ValueError(
                f"ScenarioResult must be tagged {SCENARIO_TAG_STRESS!r}, got {self.scenario_tag!r}"
            )

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "scenario_tag": self.scenario_tag,
            "dataset_id": self.dataset_id,
            "request_id": self.request_id,
            "result_id": self.result_id,
            "policy_id": self.policy_id,
            "outcome": _canonical_node(self.outcome),
        }


class ScenarioRunner:
    """Runs ReplayRequests through the engine and tags every outcome "stress".

    ``replay_fn`` defaults to ``liquidity.engine.replay.replay``, imported
    lazily inside :meth:`run` so this module never imports the engine at import
    time (the engine is a concurrent deliverable). Pass a callable to run
    scenarios against a different replay implementation.
    """

    def __init__(self, replay_fn: Any = None, require_stress_tag: bool = True) -> None:
        self._replay_fn = replay_fn
        self.require_stress_tag = require_stress_tag

    def _resolve_replay(self) -> Any:
        if self._replay_fn is not None:
            return self._replay_fn
        from ..engine.replay import replay  # lazy: engine is a concurrent deliverable

        return replay

    def run(
        self, dataset: AnalyticalDataset, requests: Sequence[Any]
    ) -> tuple[ScenarioResult, ...]:
        replay = self._resolve_replay()
        results: list[ScenarioResult] = []
        for request in requests:
            if self.require_stress_tag and getattr(request, "scenario_tag", None) != SCENARIO_TAG_STRESS:
                raise ValueError(
                    "ScenarioRunner only accepts requests tagged "
                    f"{SCENARIO_TAG_STRESS!r} (docs/contracts.md section 6); got "
                    f"{getattr(request, 'scenario_tag', None)!r}"
                )
            result = replay(dataset, request)
            result_tag = getattr(result, "scenario_tag", None)
            if result_tag is not None and result_tag != SCENARIO_TAG_STRESS:
                raise ValueError(
                    f"engine returned scenario_tag {result_tag!r} for a stress request: "
                    "stress results must be tagged 'stress' (docs/contracts.md section 6)"
                )
            outcome = {
                "allocated_total": getattr(result, "allocated_total", None),
                "residual_shares": getattr(result, "residual_shares", None),
                "complete": getattr(result, "complete", None),
                "completion_session_index": getattr(result, "completion_session_index", None),
                "completion_session_date": _date_or_none(
                    getattr(result, "completion_session_date", None)
                ),
                "blocked_session_count": getattr(result, "blocked_session_count", None),
                "breach_session_count": getattr(result, "breach_session_count", None),
            }
            results.append(
                ScenarioResult(
                    scenario_id=getattr(request, "scenario_id", "") or "",
                    scenario_tag=SCENARIO_TAG_STRESS,
                    dataset_id=_dataset_id_of(result) or dataset.manifest.dataset_id,
                    request_id=getattr(request, "request_id", ""),
                    result_id=getattr(result, "result_id", ""),
                    policy_id=_policy_id_of(request),
                    outcome=outcome,
                    replay_result=result,
                    request=request,
                )
            )
        return tuple(results)


def _date_or_none(value: Any) -> str | None:
    if isinstance(value, date):
        return value.isoformat()
    return None if value is None else str(value)


def _policy_id_of(request: Any) -> str:
    params = getattr(request, "policy", None)
    policy_id = getattr(params, "policy_id", None)
    return policy_id if isinstance(policy_id, str) else ""


def _dataset_id_of(result: Any) -> str:
    value = getattr(result, "dataset_id", None)
    return value if isinstance(value, str) else ""


def scenario_results_tagged(results: Iterable[ScenarioResult]) -> bool:
    """True when every result carries the stress tag (report-layer gate)."""
    return all(r.scenario_tag == SCENARIO_TAG_STRESS for r in results)