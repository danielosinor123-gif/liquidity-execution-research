"""Tests for Layer A (descriptive measures) — docs/blueprint-phase2.md gate 7.

Gate 7 asserts three things and this file asserts each of them directly:

1. every measure has a non-empty definition, denominator, window and
   missing-data policy (checked for the registry *and* for the built report);
2. zero-volume runs break at a missing session and the missing session is
   reported separately;
3. the implied average price is null unless traded value and volume are both
   supplied on the same row.

All expected values below are computed with exact integer / Fraction
arithmetic; no float appears anywhere in this file.
"""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction

import pytest

from liquidity.dataset.models import (
    AnalyticalDataset,
    DatasetManifest,
    SessionRecord,
    compute_dataset_id,
)
from liquidity.descriptive import (
    DEFAULT_ROLLING_WINDOW,
    MEASURE_REGISTRY,
    MissingPolicy,
    describe_dataset,
    rolling_median_volume,
)
from liquidity.exact import median_fraction

# --------------------------------------------------------------------------- #
# Fixture
# --------------------------------------------------------------------------- #

CALENDAR_ID = "ngx-like"
CALENDAR_VERSION = "1.0-ph2-placeholder"
INSTRUMENT = "SYN-NGX-DEMO-001"


def _session_days(count: int, start: date = date(2026, 1, 5)) -> list[date]:
    """Mon-Fri dates from ``start`` (2026-01-05 is a Monday)."""
    days: list[date] = []
    current = start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


def _record(position: int, day: date, volume, value, deals, close, flags, factor=Fraction(1)) -> SessionRecord:
    raw_close = close if factor == 1 else int(round(close * factor))
    return SessionRecord(
        instrument_id=INSTRUMENT,
        session_date=day,
        calendar_id=CALENDAR_ID,
        timezone="Africa/Lagos",
        open_kobo=close,
        high_kobo=close,
        low_kobo=close,
        close_kobo=close,
        raw_close_kobo=raw_close,
        volume_shares=volume,
        deals_count=deals,
        traded_value_kobo=value,
        adjustment_factor=Fraction(factor),
        quality_flags=tuple(flags),
        source_ref=f"synthetic://demo/{day.isoformat()}",
        snapshot_id=f"snap:{position:04d}",
    )


#: The fixture exercises every rule: a missing volume that breaks a zero run, a
#: zero-volume run, a spike, a split row and a stale-price run.
VOLUMES: tuple[int | None, ...] = (1_200_000, None, 0, 0, 300_000, 0, 2_400_000, 1_200_000, None, 0)
VALUES: tuple[int | None, ...] = (
    1_200_000_000,
    None,
    0,
    0,
    300_000_000,
    0,
    2_400_000_000,
    None,
    None,
    0,
)
DEALS: tuple[int | None, ...] = (120, None, 0, 0, 30, None, 240, 120, None, 0)
CLOSES: tuple[int | None, ...] = (1200, 1200, 1200, 1210, 1210, 1320, 1320, 1320, None, 1410)
FLAGS: tuple[tuple[str, ...], ...] = (
    ("ok",),
    ("ok", "missing_row"),
    ("ok", "zero_volume"),
    ("ok", "zero_volume"),
    ("ok",),
    ("ok", "zero_volume"),
    ("ok", "corporate_action_pending"),
    ("ok", "stale_adjustment"),
    ("ok", "missing_row"),
    ("ok", "zero_volume", "corporate_action_pending"),
)
FACTORS = (Fraction(1), Fraction(1), Fraction(1), Fraction(1), Fraction(1), Fraction(1), Fraction(1, 2), Fraction(1, 2), Fraction(1), Fraction(3, 2))


def build_dataset(records: list[SessionRecord] | None = None) -> AnalyticalDataset:
    sessions = tuple(records if records is not None else _default_records())
    manifest = DatasetManifest(
        manifest_version="1.0",
        dataset_id=compute_dataset_id(sessions, CALENDAR_VERSION),
        provider="test-fixture",
        underlying_source="synthetic",
        adapter_id="test-adapter",
        adapter_version="1.0",
        snapshot_ids=tuple(s.snapshot_id for s in sessions),
        calendar_id=CALENDAR_ID,
        calendar_version=CALENDAR_VERSION,
        adjustment_basis="unadjusted",
        units={"money": "kobo", "shares": "shares"},
        licensing_mode="internal_research_only",
        row_count=len(sessions),
        derived_from=(),
    )
    return AnalyticalDataset(
        instrument_id=INSTRUMENT,
        calendar_id=CALENDAR_ID,
        calendar_version=CALENDAR_VERSION,
        sessions=sessions,
        manifest=manifest,
    )


def _default_records() -> list[SessionRecord]:
    days = _session_days(len(VOLUMES))
    return [
        _record(index, days[index], VOLUMES[index], VALUES[index], DEALS[index], CLOSES[index], FLAGS[index], FACTORS[index])
        for index in range(len(VOLUMES))
    ]


# --------------------------------------------------------------------------- #
# Registry prose (gate 7, item 1)
# --------------------------------------------------------------------------- #

EXPECTED_MEASURES = (
    "session_coverage",
    "zero_volume_run_count",
    "zero_volume_run_lengths",
    "volume_percentiles",
    "rolling_median_volume",
    "volume_distribution",
    "traded_value_coverage",
    "deals_coverage",
    "implied_average_price_kobo",
    "price_freshness_sessions",
    "flag_census",
    "corporate_action_annotations",
)


class TestRegistryProse:
    def test_registry_contains_every_measure(self):
        assert tuple(MEASURE_REGISTRY) == EXPECTED_MEASURES

    @pytest.mark.parametrize("measure_id", EXPECTED_MEASURES)
    def test_registry_spec_has_non_empty_prose(self, measure_id):
        spec = MEASURE_REGISTRY[measure_id]
        assert spec.measure_id == measure_id
        for attribute in ("definition", "denominator", "window", "missing_policy"):
            text = getattr(spec, attribute)
            assert isinstance(text, str) and text.strip(), f"{measure_id}.{attribute} is empty"
        assert isinstance(spec.missing_policy_code, MissingPolicy)

    def test_every_built_measure_has_non_empty_prose(self):
        report = describe_dataset(build_dataset())
        assert report.measure_ids == EXPECTED_MEASURES
        for measure in report.measures:
            for attribute in ("definition", "denominator", "window", "missing_policy"):
                text = getattr(measure, attribute)
                assert isinstance(text, str) and text.strip(), (
                    f"{measure.measure_id}.{attribute} is empty"
                )
            assert isinstance(measure.missing_policy_code, MissingPolicy)

    def test_measure_rejects_missing_prose(self):
        with pytest.raises(ValueError):
            dataclass_measure(window="")


def dataclass_measure(**overrides) -> object:
    from liquidity.descriptive.models import Measure

    fields = {
        "measure_id": "x",
        "definition": "d",
        "denominator": "den",
        "window": "w",
        "missing_policy": "m",
    }
    fields.update(overrides)
    return Measure(**fields)


class TestDescribeEntry:
    def test_report_dataset_id_matches_manifest(self):
        dataset = build_dataset()
        report = describe_dataset(dataset)
        assert report.dataset_id == dataset.manifest.dataset_id

    def test_subset_is_computed_in_requested_order(self):
        dataset = build_dataset()
        report = describe_dataset(
            dataset, ["deals_coverage", "flag_census", "deals_coverage"]
        )
        assert report.measure_ids == ("deals_coverage", "flag_census")

    def test_unknown_measure_id_raises(self):
        with pytest.raises(ValueError):
            describe_dataset(build_dataset(), ["not_a_measure"])

    def test_measures_reject_floats(self):
        with pytest.raises(TypeError):
            dataclass_measure(value=1.5)
        with pytest.raises(TypeError):
            dataclass_measure(detail={"count": 0.25})


# --------------------------------------------------------------------------- #
# session_coverage
# --------------------------------------------------------------------------- #


class TestSessionCoverage:
    def test_full_coverage_over_calendar_range(self):
        report = describe_dataset(build_dataset())
        measure = report.measure("session_coverage")
        assert measure.value == Fraction(1)
        assert measure.numerator == 10
        assert measure.detail["coverage_gap_count"] == 0
        assert measure.detail["sessions_present"] == 10

    def test_coverage_gap_is_reported_not_filled(self):
        records = _default_records()
        dropped = records.pop(5)  # a mid-run Wednesday
        report = describe_dataset(build_dataset(records))
        measure = report.measure("session_coverage")
        assert measure.value == Fraction(9, 10)
        assert measure.detail["coverage_gap_sessions"] == (dropped.session_date.isoformat(),)
        assert measure.detail["coverage_gap_count"] == 1

    def test_coverage_denominator_matches_calendar_or_mon_fri(self):
        """Denominator = calendar sessions between first and last dataset date.

        ``liquidity.validation.calendar.NGXLikeCalendar`` is the injected
        calendar; when it is importable the measure must agree with it. The
        local Mon-Fri count below is the documented fallback for runs where the
        calendar module is unavailable (docs/blueprint-phase2.md, validation/).
        """
        dataset = build_dataset()
        report = describe_dataset(dataset)
        measure = report.measure("session_coverage")
        start, end = dataset.date_range
        expected_mon_fri = sum(
            1 for offset in range((end - start).days + 1)
            if (start + timedelta(days=offset)).weekday() < 5
        )
        try:
            from liquidity.validation.calendar import NGXLikeCalendar
        except Exception:
            expected_calendar = expected_mon_fri
        else:
            expected_calendar = len(NGXLikeCalendar().sessions_between(start, end))
        assert measure.detail["calendar_sessions"] == expected_calendar
        assert measure.detail["calendar_sessions"] == expected_mon_fri


# --------------------------------------------------------------------------- #
# zero-volume runs (gate 7, item 2)
# --------------------------------------------------------------------------- #


class TestZeroVolumeRuns:
    def test_runs_break_at_missing_session(self):
        report = describe_dataset(build_dataset())
        runs = report.measure("zero_volume_run_count")
        lengths = report.measure("zero_volume_run_lengths")
        # positions 2-3 (len 2), 5 (len 1), 9 (len 1); the missing sessions at
        # positions 1 and 8 break their runs instead of extending them.
        assert runs.value == 3
        assert lengths.value == (2, 1, 1)
        assert runs.detail["run_lengths"] == (2, 1, 1)
        assert runs.detail["confirmed_zero_sessions"] == 4

    def test_missing_sessions_reported_separately(self):
        report = describe_dataset(build_dataset())
        runs = report.measure("zero_volume_run_count")
        missing = runs.detail["missing_sessions"]
        assert len(missing) == 2
        assert all(entry["breaks_run"] for entry in missing)
        assert [entry["session"] for entry in missing] == [
            _session_days(10)[1].isoformat(),
            _session_days(10)[8].isoformat(),
        ]
        # the missing sessions are never counted as no-trade sessions
        assert runs.detail["confirmed_zero_sessions"] == 4
        assert sum(runs.detail["run_lengths"]) == 4

    def test_zero_volume_is_never_conflated_with_missing(self):
        report = describe_dataset(build_dataset())
        percentiles = report.measure("volume_percentiles")
        assert percentiles.detail["excluded_missing_sessions"] == 2
        assert percentiles.detail["excluded_zero_volume_sessions"] == 4

    def test_missing_session_between_two_zero_runs_is_not_merged(self):
        days = _session_days(4)
        records = [
            _record(0, days[0], 0, 0, 0, 100, ("ok", "zero_volume")),
            _record(1, days[1], None, None, None, 100, ("ok", "missing_row")),
            _record(2, days[2], 0, 0, 0, 100, ("ok", "zero_volume")),
            _record(3, days[3], 0, 0, 0, 100, ("ok", "zero_volume")),
        ]
        report = describe_dataset(build_dataset(records))
        assert report.measure("zero_volume_run_count").value == 2
        assert report.measure("zero_volume_run_lengths").value == (1, 2)
        assert report.measure("zero_volume_run_count").detail["missing_session_count"] == 1


# --------------------------------------------------------------------------- #
# volume percentiles / distribution
# --------------------------------------------------------------------------- #


class TestVolumePercentiles:
    def test_percentiles_are_exact_fractions(self):
        report = describe_dataset(build_dataset())
        measure = report.measure("volume_percentiles")
        # population = supplied AND > 0: [300_000, 1_200_000, 1_200_000, 2_400_000]
        percentiles = measure.detail["percentiles"]
        assert percentiles["p25"] == Fraction(975_000)
        assert percentiles["p50"] == Fraction(1_200_000)
        assert percentiles["p75"] == Fraction(1_500_000)
        assert percentiles["p90"] == Fraction(2_040_000)
        assert percentiles["p99"] == Fraction(2_364_000)
        assert measure.value == Fraction(1_200_000)
        for level in ("p25", "p50", "p75", "p90", "p99"):
            assert isinstance(percentiles[level], Fraction)

    def test_population_and_excluded_counts(self):
        report = describe_dataset(build_dataset())
        measure = report.measure("volume_percentiles")
        assert measure.sample_size == 4
        assert measure.detail["population_size"] == 4
        assert measure.detail["excluded_missing_sessions"] == 2
        assert measure.detail["excluded_zero_volume_sessions"] == 4
        assert measure.detail["total_sessions"] == 10
        assert measure.detail["min_shares"] == 300_000
        assert measure.detail["max_shares"] == 2_400_000

    def test_empty_population_is_null_not_zero(self):
        days = _session_days(3)
        records = [
            _record(0, days[0], None, None, None, 100, ("ok", "missing_row")),
            _record(1, days[1], 0, 0, 0, 100, ("ok", "zero_volume")),
            _record(2, days[2], None, None, None, 100, ("ok", "missing_row")),
        ]
        report = describe_dataset(build_dataset(records))
        assert report.measure("volume_percentiles").value is None
        assert report.measure("volume_percentiles").sample_size == 0


class TestVolumeDistribution:
    def test_bins_exclude_nulls_and_zeros(self):
        report = describe_dataset(build_dataset())
        measure = report.measure("volume_distribution")
        assert measure.detail["bin_width_shares"] == 1_000_000
        assert measure.detail["binned_sessions"] == 4
        assert sum(measure.detail["counts"]) == 4
        assert measure.detail["excluded_missing_sessions"] == 2
        assert measure.detail["excluded_zero_volume_sessions"] == 4
        # population = [1.2M, 300k, 2.4M, 1.2M]; edges 0, 1M, 2M + unbounded top
        assert measure.detail["edges_shares"] == (0, 1_000_000, 2_000_000)
        assert measure.detail["counts"] == (1, 2, 1)

    def test_top_bin_is_unbounded(self):
        report = describe_dataset(build_dataset())
        measure = report.measure("volume_distribution")
        top = measure.detail["bins"][-1]
        assert top["lower_edge_shares"] == 2_000_000
        assert top["upper_edge_shares"] is None
        assert top["upper_edge_label"] == "+inf"
        assert top["count"] == 1  # the 2.4M spike lands above the last finite edge


# --------------------------------------------------------------------------- #
# rolling median
# --------------------------------------------------------------------------- #


class TestRollingMedianVolume:
    def test_window_is_strictly_preceding(self):
        points = rolling_median_volume(VOLUMES, window=DEFAULT_ROLLING_WINDOW)
        # positions 0..4 have no full strictly-preceding window
        assert all(point.median_shares is None for point in points[:DEFAULT_ROLLING_WINDOW])
        # position 5: window = positions 0..4 = [1_200_000, None, 0, 0, 300_000]
        first = points[5]
        assert first.sample_size == 4
        assert first.nulls_excluded == 1
        assert first.zero_volume_sessions == 2
        assert first.median_shares == median_fraction([1_200_000, 0, 0, 300_000])
        assert first.median_shares == Fraction(150_000)

    def test_nulls_excluded_zeros_included(self):
        report = describe_dataset(build_dataset())
        measure = report.measure("rolling_median_volume")
        # the last point is position 9; its strictly preceding window is
        # positions 4..8 = [300_000, 0, 2_400_000, 1_200_000, None]
        assert measure.value == Fraction(750_000)
        assert measure.sample_size == 4
        series = measure.detail["series"]
        assert series[-1]["position"] == 9
        assert series[-1]["nulls_excluded"] == 1
        assert series[-1]["zero_volume_sessions"] == 1
        assert measure.detail["median_source"] == "liquidity.exact.median_fraction"
        assert measure.detail["window_sessions"] == 5

    def test_median_is_exact_not_float(self):
        volumes = (7, 1, 3, None, 5, 9)
        points = rolling_median_volume(volumes, window=3)
        # position 3 window = positions 0..2
        assert points[3].median_shares == median_fraction([7, 1, 3])
        # position 4 window = positions 1..3, where the None is dropped
        assert points[4].median_shares == median_fraction([1, 3])
        assert points[4].sample_size == 2
        assert points[4].nulls_excluded == 1
        # position 5 window = positions 2..4
        assert points[5].median_shares == median_fraction([3, 5])
        for point in points:
            assert point.median_shares is None or isinstance(point.median_shares, Fraction)

    def test_include_current_window_variant(self):
        volumes = (7, 1, 3, 5)
        points = rolling_median_volume(volumes, window=3, include_current=True)
        assert points[0].median_shares is None
        assert points[1].median_shares is None
        assert points[2].median_shares == median_fraction([7, 1, 3])
        assert points[3].median_shares == median_fraction([1, 3, 5])

    def test_invalid_window_raises(self):
        with pytest.raises(ValueError):
            rolling_median_volume(VOLUMES, window=0)
        with pytest.raises(TypeError):
            rolling_median_volume([1.5, 2.5], window=2)


# --------------------------------------------------------------------------- #
# coverage measures
# --------------------------------------------------------------------------- #


class TestCoverageMeasures:
    def test_traded_value_coverage_counts_supplied_only(self):
        report = describe_dataset(build_dataset())
        measure = report.measure("traded_value_coverage")
        assert measure.value == Fraction(7, 10)
        assert measure.numerator == 7
        assert measure.detail["not_supplied_count"] == 3

    def test_deals_coverage_counts_supplied_only(self):
        report = describe_dataset(build_dataset())
        measure = report.measure("deals_coverage")
        # rows 1, 5, 8 do not supply a deals count
        assert measure.value == Fraction(7, 10)
        assert measure.numerator == 7
        assert measure.detail["not_supplied_count"] == 3
        assert measure.detail["not_supplied_sessions"] == (
            _session_days(10)[1].isoformat(),
            _session_days(10)[5].isoformat(),
            _session_days(10)[8].isoformat(),
        )


class TestImpliedAveragePrice:
    def test_implied_average_uses_only_rows_with_both_fields(self):
        report = describe_dataset(build_dataset())
        measure = report.measure("implied_average_price_kobo")
        # eligible rows: 0, 4, 6 -> 3.9e9 kobo over 3.9e6 shares
        assert measure.value == Fraction(1_000)
        assert measure.numerator == 3_900_000_000
        assert measure.detail["denominator_shares"] == 3_900_000
        assert measure.sample_size == 3
        assert measure.detail["sessions_supplying_traded_value_only"] == (
            _session_days(10)[2].isoformat(),
            _session_days(10)[3].isoformat(),
            _session_days(10)[5].isoformat(),
            _session_days(10)[9].isoformat(),
        )
        assert measure.detail["sessions_supplying_volume_only"] == (_session_days(10)[7].isoformat(),)

    def test_null_when_traded_value_never_supplied(self):
        days = _session_days(3)
        records = [
            _record(0, days[0], 100, None, None, 100, ("ok",)),
            _record(1, days[1], 200, None, None, 100, ("ok",)),
            _record(2, days[2], 300, None, None, 100, ("ok",)),
        ]
        report = describe_dataset(build_dataset(records))
        measure = report.measure("implied_average_price_kobo")
        assert measure.value is None
        assert measure.numerator == 0
        assert measure.detail["denominator_shares"] == 0
        # "not a VWAP benchmark" is stated, not implied
        assert "not a VWAP benchmark" in measure.definition

    def test_null_when_volume_never_supplied(self):
        days = _session_days(2)
        records = [
            _record(0, days[0], None, 500, 5, 100, ("ok", "missing_row")),
            _record(1, days[1], None, 700, 5, 100, ("ok", "missing_row")),
        ]
        report = describe_dataset(build_dataset(records))
        assert report.measure("implied_average_price_kobo").value is None

    def test_zero_volume_with_traded_value_is_excluded(self):
        """A supplied value with a zero volume has no denominator; it is excluded."""
        days = _session_days(2)
        records = [
            _record(0, days[0], 0, 10_000, 0, 100, ("ok", "zero_volume")),
            _record(1, days[1], None, None, None, None, ("ok", "missing_row")),
        ]
        report = describe_dataset(build_dataset(records))
        measure = report.measure("implied_average_price_kobo")
        assert measure.value is None
        assert measure.detail["sessions_supplying_traded_value_only"] == (
            days[0].isoformat(),
        )


# --------------------------------------------------------------------------- #
# price freshness
# --------------------------------------------------------------------------- #


class TestPriceFreshness:
    def test_stale_runs_counted_and_bounded(self):
        report = describe_dataset(build_dataset())
        measure = report.measure("price_freshness_sessions")
        # closes: 1200 x3, 1210 x2, 1320 x3, None, 1410 x1
        assert measure.detail["run_count"] == 4
        assert measure.detail["stale_run_count"] == 3
        assert measure.detail["longest_run_sessions"] == 3
        assert measure.value == 3
        assert measure.sample_size == 9
        assert measure.detail["sessions_without_close_count"] == 1

    def test_missing_price_breaks_a_run(self):
        days = _session_days(4)
        records = [
            _record(0, days[0], 10, None, None, 100, ("ok",)),
            _record(1, days[1], 10, None, None, 100, ("ok",)),
            _record(2, days[2], 10, None, None, None, ("ok",)),
            _record(3, days[3], 10, None, None, 100, ("ok",)),
        ]
        report = describe_dataset(build_dataset(records))
        measure = report.measure("price_freshness_sessions")
        # the withheld price breaks the 100-run; it is never carried forward
        assert measure.detail["run_lengths"] == (2, 1)
        assert measure.detail["sessions_without_close_count"] == 1
        freshness = {
            entry["session"]: entry["sessions_since_price_change"]
            for entry in measure.detail["per_session_freshness"]
        }
        assert freshness[days[0].isoformat()] == 0
        assert freshness[days[1].isoformat()] == 1
        assert freshness[days[2].isoformat()] is None
        assert freshness[days[3].isoformat()] == 0


# --------------------------------------------------------------------------- #
# flags and corporate actions
# --------------------------------------------------------------------------- #


class TestFlagCensus:
    def test_counts_per_flag(self):
        report = describe_dataset(build_dataset())
        measure = report.measure("flag_census")
        counts = measure.detail["flag_counts"]
        assert counts == {
            "ok": 10,
            "zero_volume": 4,
            "missing_row": 2,
            "corporate_action_pending": 2,
            "stale_adjustment": 1,
        }
        assert measure.value == counts
        assert measure.detail["sessions_with_flags"] == 10
        assert measure.detail["total_sessions"] == 10


class TestCorporateActionAnnotations:
    def test_annotations_only_for_adjustment_factor_not_one(self):
        report = describe_dataset(build_dataset())
        measure = report.measure("corporate_action_annotations")
        # rows 6 and 7 carry factor 1/2, row 9 carries 3/2
        assert measure.value == 3
        annotations = measure.detail["annotations"]
        assert len(annotations) == 3
        annotated = {(a["session"], a["adjustment_factor_text"]) for a in annotations}
        assert annotated == {
            (_session_days(10)[6].isoformat(), "1/2"),
            (_session_days(10)[7].isoformat(), "1/2"),
            (_session_days(10)[9].isoformat(), "3/2"),
        }
        assert all(a["close_kobo"] is not None for a in annotations)

    def test_unadjusted_rows_are_not_annotated(self):
        days = _session_days(2)
        records = [
            _record(0, days[0], 100, 100_000, 1, 100, ("ok",)),
            _record(1, days[1], 100, 100_000, 1, 100, ("ok",)),
        ]
        report = describe_dataset(build_dataset(records))
        measure = report.measure("corporate_action_annotations")
        assert measure.value == 0
        assert measure.detail["annotations"] == ()


# --------------------------------------------------------------------------- #
# Degenerate input
# --------------------------------------------------------------------------- #


class TestEmptyDataset:
    def test_empty_dataset_yields_nulls_not_zeros(self):
        report = describe_dataset(build_dataset([]))
        assert len(report.measures) == len(EXPECTED_MEASURES)
        for measure in report.measures:
            if measure.measure_id in {
                "session_coverage",
                "volume_percentiles",
                "rolling_median_volume",
                "volume_distribution",
                "traded_value_coverage",
                "deals_coverage",
                "implied_average_price_kobo",
                "price_freshness_sessions",
            }:
                assert measure.value is None, measure.measure_id