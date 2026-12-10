"""Layer C volume transforms.

Every transform returns a NEW immutable :class:`AnalyticalDataset`; records are
rebuilt with ``dataclasses.replace``. Invariants enforced by construction and
asserted in tests/test_stress_scenarios.py:

- quality flags are only ever appended, never removed;
- prices are never touched (``open/high/low/close/raw_close`` are copied
  verbatim, and ``StressScenario`` refuses to be constructed with
  ``touches_prices=True``);
- ``volume_shares is None`` (MISSING) and ``volume_shares == 0``
  (CONFIRMED NO-TRADE) stay distinct: a missing row never becomes a no-trade
  day, and a no-trade day is never inflated into volume;
- lineage is appended to ``manifest.derived_from`` so every derived dataset is
  auditable back to its parent;
- ``dataset_id`` is recomputed from the new sessions (it is content-addressed:
  sessions + calendar version + engine version, never a timestamp);
- no probability language appears in any scenario string.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from fractions import Fraction
from typing import Any, Sequence

from ..dataset.models import AnalyticalDataset, SessionRecord, compute_dataset_id
from ..exact import floor_div
from .models import StressScenario, scenario_from_params, scenario_id_for

LINEAGE_PREFIX = "stress"

#: The single source of scenario prose. Each sentence is a deterministic
#: construction statement; :class:`StressScenario` re-checks it for probability
#: language at construction time (docs/contracts.md section 6).
TRANSFORM_SCENARIOS: dict[str, str] = {
    "reduced_volume": (
        "Every supplied volume is replaced by floor(V * multiplier); missing volumes stay "
        "missing and confirmed zero volumes stay zero."
    ),
    "volume_floor": (
        "Every supplied positive volume is raised to at least floor_shares; missing volumes "
        "and confirmed zero volumes are unchanged."
    ),
    "consecutive_no_trade": (
        "count sessions starting at start_session_date are constructed as confirmed no-trade "
        "(volume 0, zero_volume flag); prices are untouched."
    ),
    "missing_interruption": (
        "session_date has its volume withheld and the row flagged missing_row; prices are "
        "untouched."
    ),
}


def scenario_for_transform(transform: str, **parameters: Any) -> StressScenario:
    """The deterministic :class:`StressScenario` describing one transform call.

    ``scenario_id`` matches the lineage entry written into
    ``manifest.derived_from`` by :func:`derive_dataset`, so a reader can pair a
    derived dataset with its scenario statement.
    """
    description = TRANSFORM_SCENARIOS.get(transform)
    if description is None:
        raise ValueError(
            f"unknown stress transform {transform!r}; known: {', '.join(sorted(TRANSFORM_SCENARIOS))}"
        )
    return scenario_from_params(transform, description, **parameters)


def as_fraction(value: Any) -> Fraction:
    """Accept int/Fraction/str ("num/den"); reject float outright."""
    if isinstance(value, bool):
        raise TypeError("a boolean is not a multiplier")
    if isinstance(value, float):
        raise TypeError(
            f"float is not permitted in a stress transform: {value!r}; use Fraction or 'num/den'"
        )
    if isinstance(value, int):
        return Fraction(value, 1)
    if isinstance(value, Fraction):
        return value
    if isinstance(value, str):
        from ..exact import fraction_from_str

        return fraction_from_str(value)
    raise TypeError(f"cannot use {type(value).__name__} as a Fraction")


def as_share_count(value: Any, name: str = "floor_shares") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int share count, got {type(value).__name__}")
    if value < 0:
        raise ValueError(f"{name} must not be negative")
    return value


def append_flag(record: SessionRecord, flag: str) -> SessionRecord:
    """Additive flags only: existing flags are preserved, new ones appended."""
    if flag in record.quality_flags:
        return record
    return replace(record, quality_flags=tuple(sorted(record.quality_flags + (flag,))))


def derive_dataset(
    dataset: AnalyticalDataset,
    records: Sequence[SessionRecord],
    scenario_id: str,
    transform: str,
    note: str = "",
) -> AnalyticalDataset:
    """Build the derived dataset: new records, appended lineage, new content id."""
    parent_id = dataset.manifest.dataset_id
    lineage = tuple(dataset.manifest.derived_from)
    if parent_id:
        lineage = lineage + (f"dataset:{parent_id}",)
    lineage = lineage + (f"{LINEAGE_PREFIX}:{transform}:{scenario_id}",)
    if note:
        lineage = lineage + (f"{LINEAGE_PREFIX}:note:{note}",)
    manifest = replace(
        dataset.manifest,
        dataset_id=compute_dataset_id(records, dataset.calendar_version),
        row_count=len(records),
        derived_from=lineage,
    )
    return AnalyticalDataset(
        instrument_id=dataset.instrument_id,
        calendar_id=dataset.calendar_id,
        calendar_version=dataset.calendar_version,
        sessions=tuple(records),
        manifest=manifest,
        schema_version=dataset.schema_version,
    )


def reduced_volume(dataset: AnalyticalDataset, multiplier: Any) -> AnalyticalDataset:
    """Scale every supplied volume down by ``multiplier``: ``floor(V * m)``.

    - ``None -> None`` (a missing row stays missing; it is never given a volume).
    - ``0 -> 0`` (a confirmed no-trade day stays a confirmed no-trade day).
    - A transformed volume that lands on exactly 0 gains the ``zero_volume``
      flag so the derived row states what it now asserts.

    Prices are copied verbatim. ``floor`` is ``liquidity.exact.floor_div``, so
    the arithmetic is exact for any rational ``m``.
    """
    scale = as_fraction(multiplier)
    if scale < 0:
        raise ValueError("multiplier must not be negative")
    scenario_id = scenario_id_for("reduced_volume", multiplier=scale)
    records: list[SessionRecord] = []
    for record in dataset.sessions:
        volume = record.volume_shares
        if volume is None:
            records.append(record)
            continue
        scaled = floor_div(volume * scale.numerator, scale.denominator)
        new_record = replace(record, volume_shares=scaled)
        if scaled == 0:
            new_record = append_flag(new_record, "zero_volume")
        records.append(new_record)
    return derive_dataset(
        dataset,
        records,
        scenario_id=scenario_id,
        transform="reduced_volume",
        note="",
    )


def volume_floor(dataset: AnalyticalDataset, floor_shares: Any) -> AnalyticalDataset:
    """Raise every supplied positive volume to at least ``floor_shares``.

    - ``None -> None`` (missing stays missing).
    - ``0 -> 0`` (a confirmed no-trade day is never inflated into volume: that
      is the hard rule "a missing row never becomes a no-trade day" read in both
      directions).
    - volumes already at or above the floor are unchanged.

    Prices are copied verbatim; no flag is appended because no row's meaning
    changes from "supplied volume" to something else.
    """
    floor_value = as_share_count(floor_shares, "floor_shares")
    scenario_id = scenario_id_for("volume_floor", floor_shares=floor_value)
    records: list[SessionRecord] = []
    for record in dataset.sessions:
        volume = record.volume_shares
        if volume is None or volume == 0:
            records.append(record)
            continue
        records.append(replace(record, volume_shares=max(volume, floor_value)))
    return derive_dataset(
        dataset,
        records,
        scenario_id=scenario_id,
        transform="volume_floor",
        note="",
    )


def consecutive_no_trade(
    dataset: AnalyticalDataset, start_session_date: date, count: Any
) -> AnalyticalDataset:
    """Make ``count`` consecutive sessions (from ``start_session_date``) no-trade.

    Each affected row's volume becomes exactly 0 and gains the ``zero_volume``
    flag; prices are untouched. A row whose volume is already missing is skipped
    (never converted to a no-trade day) but still consumes one position in the
    run, so the run boundary stays where the calendar put it. Rows that already
    carry a flag keep it: flags are additive.
    """
    if isinstance(count, bool) or not isinstance(count, int):
        raise TypeError(f"count must be an int, got {type(count).__name__}")
    if count < 1:
        raise ValueError("count must be at least 1")
    start_index = dataset.index_of(start_session_date)
    if start_index is None:
        raise ValueError(
            f"start_session_date {start_session_date.isoformat()} is not in dataset "
            f"{dataset.instrument_id}"
        )
    scenario_id = scenario_id_for(
        "consecutive_no_trade", start_session_date=start_session_date, count=count
    )
    records: list[SessionRecord] = []
    made_zero = 0
    for position, record in enumerate(dataset.sessions):
        inside = start_index <= position < start_index + count
        if inside and record.volume_shares is not None:
            record = append_flag(replace(record, volume_shares=0), "zero_volume")
            made_zero += 1
        records.append(record)
    return derive_dataset(
        dataset,
        records,
        scenario_id=scenario_id,
        transform="consecutive_no_trade",
        note=(
            f"start_session_date={start_session_date.isoformat()};count={count};"
            f"sessions_set_to_zero={made_zero};prices_untouched=true"
        ),
    )


def missing_interruption(dataset: AnalyticalDataset, session_date: date) -> AnalyticalDataset:
    """Withhold one session's volume and flag it ``missing_row``.

    The volume becomes ``None`` (MISSING) and the row gains ``missing_row``,
    which makes it unusable for every policy. Prices are untouched: the session
    keeps whatever prices the source supplied, because a missing volume is a
    missing fact about liquidity, not a statement about price.
    """
    index = dataset.index_of(session_date)
    if index is None:
        raise ValueError(
            f"session_date {session_date.isoformat()} is not in dataset {dataset.instrument_id}"
        )
    scenario_id = scenario_id_for("missing_interruption", session_date=session_date)
    records: list[SessionRecord] = []
    for position, record in enumerate(dataset.sessions):
        if position == index:
            record = append_flag(replace(record, volume_shares=None), "missing_row")
        records.append(record)
    return derive_dataset(
        dataset,
        records,
        scenario_id=scenario_id,
        transform="missing_interruption",
        note="",
    )


def available_transforms() -> tuple[str, ...]:
    """The named, deterministic transforms (docs/contracts.md section 6)."""
    return (
        "reduced_volume",
        "volume_floor",
        "consecutive_no_trade",
        "missing_interruption",
    )