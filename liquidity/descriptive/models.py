"""Layer A (descriptive) data contracts.

See docs/blueprint-phase2.md section "descriptive/" and docs/contracts.md
section 2 (hard data rules). This layer characterises a supplied dataset: it
never allocates, forecasts, or scores anything, and it never invents a value
that the source did not supply. Every measure therefore carries its definition,
denominator, window and missing-data policy so that a reader can reproduce it.

Floats are rejected on construction: money is integer kobo, quantities are
whole shares, ratios are fractions.Fraction (docs/contracts.md section 1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from fractions import Fraction
from typing import Any, Iterator


class MissingPolicy(str, Enum):
    """How a measure treats sessions whose value was not supplied.

    - EXCLUDE_AND_COUNT: drop the session from the population and report the
      excluded count. Never silently shrinks a denominator.
    - NULL_WHEN_ABSENT: the measure itself is null when the required inputs are
      absent. Absence of data is never reported as zero.
    - BREAK_RUN: a missing session breaks a run and is reported separately; it is
      never merged into the run it interrupts.
    - REQUIRED: the inputs are required; nothing is inferred from other fields.
    """

    EXCLUDE_AND_COUNT = "EXCLUDE_AND_COUNT"
    NULL_WHEN_ABSENT = "NULL_WHEN_ABSENT"
    BREAK_RUN = "BREAK_RUN"
    REQUIRED = "REQUIRED"


def reject_float(node: Any, path: str = "value") -> None:
    """Recursively reject floats. bool is not a float; Fraction is not a float."""
    if isinstance(node, float):
        raise TypeError(f"float is not permitted here ({path}): {node!r}")
    if isinstance(node, dict):
        for key, item in node.items():
            reject_float(key, f"{path}.{key}")
            reject_float(item, f"{path}[{key!r}]")
    elif isinstance(node, (list, tuple)):
        for index, item in enumerate(node):
            reject_float(item, f"{path}[{index}]")


def canonical_node(node: Any) -> Any:
    """Convert a measure payload into JSON-canonical nodes (dates and Fractions).

    Fraction -> {"num": int, "den": int} exactly as dataset/models.py does, so
    the report layer never sees a float.
    """
    if node is None or isinstance(node, (bool, int, str)):
        return node
    if isinstance(node, Fraction):
        return {"num": node.numerator, "den": node.denominator}
    if isinstance(node, date):
        return node.isoformat()
    if isinstance(node, dict):
        return {str(key): canonical_node(item) for key, item in node.items()}
    if isinstance(node, (list, tuple)):
        return [canonical_node(item) for item in node]
    if isinstance(node, Enum):
        return canonical_node(node.value)
    raise TypeError(f"cannot canonicalise {type(node).__name__}: {node!r}")


@dataclass(frozen=True)
class Measure:
    """One descriptive measure of a dataset.

    ``value`` is the headline statistic (Fraction, int, str, tuple or None);
    ``numerator``/``denominator`` are the exact integers behind a ratio when the
    measure is a ratio; ``sample_size`` is the number of sessions that actually
    supported the statistic; ``detail`` carries the auditable breakdown
    (excluded counts, run boundaries, per-session rows).
    """

    measure_id: str
    definition: str
    denominator: str
    window: str
    missing_policy: str
    value: Any = None
    numerator: Any = None
    sample_size: int | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    missing_policy_code: MissingPolicy | None = None

    def __post_init__(self) -> None:
        for name in ("measure_id", "definition", "denominator", "window", "missing_policy"):
            text = getattr(self, name)
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"Measure requires a non-empty {name}")
        if self.missing_policy_code is not None and not isinstance(
            self.missing_policy_code, MissingPolicy
        ):
            raise TypeError("missing_policy_code must be a MissingPolicy")
        if self.sample_size is not None and self.sample_size < 0:
            raise ValueError("sample_size must not be negative")
        reject_float(self.value, f"{self.measure_id}.value")
        reject_float(self.numerator, f"{self.measure_id}.numerator")
        reject_float(self.detail, f"{self.measure_id}.detail")

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "measure_id": self.measure_id,
            "definition": self.definition,
            "denominator": self.denominator,
            "window": self.window,
            "missing_policy": self.missing_policy,
            "missing_policy_code": (
                self.missing_policy_code.value if self.missing_policy_code is not None else None
            ),
            "value": canonical_node(self.value),
            "numerator": canonical_node(self.numerator),
            "sample_size": self.sample_size,
            "detail": canonical_node(self.detail),
        }


@dataclass(frozen=True)
class DescriptiveReport:
    """The full Layer A output for one dataset: one Measure per requested id."""

    dataset_id: str
    measures: tuple[Measure, ...] = ()

    def __post_init__(self) -> None:
        seen: set[str] = set()
        for measure in self.measures:
            if measure.measure_id in seen:
                raise ValueError(f"duplicate measure_id in report: {measure.measure_id}")
            seen.add(measure.measure_id)

    @property
    def measure_ids(self) -> tuple[str, ...]:
        return tuple(m.measure_id for m in self.measures)

    def as_dict(self) -> dict[str, Measure]:
        return {m.measure_id: m for m in self.measures}

    def measure(self, measure_id: str) -> Measure | None:
        return self.as_dict().get(measure_id)

    def __iter__(self) -> Iterator[Measure]:
        return iter(self.measures)

    def __len__(self) -> int:
        return len(self.measures)

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "measures": [m.canonical_dict() for m in self.measures],
        }


def measure_from_spec(
    measure_id: str,
    definition: str,
    denominator: str,
    window: str,
    missing_policy: str,
    missing_policy_code: MissingPolicy,
    value: Any = None,
    numerator: Any = None,
    sample_size: int | None = None,
    detail: dict[str, Any] | None = None,
) -> Measure:
    """Build a Measure with the shared mandatory prose attached."""
    return Measure(
        measure_id=measure_id,
        definition=definition,
        denominator=denominator,
        window=window,
        missing_policy=missing_policy,
        value=value,
        numerator=numerator,
        sample_size=sample_size,
        detail=dict(detail or {}),
        missing_policy_code=missing_policy_code,
    )