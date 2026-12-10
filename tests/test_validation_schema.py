"""Schema, units, duplicates, gaps, contradictions: the hard data rules.

Fixtures are hand-built canonical rows. When ``liquidity.adapters.base`` exists
its ``CanonicalRow`` is used; otherwise a local stub with identical fields (the
blueprint dataclass) stands in, because validation duck-types its input.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from fractions import Fraction

import pytest

from liquidity.validation import (
    EXCLUSION_POLICIES,
    EXCLUSION_REASON_CODES,
    NGXLikeCalendar,
    Severity,
    ValidationOptions,
    ValidationReport,
    detect_unit_conflict,
    validate,
)

INSTRUMENT = "SYN-NGX-DEMO-001"


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class StubCanonicalRow:
    """The blueprint CanonicalRow plus the optional fields a real adapter adds."""

    instrument_id: str
    session_date: date
    open_kobo: int | None
    high_kobo: int | None
    low_kobo: int | None
    close_kobo: int | None
    volume_shares: int | None
    deals_count: int | None
    traded_value_kobo: int | None
    original_instrument_id: str = ""
    adjustment_factor: Fraction | None = None
    raw_close_kobo: int | None = None
    quality_flags: tuple[str, ...] = ()
    source_ref: str = ""


def row_class():
    try:
        from liquidity.adapters.base import CanonicalRow  # type: ignore
    except Exception:
        return StubCanonicalRow
    return CanonicalRow


def make_row(
    session_date: date,
    *,
    instrument_id: str = INSTRUMENT,
    close_kobo: int | None = 1200,
    volume_shares: int | None = 1_800_000,
    deals_count: int | None = 50,
    traded_value_kobo: int | None = None,
    open_kobo: int | None = 1190,
    high_kobo: int | None = 1210,
    low_kobo: int | None = 1180,
    **extra,
):
    cls = row_class()
    if traded_value_kobo is None and volume_shares and volume_shares > 0 and close_kobo:
        traded_value_kobo = volume_shares * close_kobo
    kwargs = dict(
        instrument_id=instrument_id,
        session_date=session_date,
        open_kobo=open_kobo,
        high_kobo=high_kobo,
        low_kobo=low_kobo,
        close_kobo=close_kobo,
        volume_shares=volume_shares,
        deals_count=deals_count,
        traded_value_kobo=traded_value_kobo,
        original_instrument_id="",
    )
    kwargs.update(extra)
    try:
        return cls(**kwargs)
    except TypeError:
        return StubCanonicalRow(**kwargs)


def weekdays(start: date, count: int) -> list[date]:
    out: list[date] = []
    day = start
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day = date.fromordinal(day.toordinal() + 1)
    return out


def clean_series(count: int = 5, start: date = date(2026, 1, 5)) -> list:
    return [make_row(day) for day in weekdays(start, count)]


def rejections(report: ValidationReport):
    return [i for i in report.issues if i.severity is Severity.REJECTION]


def options(**kwargs) -> ValidationOptions:
    kwargs.setdefault("as_of_date", date(2026, 12, 31))
    return ValidationOptions(**kwargs)


# --------------------------------------------------------------------------- #
# the clean path
# --------------------------------------------------------------------------- #
class TestCleanSeries:
    def test_clean_series_passes(self):
        rows = clean_series(5)
        report = validate(rows, NGXLikeCalendar(), options())

        assert report.ok
        assert report.blocking() == ()
        assert report.rejections() == ()
        assert report.exclusions == ()
        assert report.row_count == len(rows)

    def test_rows_are_session_records_with_flags_and_lineage(self):
        rows = clean_series(3)
        report = validate(rows, NGXLikeCalendar(), options())

        assert [r.session_date for r in report.rows] == [r.session_date for r in rows]
        first = report.rows[0]
        assert first.instrument_id == INSTRUMENT
        assert first.calendar_id == "ngx-like"
        assert first.timezone == "Africa/Lagos"
        assert first.close_kobo == 1200
        assert first.adjustment_factor == Fraction(1)
        assert "ok" in first.quality_flags
        from liquidity.dataset.models import SessionRecord

        assert isinstance(first, SessionRecord)

    def test_no_float_ever_reaches_a_session_record(self):
        rows = clean_series(4)
        report = validate(rows, NGXLikeCalendar(), options())
        for record in report.rows:
            for name in (
                "open_kobo",
                "high_kobo",
                "low_kobo",
                "close_kobo",
                "raw_close_kobo",
                "volume_shares",
                "deals_count",
                "traded_value_kobo",
            ):
                value = getattr(record, name)
                assert value is None or isinstance(value, int), (name, value)


# --------------------------------------------------------------------------- #
# dtypes: floats are rejected, never truncated
# --------------------------------------------------------------------------- #
class TestFloatRejection:
    def test_float_money_is_rejected_not_truncated(self):
        rows = clean_series(3)
        rows[1] = make_row(rows[1].session_date, close_kobo=1200.5, traded_value_kobo=2_160_000_000)
        report = validate(rows, NGXLikeCalendar(), options())

        found = rejections(report)
        assert len(found) == 1
        issue = found[0]
        assert issue.field == "close_kobo"
        assert issue.session_date == rows[1].session_date
        assert "1200.5" in issue.detail
        assert "truncat" in issue.detail

        # not truncated: the quarantined row keeps neither the floor nor the
        # rounded value, and its neighbours are untouched
        record = next(r for r in report.rows if r.session_date == rows[1].session_date)
        assert record.close_kobo is None
        assert report.rows[0].close_kobo == 1200
        assert report.rows[2].close_kobo == 1200
        # the value is quarantined and the row kept, flagged, ledgered
        assert "unit_conflict" in record.quality_flags
        exclusion = report.exclusions[0]
        assert exclusion.reason_code == "unit_conflict"
        assert exclusion.policy == "quarantine_value"
        assert exclusion.session_date == rows[1].session_date

    def test_float_volume_is_rejected(self):
        rows = clean_series(3)
        rows[2] = make_row(rows[2].session_date, volume_shares=1_800_000.0, traded_value_kobo=None)
        report = validate(rows, NGXLikeCalendar(), options())

        found = [i for i in rejections(report) if i.field == "volume_shares"]
        assert len(found) == 1
        assert "1.8e+06" not in found[0].detail  # exact text is kept, not re-floated
        record = next(r for r in report.rows if r.session_date == rows[2].session_date)
        assert record.volume_shares is None
        assert "unit_conflict" in record.quality_flags

    def test_float_traded_value_is_rejected(self):
        rows = clean_series(2)
        rows[0] = make_row(rows[0].session_date, traded_value_kobo=float(1_800_000 * 1200))
        report = validate(rows, NGXLikeCalendar(), options())

        found = [i for i in rejections(report) if i.field == "traded_value_kobo"]
        assert len(found) == 1
        record = report.rows[0]
        assert record.traded_value_kobo is None

    def test_drop_row_treatment_removes_the_row(self):
        rows = clean_series(3)
        rows[1] = make_row(
            rows[1].session_date, close_kobo=1200.5, traded_value_kobo=2_160_000_000
        )
        report = validate(
            rows, NGXLikeCalendar(), options(unit_conflict_treatment="drop_row")
        )
        assert len(rejections(report)) == 1
        assert report.row_count == 2
        assert report.exclusions[0].policy == "drop_row"


# --------------------------------------------------------------------------- #
# duplicates
# --------------------------------------------------------------------------- #
class TestDuplicateSessions:
    def test_duplicate_session_rejected_with_both_source_refs(self):
        day = weekdays(date(2026, 1, 5), 1)[0]
        first = make_row(day, source_ref="synthetic://demo/1")
        second = make_row(day, source_ref="synthetic://demo/1:again")
        report = validate([first, second], NGXLikeCalendar(), options())

        found = [i for i in rejections(report) if i.code == "duplicate_session"]
        assert len(found) == 1
        detail = found[0].detail
        assert "synthetic://demo/1" in detail
        assert "synthetic://demo/1:again" in detail
        assert "duplicate session" in detail

        assert report.row_count == 1
        exclusion = report.exclusions[0]
        assert exclusion.reason_code == "duplicate_session"
        assert exclusion.policy == "drop_row"
        assert exclusion.session_date == day

    def test_duplicate_rejection_names_positions_when_source_refs_absent(self):
        day = weekdays(date(2026, 1, 5), 1)[0]
        report = validate([make_row(day), make_row(day)], NGXLikeCalendar(), options())
        assert len(rejections(report)) == 1
        assert "<row 0>" in report.issues[0].detail
        assert "<row 1>" in report.issues[0].detail

    def test_triple_duplicate_records_every_occurrence(self):
        day = weekdays(date(2026, 1, 5), 1)[0]
        rows = [make_row(day, source_ref=f"ref:{n}") for n in range(3)]
        report = validate(rows, NGXLikeCalendar(), options())
        assert report.row_count == 1
        assert len([i for i in rejections(report) if i.code == "duplicate_session"]) == 2


# --------------------------------------------------------------------------- #
# calendar gaps: recorded, never filled
# --------------------------------------------------------------------------- #
class TestCalendarGaps:
    def test_gap_recorded_and_never_filled(self):
        monday, tuesday, wednesday, thursday, friday = weekdays(date(2026, 1, 5), 5)
        rows = [make_row(monday), make_row(tuesday), make_row(thursday), make_row(friday)]
        report = validate(rows, NGXLikeCalendar(), options())

        gaps = report.gaps()
        assert len(gaps) == 1
        assert gaps[0].severity is Severity.WARNING
        assert wednesday.isoformat() in gaps[0].detail
        assert "no synthetic row" in gaps[0].detail

        # no synthetic row was created: the row count is unchanged
        assert report.row_count == len(rows)
        assert [r.session_date for r in report.rows] == [monday, tuesday, thursday, friday]
        # and nothing was forward-filled: the session after the gap keeps its own volume
        assert report.rows[2].volume_shares == 1_800_000

    def test_gap_is_not_a_rejection(self):
        monday, _, wednesday = weekdays(date(2026, 1, 5), 3)
        report = validate([make_row(monday), make_row(wednesday)], NGXLikeCalendar(), options())
        assert report.ok
        assert report.gaps()

    def test_gap_creates_no_zero_volume_row(self):
        monday, _, wednesday = weekdays(date(2026, 1, 5), 3)
        report = validate([make_row(monday), make_row(wednesday)], NGXLikeCalendar(), options())
        assert all(r.volume_shares != 0 for r in report.rows)
        assert all(r.volume_shares is not None for r in report.rows)

    def test_no_gap_when_every_session_present(self):
        rows = clean_series(5)
        report = validate(rows, NGXLikeCalendar(), options())
        assert report.gaps() == ()


# --------------------------------------------------------------------------- #
# missing volume is not a no-trade day
# --------------------------------------------------------------------------- #
class TestMissingVersusZero:
    def test_null_volume_row_is_kept_flagged_and_never_zeroed(self):
        rows = clean_series(4)
        rows[2] = make_row(
            rows[2].session_date, volume_shares=None, deals_count=None, traded_value_kobo=None
        )
        report = validate(rows, NGXLikeCalendar(), options())

        record = next(r for r in report.rows if r.session_date == rows[2].session_date)
        assert record.volume_shares is None
        assert "missing_row" in record.quality_flags
        assert "zero_volume" not in record.quality_flags
        assert report.row_count == 4
        assert report.ok  # a missing row is a data fact, not a rejection

    def test_zero_volume_row_is_flagged_zero(self):
        rows = clean_series(3)
        rows[1] = make_row(rows[1].session_date, volume_shares=0, traded_value_kobo=0)
        report = validate(rows, NGXLikeCalendar(), options())

        record = next(r for r in report.rows if r.session_date == rows[1].session_date)
        assert record.volume_shares == 0
        assert "zero_volume" in record.quality_flags
        assert "missing_row" not in record.quality_flags

    def test_missing_volume_with_deals_is_suppressed_not_missing(self):
        rows = clean_series(2)
        rows[1] = make_row(rows[1].session_date, volume_shares=None, deals_count=12, traded_value_kobo=None)
        report = validate(rows, NGXLikeCalendar(), options())
        record = report.rows[1]
        assert record.volume_shares is None
        assert "volume_suppressed" in record.quality_flags
        assert "missing_row" not in record.quality_flags

    def test_volume_is_never_forward_filled(self):
        days = weekdays(date(2026, 1, 5), 4)
        rows = [
            make_row(days[0], volume_shares=1_000_000, traded_value_kobo=1_000_000 * 1200),
            make_row(days[1], volume_shares=None, deals_count=None, traded_value_kobo=None),
            make_row(days[2], volume_shares=None, deals_count=None, traded_value_kobo=None),
            make_row(days[3], volume_shares=500_000, traded_value_kobo=500_000 * 1200),
        ]
        report = validate(rows, NGXLikeCalendar(), options())
        volumes = [r.volume_shares for r in report.rows]
        assert volumes == [1_000_000, None, None, 500_000]

    def test_adapter_flags_survive_validation(self):
        rows = clean_series(2)
        rows[0] = make_row(rows[0].session_date, quality_flags=("suspended_session",))
        rows[1] = make_row(rows[1].session_date, quality_flags=("zero_volume",), volume_shares=0)
        report = validate(rows, NGXLikeCalendar(), options())
        assert "suspended_session" in report.rows[0].quality_flags
        assert "zero_volume" in report.rows[1].quality_flags

    def test_flag_volume_mismatch_is_reported(self):
        rows = clean_series(1)
        rows[0] = make_row(
            rows[0].session_date,
            volume_shares=None,
            deals_count=None,
            traded_value_kobo=None,
            quality_flags=("zero_volume",),
        )
        report = validate(rows, NGXLikeCalendar(), options())
        codes = [i.code for i in report.issues]
        assert "flag_volume_mismatch" in codes
        # the false no-trade claim does not survive: a missing row is not a zero
        assert "missing_row" in report.rows[0].quality_flags
        assert "zero_volume" not in report.rows[0].quality_flags


# --------------------------------------------------------------------------- #
# future sessions
# --------------------------------------------------------------------------- #
class TestFutureSessions:
    def test_future_session_rejected_against_declared_as_of(self):
        past = make_row(date(2026, 1, 5))
        future = make_row(date(2026, 2, 2))
        report = validate([past, future], NGXLikeCalendar(), options(as_of_date=date(2026, 1, 31)))

        found = [i for i in rejections(report) if i.code == "future_session"]
        assert len(found) == 1
        assert found[0].field == "session_date"
        assert found[0].session_date == date(2026, 2, 2)
        assert "2026-01-31" in found[0].detail
        assert report.row_count == 1
        assert report.exclusions[0].reason_code == "contradiction"

    def test_future_session_rejected_against_today_by_default(self):
        report = validate(
            [make_row(date(2099, 1, 5))],
            NGXLikeCalendar(),
            ValidationOptions(),
        )
        assert len(rejections(report)) == 1
        assert report.row_count == 0

    def test_session_on_the_as_of_boundary_is_allowed(self):
        report = validate(
            [make_row(date(2026, 1, 30))],
            NGXLikeCalendar(),
            options(as_of_date=date(2026, 1, 30)),
        )
        assert report.ok
        assert report.row_count == 1


# --------------------------------------------------------------------------- #
# contradictions
# --------------------------------------------------------------------------- #
class TestContradictions:
    def test_high_below_low_is_rejected(self):
        rows = clean_series(3)
        rows[1] = make_row(rows[1].session_date, high_kobo=100, low_kobo=200)
        report = validate(rows, NGXLikeCalendar(), options())

        found = [i for i in rejections(report) if i.code == "high_below_low"]
        assert len(found) == 1
        assert found[0].field == "high_kobo"
        assert "high_kobo=100" in found[0].detail
        assert "low_kobo=200" in found[0].detail
        exclusion = report.exclusions[0]
        assert exclusion.reason_code == "contradiction"
        assert exclusion.policy == "drop_row"
        assert report.row_count == 2

    def test_negative_price_is_rejected(self):
        rows = clean_series(2)
        rows[0] = make_row(
            rows[0].session_date, close_kobo=-1200, traded_value_kobo=-2_160_000_000
        )
        report = validate(rows, NGXLikeCalendar(), options())

        found = [i for i in rejections(report) if i.code == "negative_value"]
        assert len(found) == 2  # close_kobo and its traded_value_kobo are both negative
        assert found[0].field == "close_kobo"
        assert "-1200" in found[0].detail
        assert report.row_count == 1

    def test_negative_volume_is_rejected(self):
        rows = clean_series(2)
        rows[1] = make_row(rows[1].session_date, volume_shares=-5, traded_value_kobo=-6000)
        report = validate(rows, NGXLikeCalendar(), options())
        found = [i for i in rejections(report) if i.field == "volume_shares"]
        assert len(found) == 1
        assert report.row_count == 1

    def test_close_outside_high_low_is_a_warning_not_a_rejection(self):
        rows = clean_series(2)
        rows[1] = make_row(
            rows[1].session_date, low_kobo=100, high_kobo=200, close_kobo=500, traded_value_kobo=None
        )
        report = validate(rows, NGXLikeCalendar(), options())
        assert not rejections(report)
        assert [i.code for i in report.issues if i.field == "close_kobo"] == [
            "close_outside_high_low"
        ]

    def test_contradiction_can_quarantine_instead_of_drop(self):
        rows = clean_series(2)
        rows[0] = make_row(rows[0].session_date, high_kobo=100, low_kobo=200, traded_value_kobo=None)
        report = validate(
            rows, NGXLikeCalendar(), options(contradiction_treatment="quarantine_value")
        )
        assert report.row_count == 2
        assert report.rows[0].high_kobo is None
        assert report.rows[0].low_kobo == 200


# --------------------------------------------------------------------------- #
# identifiers
# --------------------------------------------------------------------------- #
class TestIdentifiers:
    def test_identifier_change_is_flagged(self):
        rows = clean_series(2)
        rows[1] = make_row(rows[1].session_date, original_instrument_id="NGX/OLUMIDE")
        report = validate(rows, NGXLikeCalendar(), options())
        assert "identifier_change" in report.rows[1].quality_flags
        assert "identifier_change" not in report.rows[0].quality_flags

    def test_missing_identifier_drops_the_row(self):
        rows = clean_series(2)
        rows[1] = make_row(rows[1].session_date, instrument_id="")
        report = validate(rows, NGXLikeCalendar(), options())
        assert report.row_count == 1
        assert report.exclusions[0].reason_code == "contradiction"

    def test_non_date_session_date_drops_the_row(self):
        rows = clean_series(2)
        rows[0] = make_row("2026-01-05")
        report = validate(rows, NGXLikeCalendar(), options())
        assert report.row_count == 1
        assert report.exclusions[0].field == "session_date"


# --------------------------------------------------------------------------- #
# units
# --------------------------------------------------------------------------- #
class TestUnits:
    def test_money_declared_in_naira_is_a_unit_conflict(self):
        rows = clean_series(3)
        report = validate(
            rows,
            NGXLikeCalendar(),
            options(declared_units={"money": "naira", "volume_shares": "shares"}),
        )
        found = [i for i in rejections(report) if i.code == "declared_unit_conflict"]
        assert len(found) == 1
        assert "naira" in found[0].detail
        assert any("unit_conflict" in r.quality_flags for r in report.rows)
        assert report.blocking()

    def test_kobo_declaration_is_accepted(self):
        rows = clean_series(3)
        report = validate(
            rows,
            NGXLikeCalendar(),
            options(declared_units={"money": "kobo", "volume_shares": "shares"}),
        )
        assert report.ok

    def test_naira_kobo_mixup_is_detected_from_the_rows(self):
        # volume in shares but value computed in naira: a factor of 100 off
        rows = clean_series(3)
        rows[1] = make_row(
            rows[1].session_date, traded_value_kobo=1_800_000 * 1200 * 100
        )
        report = validate(rows, NGXLikeCalendar(), options())
        found = [i for i in rejections(report) if i.code == "implied_price_unit_conflict"]
        assert len(found) == 1
        assert found[0].field == "traded_value_kobo"
        assert "factor near 100" in found[0].detail

    def test_modest_vwap_close_gap_is_only_a_warning(self):
        rows = clean_series(3)
        rows[1] = make_row(
            rows[1].session_date, traded_value_kobo=int(1_800_000 * 1200 * 2.5)
        )
        report = validate(rows, NGXLikeCalendar(), options())
        assert not rejections(report)
        assert any(i.code == "implied_price_unit_conflict" for i in report.warnings())

    def test_detect_unit_conflict_is_usable_standalone(self):
        rows = clean_series(2)
        result = detect_unit_conflict(rows, {"money": "naira"})
        assert list(result)
        assert list(result)[0].code == "declared_unit_conflict"
        assert list(detect_unit_conflict(rows, {"money": "kobo"})) == []


# --------------------------------------------------------------------------- #
# the ledger and the report contract
# --------------------------------------------------------------------------- #
class TestExclusionLedger:
    def test_every_exclusion_is_row_level_auditable(self):
        rows = clean_series(4)
        rows[0] = make_row(rows[0].session_date, close_kobo=1200.5, traded_value_kobo=0)
        rows[1] = make_row(rows[1].session_date, source_ref="dup")
        rows.append(make_row(rows[1].session_date, source_ref="dup-again"))
        rows[2] = make_row(rows[2].session_date, high_kobo=1, low_kobo=9)
        report = validate(rows, NGXLikeCalendar(), options())

        assert report.exclusions
        for exclusion in report.exclusions:
            assert exclusion.instrument_id
            assert isinstance(exclusion.session_date, date)
            assert exclusion.field
            assert exclusion.reason_code in EXCLUSION_REASON_CODES
            assert exclusion.policy in EXCLUSION_POLICIES
            assert exclusion.detail
            assert exclusion.reason_code != "adjustment_basis" or exclusion.detail

    def test_exclusions_are_deterministic(self):
        rows = clean_series(3)
        rows[0] = make_row(rows[0].session_date, close_kobo=1200.5)
        rows[1] = make_row(rows[1].session_date, high_kobo=1, low_kobo=9)
        first = validate(rows, NGXLikeCalendar(), options())
        second = validate(rows, NGXLikeCalendar(), options())
        assert [e.canonical_dict() for e in first.exclusions] == [
            e.canonical_dict() for e in second.exclusions
        ]
        assert [i.canonical_dict() for i in first.issues] == [i.canonical_dict() for i in second.issues]

    def test_blocking_lists_only_what_stops_an_experiment(self):
        monday, _, wednesday = weekdays(date(2026, 1, 5), 3)
        report = validate([make_row(monday), make_row(wednesday)], NGXLikeCalendar(), options())
        assert report.warnings()
        assert report.blocking() == ()
        assert report.ok

    def test_multiple_instruments_are_validated_independently(self):
        other = "SYN-NGX-DEMO-002"
        rows = clean_series(2) + [make_row(weekdays(date(2026, 1, 12), 1)[0], instrument_id=other)]
        report = validate(rows, NGXLikeCalendar(), options())
        assert report.row_count == 3
        assert [r.instrument_id for r in report.rows][-1] == other


# --------------------------------------------------------------------------- #
# the entry point ingest and the builder call
# --------------------------------------------------------------------------- #
class TestEntryPoint:
    def test_calendar_defaults_to_the_ngx_like_placeholder(self):
        rows = clean_series(3)
        report = validate(rows, None, options())
        assert report.rows[0].calendar_id == "ngx-like"
        assert report.rows[0].timezone == "Africa/Lagos"
        assert report.ok

    def test_validate_accepts_keyword_arguments(self):
        # pipeline._validate calls validate(rows=..., calendar=..., options=...)
        rows = clean_series(3)
        report = validate(rows=rows, calendar=NGXLikeCalendar(), options=options())
        assert report.row_count == 3

    def test_validate_accepts_any_iterable_of_rows(self):
        report = validate(iter(clean_series(3)), NGXLikeCalendar(), options())
        assert report.row_count == 3

    def test_no_rows_no_issues(self):
        report = validate([], NGXLikeCalendar(), options())
        assert report.row_count == 0
        assert report.issues == ()
        assert report.ok


# --------------------------------------------------------------------------- #
# options
# --------------------------------------------------------------------------- #
class TestOptions:
    def test_defaults_match_the_frozen_contracts(self):
        opts = ValidationOptions()
        assert opts.declared_adjustment_basis == "price_volume_value"
        assert opts.adjustment_band == Fraction(2, 5)
        assert opts.declared_units["money"] == "kobo"
        assert opts.duplicate_treatment in EXCLUSION_POLICIES

    def test_unknown_treatment_is_rejected_loudly(self):
        with pytest.raises(ValueError):
            ValidationOptions(duplicate_treatment="hope")

    def test_unknown_basis_is_rejected_loudly(self):
        with pytest.raises(ValueError):
            ValidationOptions(declared_adjustment_basis="whatever")

    def test_band_must_be_an_exact_fraction(self):
        with pytest.raises(TypeError):
            ValidationOptions(adjustment_band=0.4)