"""Layer A measure registry: the twelve descriptive measures.

``MEASURE_REGISTRY`` is the single source of truth for each measure's mandatory
prose (definition, denominator, window, missing-data policy) *and* for its
computation: the spec's ``compute`` returns the value/numerator/sample_size/
detail payload, and the spec fills in the prose. That way the prose a reader
sees is the prose the registry declares, and there is exactly one copy of it.

Rules enforced throughout (docs/contracts.md section 2 hard data rules):

- ``volume_shares is None`` means MISSING and ``volume_shares == 0`` means
  CONFIRMED NO-TRADE. The two are never conflated, and neither is ever
  forward-filled.
- Absence of data is never reported as zero: a missing input yields ``None``
  (``NULL_WHEN_ABSENT``), never a zero value.
- Only supplied fields are used. ``traded_value_kobo`` is never derived from
  price x volume, and the single average-price measure is an *implied average of
  supplied traded value over supplied volume* — not a VWAP benchmark.
- All arithmetic is exact (int / fractions.Fraction). No float ever enters.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction
from typing import Any, Callable, Iterable, Sequence

from ..dataset.models import AnalyticalDataset, SessionRecord
from ..exact import fraction_to_str
from .models import MissingPolicy, Measure
from .rolling import DEFAULT_WINDOW as _ROLLING_WINDOW_DEFAULT
from .rolling import rolling_median_volume

# --------------------------------------------------------------------------- #
# Constants (all stated in the measure prose, never implied)
# --------------------------------------------------------------------------- #

DEFAULT_ROLLING_WINDOW = _ROLLING_WINDOW_DEFAULT  # 5 sessions, strictly preceding
PERCENTILE_LEVELS: tuple[str, ...] = ("p25", "p50", "p75", "p90", "p99")
PERCENTILE_RANKS: dict[str, Fraction] = {
    "p25": Fraction(1, 4),
    "p50": Fraction(1, 2),
    "p75": Fraction(3, 4),
    "p90": Fraction(9, 10),
    "p99": Fraction(99, 100),
}
VALUE_BIN_WIDTH = 1_000_000  # shares per histogram bin (documented, fixed)
UNBOUNDED_TOP_BIN = "+inf"


# --------------------------------------------------------------------------- #
# Calendar support (injected dependency; documented Mon-Fri fallback)
# --------------------------------------------------------------------------- #


def resolve_calendar(calendar_id: str | None = None) -> Any | None:
    """Return the injected sessions calendar, or None when it is unavailable.

    ``liquidity.validation.calendar.NGXLikeCalendar`` is the real calendar
    (blueprint section "validation/"). It is imported lazily so this layer
    works before that module lands; when it is missing the measure falls back to
    a locally implemented Monday-Friday count and says so in its detail.
    """
    try:
        from ..validation.calendar import NGXLikeCalendar  # type: ignore[attr-defined]
    except Exception:
        return None
    for candidate in (lambda: NGXLikeCalendar(), lambda: NGXLikeCalendar(calendar_id or "")):
        try:
            calendar = candidate()
        except Exception:
            continue
        if calendar is not None:
            return calendar
    return None


def weekday_sessions_between(start: date, end: date) -> tuple[date, ...]:
    """Monday-Friday sessions in [start, end], inclusive. Placeholder calendar.

    Phase 2 ships without public holidays on purpose
    (docs/synthetic-dataset-spec.md); the real calendar arrives with the Phase 1
    data decision.
    """
    days: list[date] = []
    current = start
    while current <= end:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return tuple(days)


def calendar_sessions(calendar_id: str | None, start: date, end: date) -> tuple[date, ...]:
    """Sessions in [start, end] under the injected calendar, else Mon-Fri."""
    calendar = resolve_calendar(calendar_id)
    if calendar is not None:
        try:
            result = calendar.sessions_between(start, end)
        except Exception:
            result = None
        if result is not None:
            return tuple(result)
    return weekday_sessions_between(start, end)


def calendar_basis() -> str:
    """Which calendar produced the coverage denominator (stated in the measure)."""
    return (
        "liquidity.validation.calendar.NGXLikeCalendar"
        if resolve_calendar() is not None
        else "Mon-Fri placeholder count implemented in liquidity.descriptive.measures"
    )


# --------------------------------------------------------------------------- #
# Exact helpers
# --------------------------------------------------------------------------- #


def percentile_exact(values: Sequence[int], rank: Fraction) -> Fraction | None:
    """Exact percentile with linear interpolation between order statistics.

    ``rank = p * (n - 1)``; the value is ``v[floor(rank)]`` plus the
    interpolation weight times the gap to the next order statistic. Everything
    is Fraction arithmetic, so ``p50`` of ``[100, 200, 300, 400]`` is exactly
    ``250`` rather than a float approximation.
    """
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    if n == 1:
        return Fraction(ordered[0])
    position = rank * Fraction(n - 1, 1)
    lower_index = position.numerator // position.denominator
    weight = position - lower_index
    low = Fraction(ordered[lower_index])
    if weight == 0 or lower_index == n - 1:
        return low
    high = Fraction(ordered[lower_index + 1])
    return low + weight * (high - low)


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None


def _positive_volumes(records: Sequence[SessionRecord]) -> list[int]:
    """Population rule shared by percentiles and the histogram: supplied AND > 0."""
    return [r.volume_shares for r in records if r.volume_shares is not None and r.volume_shares > 0]


def _dates_with(
    records: Sequence[SessionRecord], predicate: Callable[[SessionRecord], bool]
) -> tuple[str, ...]:
    return tuple(_iso(r.session_date) for r in records if predicate(r))


def zero_volume_runs(records: Sequence[SessionRecord]) -> dict[str, Any]:
    """Runs of consecutive confirmed-zero-volume sessions.

    A run is a maximal streak of sessions whose *supplied* volume is exactly 0.
    A MISSING session (``volume_shares is None``) breaks a run and is never
    merged into it: it is reported separately with its adjacency, which is the
    audit trail for "a missing row never becomes a no-trade day".
    """
    runs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for position, record in enumerate(records):
        if record.volume_shares == 0:
            if current is None:
                current = {
                    "start_session": _iso(record.session_date),
                    "end_session": _iso(record.session_date),
                    "length_sessions": 1,
                    "start_position": position,
                    "end_position": position,
                }
            else:
                current["end_session"] = _iso(record.session_date)
                current["length_sessions"] += 1
                current["end_position"] = position
        elif current is not None:
            runs.append(current)
            current = None
    if current is not None:
        runs.append(current)

    missing: list[dict[str, Any]] = []
    for position, record in enumerate(records):
        if record.volume_shares is not None:
            continue
        neighbours_zero = (
            position > 0
            and records[position - 1].volume_shares == 0
            or position + 1 < len(records)
            and records[position + 1].volume_shares == 0
        )
        missing.append(
            {
                "session": _iso(record.session_date),
                "position": position,
                "adjacent_to_zero_volume": bool(neighbours_zero),
                "breaks_run": bool(neighbours_zero),
            }
        )
    return {
        "runs": tuple(dict(run, length_sessions=int(run["length_sessions"])) for run in runs),
        "run_lengths": tuple(int(run["length_sessions"]) for run in runs),
        "run_count": len(runs),
        "confirmed_zero_sessions": sum(1 for r in records if r.volume_shares == 0),
        "missing_sessions": tuple(missing),
        "missing_session_count": len(missing),
    }


def equal_price_runs(records: Sequence[SessionRecord]) -> dict[str, Any]:
    """Runs of sessions sharing the same supplied close price.

    A session with no supplied close breaks the run (``BREAK_RUN``): the price
    is never carried forward, which is the "never forward-fill" rule applied to
    prices as well as volumes.
    """
    runs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    null_sessions: list[dict[str, Any]] = []
    for position, record in enumerate(records):
        close = record.close_kobo
        if close is None:
            if current is not None:
                runs.append(current)
                current = None
            null_sessions.append({"session": _iso(record.session_date), "position": position})
            continue
        if current is not None and current["close_kobo"] == close:
            current["end_session"] = _iso(record.session_date)
            current["end_position"] = position
            current["length_sessions"] += 1
        else:
            if current is not None:
                runs.append(current)
            current = {
                "start_session": _iso(record.session_date),
                "end_session": _iso(record.session_date),
                "close_kobo": close,
                "length_sessions": 1,
                "start_position": position,
                "end_position": position,
            }
    if current is not None:
        runs.append(current)
    lengths = tuple(int(run["length_sessions"]) for run in runs)
    return {
        "runs": tuple(runs),
        "run_lengths": lengths,
        "run_count": len(runs),
        "stale_run_count": sum(1 for length in lengths if length >= 2),
        "longest_run_sessions": max(lengths) if lengths else None,
        "sessions_with_close": sum(1 for r in records if r.close_kobo is not None),
        "sessions_without_close": tuple(null_sessions),
        "sessions_without_close_count": len(null_sessions),
    }


# --------------------------------------------------------------------------- #
# Measure specification: one prose copy, one compute function
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class MeasureSpec:
    """The registry entry for one measure.

    ``definition``, ``denominator``, ``window`` and ``missing_policy`` are
    always non-empty; ``Measure.__post_init__`` re-checks the invariant, so a
    registry entry can never ship prose-less.

    ``compute`` returns a payload dict with ``value``/``numerator``/
    ``sample_size``/``detail`` and may override ``window`` with a data-dependent
    phrasing (e.g. the actual date range); anything absent stays None.
    """

    measure_id: str
    definition: str
    denominator: str
    window: str
    missing_policy: str
    missing_policy_code: MissingPolicy
    compute: Callable[[AnalyticalDataset], dict[str, Any]]

    def measure(self, dataset: AnalyticalDataset) -> Measure:
        payload = dict(self.compute(dataset))
        window = payload.pop("window", self.window)
        return Measure(
            measure_id=self.measure_id,
            definition=self.definition,
            denominator=self.denominator,
            window=window,
            missing_policy=self.missing_policy,
            value=payload.get("value"),
            numerator=payload.get("numerator"),
            sample_size=payload.get("sample_size"),
            detail=dict(payload.get("detail") or {}),
            missing_policy_code=self.missing_policy_code,
        )


# --------------------------------------------------------------------------- #
# Compute functions (one per measure; prose lives in the registry below)
# --------------------------------------------------------------------------- #


def compute_session_coverage(dataset: AnalyticalDataset) -> dict[str, Any]:
    records = dataset.sessions
    if not records:
        return {
            "value": None,
            "numerator": 0,
            "sample_size": 0,
            "window": "dataset date range (empty dataset: no range)",
            "detail": {
                "calendar_id": dataset.calendar_id,
                "calendar_version": dataset.calendar_version,
                "calendar_basis": calendar_basis(),
                "sessions_present": 0,
                "calendar_sessions": 0,
                "coverage_gap_sessions": (),
                "coverage_gap_count": 0,
            },
        }
    start, end = dataset.date_range
    expected = calendar_sessions(dataset.calendar_id, start, end)
    present = {r.session_date for r in records}
    gaps = tuple(_iso(day) for day in expected if day not in present)
    return {
        "value": Fraction(len(records), len(expected)) if expected else None,
        "numerator": len(records),
        "sample_size": len(records),
        "window": f"dataset date range {_iso(start)}..{_iso(end)}",
        "detail": {
            "calendar_id": dataset.calendar_id,
            "calendar_version": dataset.calendar_version,
            "calendar_basis": calendar_basis(),
            "dataset_date_range": [_iso(start), _iso(end)],
            "sessions_present": len(records),
            "calendar_sessions": len(expected),
            "coverage_gap_sessions": gaps,
            "coverage_gap_count": len(gaps),
        },
    }


def compute_zero_volume_run_count(dataset: AnalyticalDataset) -> dict[str, Any]:
    records = dataset.sessions
    run_report = zero_volume_runs(records)
    detail = dict(run_report)
    detail["total_sessions"] = len(records)
    return {
        "value": run_report["run_count"],
        "numerator": run_report["confirmed_zero_sessions"],
        "sample_size": run_report["confirmed_zero_sessions"],
        "window": f"full dataset in session order ({len(records)} sessions)",
        "detail": detail,
    }


def compute_zero_volume_run_lengths(dataset: AnalyticalDataset) -> dict[str, Any]:
    records = dataset.sessions
    run_report = zero_volume_runs(records)
    detail = dict(run_report)
    detail["total_sessions"] = len(records)
    detail["longest_run_sessions"] = (
        max(run_report["run_lengths"]) if run_report["run_lengths"] else None
    )
    return {
        "value": run_report["run_lengths"],
        "numerator": run_report["confirmed_zero_sessions"],
        "sample_size": run_report["confirmed_zero_sessions"],
        "window": f"full dataset in session order ({len(records)} sessions)",
        "detail": detail,
    }


def compute_volume_percentiles(dataset: AnalyticalDataset) -> dict[str, Any]:
    records = dataset.sessions
    population = _positive_volumes(records)
    excluded_null = sum(1 for r in records if r.volume_shares is None)
    excluded_zero = sum(1 for r in records if r.volume_shares == 0)
    percentiles = {
        level: percentile_exact(population, PERCENTILE_RANKS[level]) for level in PERCENTILE_LEVELS
    }
    return {
        "value": percentiles.get("p50"),
        "numerator": len(population),
        "sample_size": len(population),
        "window": f"full dataset ({len(records)} sessions, single cross-section)",
        "detail": {
            "percentiles": percentiles,
            "population_size": len(population),
            "excluded_missing_sessions": excluded_null,
            "excluded_zero_volume_sessions": excluded_zero,
            "total_sessions": len(records),
            "min_shares": min(population) if population else None,
            "max_shares": max(population) if population else None,
            "method": (
                "exact linear interpolation between order statistics at rank p*(n-1); "
                "fractions.Fraction throughout, no float ranking"
            ),
            "population_rule": "volume_shares supplied AND greater than zero",
        },
    }


def compute_rolling_median_volume(dataset: AnalyticalDataset) -> dict[str, Any]:
    records = dataset.sessions
    points = rolling_median_volume(
        tuple(r.volume_shares for r in records),
        window=DEFAULT_ROLLING_WINDOW,
        session_dates=tuple(r.session_date for r in records),
    )
    last = points[-1] if points else None
    return {
        "value": last.median_shares if last is not None else None,
        "numerator": last.sample_size if last is not None else None,
        "sample_size": last.sample_size if last is not None else 0,
        "detail": {
            "window_sessions": DEFAULT_ROLLING_WINDOW,
            "window_rule": (
                "median of the 5 sessions strictly preceding each session (positions i-5..i-1); "
                "positions with fewer than 5 preceding sessions carry no median"
            ),
            "population_rule": (
                "null volumes excluded from the window; confirmed zero volumes included "
                "(ADR-3); sample_size is the count of non-null volumes in each window"
            ),
            "median_source": "liquidity.exact.median_fraction",
            "series": tuple(point.canonical_dict() for point in points),
        },
    }


def compute_volume_distribution(dataset: AnalyticalDataset) -> dict[str, Any]:
    records = dataset.sessions
    population = _positive_volumes(records)
    excluded_null = sum(1 for r in records if r.volume_shares is None)
    excluded_zero = sum(1 for r in records if r.volume_shares == 0)
    edges: list[int] = []
    if population:
        edge = 0
        while edge <= max(population):
            edges.append(edge)
            edge += VALUE_BIN_WIDTH
    bins: list[dict[str, Any]] = []
    for index, lower in enumerate(edges):
        upper = edges[index + 1] if index + 1 < len(edges) else None
        count = sum(
            1 for volume in population if volume >= lower and (upper is None or volume < upper)
        )
        bins.append(
            {
                "lower_edge_shares": lower,
                "upper_edge_shares": upper,
                "upper_edge_label": UNBOUNDED_TOP_BIN if upper is None else str(upper),
                "count": count,
            }
        )
    return {
        "value": len(population) if population else None,
        "numerator": len(population),
        "sample_size": len(population),
        "window": f"full dataset ({len(records)} sessions, single cross-section)",
        "detail": {
            "bin_width_shares": VALUE_BIN_WIDTH,
            "edges_shares": tuple(edges),
            "edge_rule": (
                "fixed bin edges at multiples of 1,000,000 shares with an unbounded top bin; "
                "edges are a stated convention, not data-derived quantiles"
            ),
            "bins": tuple(bins),
            "counts": tuple(bin["count"] for bin in bins),
            "binned_sessions": len(population),
            "excluded_missing_sessions": excluded_null,
            "excluded_zero_volume_sessions": excluded_zero,
            "total_sessions": len(records),
        },
    }


def compute_traded_value_coverage(dataset: AnalyticalDataset) -> dict[str, Any]:
    records = dataset.sessions
    supplied = sum(1 for r in records if r.traded_value_kobo is not None)
    not_supplied = _dates_with(records, lambda r: r.traded_value_kobo is None)
    return {
        "value": Fraction(supplied, len(records)) if records else None,
        "numerator": supplied,
        "sample_size": len(records),
        "window": f"full dataset ({len(records)} sessions)",
        "detail": {
            "supplied_sessions": supplied,
            "total_sessions": len(records),
            "not_supplied_sessions": not_supplied,
            "not_supplied_count": len(not_supplied),
        },
    }


def compute_deals_coverage(dataset: AnalyticalDataset) -> dict[str, Any]:
    records = dataset.sessions
    supplied = sum(1 for r in records if r.deals_count is not None)
    not_supplied = _dates_with(records, lambda r: r.deals_count is None)
    return {
        "value": Fraction(supplied, len(records)) if records else None,
        "numerator": supplied,
        "sample_size": len(records),
        "window": f"full dataset ({len(records)} sessions)",
        "detail": {
            "supplied_sessions": supplied,
            "total_sessions": len(records),
            "not_supplied_sessions": not_supplied,
            "not_supplied_count": len(not_supplied),
        },
    }


def compute_implied_average_price_kobo(dataset: AnalyticalDataset) -> dict[str, Any]:
    records = dataset.sessions
    eligible = [
        r
        for r in records
        if r.traded_value_kobo is not None and r.volume_shares is not None and r.volume_shares > 0
    ]
    value_only = _dates_with(
        records,
        lambda r: r.traded_value_kobo is not None
        and (r.volume_shares is None or r.volume_shares == 0),
    )
    volume_only = _dates_with(
        records,
        lambda r: r.traded_value_kobo is None and r.volume_shares is not None and r.volume_shares > 0,
    )
    numerator = sum(r.traded_value_kobo for r in eligible)
    denominator = sum(r.volume_shares for r in eligible)
    return {
        "value": Fraction(numerator, denominator) if denominator > 0 else None,
        "numerator": numerator,
        "sample_size": len(eligible),
        "window": f"full dataset ({len(records)} sessions, single cross-section)",
        "detail": {
            "numerator_kobo": numerator,
            "denominator_shares": denominator,
            "eligible_sessions": len(eligible),
            "total_sessions": len(records),
            "sessions_supplying_traded_value_only": value_only,
            "sessions_supplying_volume_only": volume_only,
            "basis": (
                "implied average of supplied traded_value_kobo over supplied volume_shares on "
                "the same row; it is not a VWAP benchmark and is never computed from close "
                "prices"
            ),
            "vocabulary": (
                "the single VWAP-like number this platform may produce; docs/contracts.md "
                "section 4 permits VWAP only where the source supplies compatible traded "
                "value and volume"
            ),
        },
    }


def compute_price_freshness_sessions(dataset: AnalyticalDataset) -> dict[str, Any]:
    records = dataset.sessions
    price_runs = equal_price_runs(records)
    per_session: list[dict[str, Any]] = []
    for position, record in enumerate(records):
        if record.close_kobo is None:
            per_session.append(
                {
                    "session": _iso(record.session_date),
                    "position": position,
                    "sessions_since_price_change": None,
                    "note": "no supplied close price; the stale run is broken, never carried forward",
                }
            )
            continue
        distance = None
        for run in price_runs["runs"]:
            if run["start_position"] <= position <= run["end_position"]:
                distance = position - run["start_position"]
                break
        per_session.append(
            {
                "session": _iso(record.session_date),
                "position": position,
                "sessions_since_price_change": distance,
            }
        )
    detail = dict(price_runs)
    detail["per_session_freshness"] = tuple(per_session)
    detail["definition_note"] = (
        "sessions_since_price_change counts sessions back to the first session of the current "
        "unchanged-close run; 0 means this session's close differs from the previous supplied "
        "close (or is the first session)"
    )
    return {
        "value": price_runs["longest_run_sessions"],
        "numerator": price_runs["stale_run_count"],
        "sample_size": price_runs["sessions_with_close"],
        "window": f"full dataset in session order ({len(records)} sessions)",
        "detail": detail,
    }


def compute_flag_census(dataset: AnalyticalDataset) -> dict[str, Any]:
    records = dataset.sessions
    counts: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    flagged = 0
    for record in records:
        flags = tuple(sorted(set(record.quality_flags)))
        rows.append({"session": _iso(record.session_date), "quality_flags": flags})
        if flags:
            flagged += 1
        for flag in flags:
            counts[flag] = counts.get(flag, 0) + 1
    return {
        "value": {flag: counts[flag] for flag in sorted(counts)},
        "numerator": sum(counts.values()),
        "sample_size": len(records),
        "window": f"full dataset ({len(records)} sessions)",
        "detail": {
            "flag_counts": {flag: counts[flag] for flag in sorted(counts)},
            "flag_instances": sum(counts.values()),
            "sessions_with_flags": flagged,
            "sessions_without_flags": len(records) - flagged,
            "total_sessions": len(records),
            "rows": tuple(rows),
            "note": "quality flags are additive and are never removed by any layer",
        },
    }


def compute_corporate_action_annotations(dataset: AnalyticalDataset) -> dict[str, Any]:
    records = dataset.sessions
    annotated = [r for r in records if r.adjustment_factor != 1]
    rows = tuple(
        {
            "session": _iso(record.session_date),
            "adjustment_factor": {
                "num": record.adjustment_factor.numerator,
                "den": record.adjustment_factor.denominator,
            },
            "adjustment_factor_text": fraction_to_str(record.adjustment_factor),
            "close_kobo": record.close_kobo,
            "raw_close_kobo": record.raw_close_kobo,
            "volume_shares": record.volume_shares,
            "traded_value_kobo": record.traded_value_kobo,
            "quality_flags": tuple(sorted(set(record.quality_flags))),
            "source_ref": record.source_ref,
            "snapshot_id": record.snapshot_id,
        }
        for record in annotated
    )
    return {
        "value": len(annotated),
        "numerator": len(annotated),
        "sample_size": len(records),
        "window": f"full dataset ({len(records)} sessions)",
        "detail": {
            "annotated_sessions": len(annotated),
            "annotations": rows,
            "total_sessions": len(records),
        },
    }


# --------------------------------------------------------------------------- #
# Registry (insertion order = report order)
# --------------------------------------------------------------------------- #

MEASURE_REGISTRY: dict[str, MeasureSpec] = {
    "session_coverage": MeasureSpec(
        "session_coverage",
        definition=(
            "Sessions present in the dataset as a fraction of the calendar sessions spanning "
            "the dataset's first and last session dates (inclusive)."
        ),
        denominator="calendar sessions between the first and last dataset session (inclusive)",
        window="dataset date range (first session .. last session)",
        missing_policy=(
            "NULL_WHEN_ABSENT: a calendar session absent from the dataset is reported as a "
            "coverage gap (never forward-filled, never counted as a session)."
        ),
        missing_policy_code=MissingPolicy.NULL_WHEN_ABSENT,
        compute=compute_session_coverage,
    ),
    "zero_volume_run_count": MeasureSpec(
        "zero_volume_run_count",
        definition=(
            "Count of maximal runs of consecutive sessions whose supplied volume is exactly "
            "zero (confirmed no-trade), where a missing session breaks a run instead of "
            "extending it."
        ),
        denominator="sessions with volume_shares == 0 (confirmed no-trade)",
        window="full dataset in session order",
        missing_policy=(
            "BREAK_RUN: a missing (null) volume session never extends or merges into a run; "
            "it breaks the run and is reported separately in missing_sessions."
        ),
        missing_policy_code=MissingPolicy.BREAK_RUN,
        compute=compute_zero_volume_run_count,
    ),
    "zero_volume_run_lengths": MeasureSpec(
        "zero_volume_run_lengths",
        definition=(
            "Length in sessions of each maximal run of consecutive confirmed-zero-volume "
            "sessions, listed in session order."
        ),
        denominator="confirmed-zero-volume sessions, grouped into runs",
        window="full dataset in session order",
        missing_policy=(
            "BREAK_RUN: a missing (null) volume session terminates the run it interrupts and "
            "is reported separately; it is never merged into either neighbouring run."
        ),
        missing_policy_code=MissingPolicy.BREAK_RUN,
        compute=compute_zero_volume_run_lengths,
    ),
    "volume_percentiles": MeasureSpec(
        "volume_percentiles",
        definition=(
            "Exact percentiles p25/p50/p75/p90/p99 of supplied positive session volumes, "
            "computed as fractions with linear interpolation between order statistics."
        ),
        denominator="population size: sessions with volume_shares supplied and greater than zero",
        window="full dataset (single cross-section)",
        missing_policy=(
            "EXCLUDE_AND_COUNT: null volumes and confirmed zero volumes are excluded from the "
            "percentile population and both excluded counts are reported in detail."
        ),
        missing_policy_code=MissingPolicy.EXCLUDE_AND_COUNT,
        compute=compute_volume_percentiles,
    ),
    "rolling_median_volume": MeasureSpec(
        "rolling_median_volume",
        definition=(
            "Median of the 5 session volumes strictly preceding each session (nulls excluded, "
            "confirmed zeros included), taken from liquidity.exact.median_fraction."
        ),
        denominator="non-null volumes inside each trailing window (sample_size per window)",
        window="trailing window W=5 sessions strictly preceding each session",
        missing_policy=(
            "EXCLUDE_AND_COUNT: null volumes are dropped from the window (sample_size shrinks "
            "and nulls_excluded is reported); a window with no non-null volume yields null."
        ),
        missing_policy_code=MissingPolicy.EXCLUDE_AND_COUNT,
        compute=compute_rolling_median_volume,
    ),
    "volume_distribution": MeasureSpec(
        "volume_distribution",
        definition=(
            "Histogram of supplied positive session volumes over fixed 1,000,000-share bin "
            "edges with an unbounded top bin; per-bin counts are exact session counts."
        ),
        denominator="population: sessions with volume_shares supplied and greater than zero",
        window="full dataset (single cross-section)",
        missing_policy=(
            "EXCLUDE_AND_COUNT: null volumes and confirmed zero volumes are reported "
            "separately from the histogram body and are never binned as though they were "
            "observed positive volumes."
        ),
        missing_policy_code=MissingPolicy.EXCLUDE_AND_COUNT,
        compute=compute_volume_distribution,
    ),
    "traded_value_coverage": MeasureSpec(
        "traded_value_coverage",
        definition=(
            "Fraction of dataset sessions that supply traded_value_kobo. The value is never "
            "computed by this platform; it is only counted where the source supplied it."
        ),
        denominator="total sessions in the dataset",
        window="full dataset",
        missing_policy=(
            "NULL_WHEN_ABSENT: a session without a supplied traded value counts as not "
            "supplied and is never treated as a zero traded value."
        ),
        missing_policy_code=MissingPolicy.NULL_WHEN_ABSENT,
        compute=compute_traded_value_coverage,
    ),
    "deals_coverage": MeasureSpec(
        "deals_coverage",
        definition=(
            "Fraction of dataset sessions that supply deals_count (the source trade count). "
            "It is never inferred from volume or from traded value."
        ),
        denominator="total sessions in the dataset",
        window="full dataset",
        missing_policy=(
            "NULL_WHEN_ABSENT: a session without a supplied deals count counts as not "
            "supplied and is never treated as a zero deal count."
        ),
        missing_policy_code=MissingPolicy.NULL_WHEN_ABSENT,
        compute=compute_deals_coverage,
    ),
    "implied_average_price_kobo": MeasureSpec(
        "implied_average_price_kobo",
        definition=(
            "Sum of supplied traded_value_kobo divided by the sum of supplied volume_shares "
            "over rows where BOTH are supplied: an implied average of supplied traded value "
            "over supplied volume, not a VWAP benchmark."
        ),
        denominator=(
            "sum of supplied volume_shares over rows where traded value and volume are both "
            "supplied"
        ),
        window="full dataset (single cross-section)",
        missing_policy=(
            "NULL_WHEN_ABSENT: null unless traded_value_kobo and volume_shares are both "
            "supplied on the same row; rows supplying only one of the two are excluded and "
            "reported by session."
        ),
        missing_policy_code=MissingPolicy.NULL_WHEN_ABSENT,
        compute=compute_implied_average_price_kobo,
    ),
    "price_freshness_sessions": MeasureSpec(
        "price_freshness_sessions",
        definition=(
            "Sessions since the last close-price change for every session with a supplied "
            "close, with runs of an unchanged close price (stale runs) counted and bounded."
        ),
        denominator="sessions with a supplied close_kobo",
        window="full dataset in session order",
        missing_policy=(
            "BREAK_RUN: a session with no supplied close price breaks a stale run and is "
            "reported separately; a missing price is never carried forward as an unchanged one."
        ),
        missing_policy_code=MissingPolicy.BREAK_RUN,
        compute=compute_price_freshness_sessions,
    ),
    "flag_census": MeasureSpec(
        "flag_census",
        definition="Count of dataset sessions carrying each quality flag, plus per-session rows.",
        denominator="flag instances across all dataset sessions (a session can carry several flags)",
        window="full dataset",
        missing_policy=(
            "EXCLUDE_AND_COUNT: flags are additive and never removed; a session with no flag is "
            "counted as a flag-free row rather than dropped."
        ),
        missing_policy_code=MissingPolicy.EXCLUDE_AND_COUNT,
        compute=compute_flag_census,
    ),
    "corporate_action_annotations": MeasureSpec(
        "corporate_action_annotations",
        definition=(
            "Per-session annotations for rows whose adjustment_factor differs from 1, "
            "recording the adjustment basis alongside the adjusted close, the raw close and "
            "the supplied volume and traded value."
        ),
        denominator="dataset rows with adjustment_factor != 1",
        window="full dataset",
        missing_policy=(
            "REQUIRED: annotations are produced only from supplied fields; nothing about a "
            "corporate action is inferred from price or volume behaviour."
        ),
        missing_policy_code=MissingPolicy.REQUIRED,
        compute=compute_corporate_action_annotations,
    ),
}


def measure_ids() -> tuple[str, ...]:
    """Registry order. Also the default order of a full descriptive report."""
    return tuple(MEASURE_REGISTRY)


def build_measure(measure_id: str, dataset: AnalyticalDataset) -> Measure:
    spec = MEASURE_REGISTRY.get(measure_id)
    if spec is None:
        raise ValueError(
            f"unknown measure_id {measure_id!r}; known: {', '.join(MEASURE_REGISTRY)}"
        )
    return spec.measure(dataset)


def known_measure_ids() -> Iterable[str]:
    return tuple(MEASURE_REGISTRY)