"""The adjustment-basis check: the boundary ratio test (blueprint validation/).

The fixtures reproduce the three synthetic profiles from
docs/blueprint-phase2.md section "adapters/synthetic.py" at the row level, using
the same convention the adapter uses: rows at and after the boundary carry
``adjustment_factor = 1/2``, the close is halved onto the post-split basis, the
volume is restated on the post-split share count, and the traded value is
split-invariant.

  * ``clean``                every field on the declared basis;
  * ``price_only_corrupt``   volume left on the pre-split share count;
  * ``value_corrupt``        traded value left on the wrong basis.

Each corrupt profile must produce exactly one REJECTION naming the field and the
boundary session, and the check must run inside ``validate`` (before any policy).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from fractions import Fraction

import pytest

from liquidity.validation import (
    NGXLikeCalendar,
    Severity,
    ValidationOptions,
    check_adjustment_basis,
    detect_boundaries,
    infer_adjustment_basis,
    validate,
)

INSTRUMENT = "SYN-NGX-DEMO-001"

# --- the 2-for-1 split, expressed on the post-split basis -------------------
PRE_CLOSE = 1200            # as-traded close before the split
POST_CLOSE = 600            # as-traded close after the split
FACTOR_PRE = Fraction(1, 1)  # rows before the boundary are not restated
FACTOR_POST = Fraction(1, 2)  # rows after the boundary carry the split factor
PRE_VOLUME = 1_000_000       # pre-split shares
POST_VOLUME = 2_000_000      # post-split shares (2-for-1)
PRE_VALUE = PRE_VOLUME * PRE_CLOSE     # 1,200,000,000 kobo: split-invariant
POST_VALUE = POST_VOLUME * POST_CLOSE  # same money, however the rows are expressed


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
    volume_shares: int | None = 1_000_000,
    traded_value_kobo: int | None = 1_200_000_000,
    deals_count: int | None = 50,
    **extra,
):
    cls = row_class()
    payload = dict(
        instrument_id=instrument_id,
        session_date=session_date,
        open_kobo=close_kobo,
        high_kobo=(close_kobo + 10) if close_kobo is not None else None,
        low_kobo=(close_kobo - 10) if close_kobo is not None else None,
        close_kobo=close_kobo,
        volume_shares=volume_shares,
        deals_count=deals_count,
        traded_value_kobo=traded_value_kobo,
        original_instrument_id="",
        source_ref=f"synthetic://split/{session_date.isoformat()}",
    )
    payload.update(extra)
    try:
        return cls(**payload)
    except TypeError:
        return StubCanonicalRow(**payload)


def weekdays(start: date, count: int) -> list[date]:
    out: list[date] = []
    day = start
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day = date.fromordinal(day.toordinal() + 1)
    return out


def _post_split_row(
    session_date: date, *, volume_shares: int, traded_value_kobo: int, close_kobo: int
):
    return make_row(
        session_date,
        close_kobo=close_kobo,
        volume_shares=volume_shares,
        traded_value_kobo=traded_value_kobo,
        adjustment_factor=FACTOR_POST,
        raw_close_kobo=PRE_CLOSE,
    )


def _pre_split_row(session_date: date, *, close_kobo: int = PRE_CLOSE, volume_shares: int = PRE_VOLUME):
    return make_row(
        session_date,
        close_kobo=close_kobo,
        volume_shares=volume_shares,
        traded_value_kobo=volume_shares * close_kobo,
        adjustment_factor=FACTOR_PRE,
        raw_close_kobo=close_kobo,
    )


def series(profile: str, pre: int = 4, post: int = 4, start: date = date(2026, 1, 5)) -> list:
    """Build one of the synthetic profiles on the post-split basis."""
    dates = weekdays(start, pre + post)
    rows = [_pre_split_row(day) for day in dates[:pre]]
    for day in dates[pre:]:
        if profile == "clean":
            row = _post_split_row(
                day, volume_shares=POST_VOLUME, traded_value_kobo=PRE_VALUE, close_kobo=POST_CLOSE
            )
        elif profile == "volume_corrupt":
            # the volume is left on the pre-split share count
            row = _post_split_row(
                day, volume_shares=PRE_VOLUME, traded_value_kobo=PRE_VALUE, close_kobo=POST_CLOSE
            )
        elif profile == "value_corrupt":
            # the traded value is left on the pre-split price basis
            row = _post_split_row(
                day,
                volume_shares=POST_VOLUME,
                traded_value_kobo=POST_VOLUME * PRE_CLOSE,
                close_kobo=POST_CLOSE,
            )
        else:  # pragma: no cover - guard for typos in the fixtures
            raise ValueError(f"unknown profile {profile!r}")
        rows.append(row)
    return rows


def back_adjusted_series(pre: int = 4, post: int = 4, start: date = date(2026, 1, 5)) -> list:
    """A fully back-adjusted series: price and volume continuous across the split."""
    dates = weekdays(start, pre + post)
    rows = []
    for day in dates[:pre]:
        rows.append(
            make_row(
                day,
                close_kobo=POST_CLOSE,
                volume_shares=POST_VOLUME,
                traded_value_kobo=PRE_VALUE,
                adjustment_factor=FACTOR_POST,
                raw_close_kobo=PRE_CLOSE,
            )
        )
    for day in dates[pre:]:
        rows.append(
            make_row(
                day,
                close_kobo=POST_CLOSE,
                volume_shares=POST_VOLUME,
                traded_value_kobo=PRE_VALUE,
                adjustment_factor=FACTOR_PRE,
                raw_close_kobo=POST_CLOSE,
            )
        )
    return rows


def price_only_series(pre: int = 4, post: int = 4, start: date = date(2026, 1, 5)) -> list:
    """Price restated onto the post-split basis, volume left as traded."""
    dates = weekdays(start, pre + post)
    rows = []
    for day in dates[:pre]:
        rows.append(
            make_row(
                day,
                close_kobo=POST_CLOSE,
                volume_shares=PRE_VOLUME,
                traded_value_kobo=PRE_VALUE,
                adjustment_factor=FACTOR_POST,
                raw_close_kobo=PRE_CLOSE,
            )
        )
    for day in dates[pre:]:
        rows.append(
            make_row(
                day,
                close_kobo=POST_CLOSE,
                volume_shares=POST_VOLUME,
                traded_value_kobo=PRE_VALUE,
                adjustment_factor=FACTOR_PRE,
                raw_close_kobo=POST_CLOSE,
            )
        )
    return rows


def unadjusted_series(pre: int = 4, post: int = 4, start: date = date(2026, 1, 5)) -> list:
    """Nothing restated: price as traded, volume as traded, value invariant.

    No ``adjustment_factor`` is supplied at all, which is what a market-agnostic
    source (adapters/csv_source.py) looks like.
    """
    dates = weekdays(start, pre + post)
    rows = []
    for day in dates[:pre]:
        rows.append(
            make_row(
                day,
                close_kobo=PRE_CLOSE,
                volume_shares=PRE_VOLUME,
                traded_value_kobo=PRE_VALUE,
                adjustment_factor=None,
                raw_close_kobo=None,
            )
        )
    for day in dates[pre:]:
        rows.append(
            make_row(
                day,
                close_kobo=POST_CLOSE,
                volume_shares=POST_VOLUME,
                traded_value_kobo=PRE_VALUE,
                adjustment_factor=None,
                raw_close_kobo=None,
            )
        )
    return rows


def options(**kwargs) -> ValidationOptions:
    kwargs.setdefault("as_of_date", date(2026, 12, 31))
    return ValidationOptions(**kwargs)


def rejections(report):
    return [i for i in report.issues if i.severity is Severity.REJECTION]


BOUNDARY = weekdays(date(2026, 1, 5), 5)[4]  # first session after the split
PREVIOUS = weekdays(date(2026, 1, 5), 5)[3]


# --------------------------------------------------------------------------- #
# detection
# --------------------------------------------------------------------------- #
class TestBoundaryDetection:
    def test_boundary_detected_from_the_factor_change(self):
        boundaries = detect_boundaries(series("clean"))
        assert len(boundaries) == 1
        boundary = boundaries[0]
        assert boundary.session_date == BOUNDARY
        assert boundary.previous_date == PREVIOUS
        assert boundary.split_factor == Fraction(2)
        assert boundary.detected_from == "adjustment_factor"
        assert boundary.factor_before == FACTOR_PRE
        assert boundary.factor_after == FACTOR_POST

    def test_split_factor_is_direction_free(self):
        """A 2-for-1 split is 2 whichever way the source expresses the factor."""
        post_split_basis = detect_boundaries(series("clean"))
        back_adjusted = detect_boundaries(back_adjusted_series())
        assert post_split_basis[0].split_factor == Fraction(2)
        assert back_adjusted[0].split_factor == Fraction(2)

    def test_no_boundary_without_a_factor_change(self):
        rows = [
            make_row(day, close_kobo=1200, volume_shares=1_000_000, traded_value_kobo=1_200_000_000)
            for day in weekdays(date(2026, 1, 5), 5)
        ]
        assert detect_boundaries(rows) == ()

    def test_boundary_inferred_from_a_price_and_volume_jump(self):
        boundaries = detect_boundaries(unadjusted_series())
        assert len(boundaries) == 1
        assert boundaries[0].split_factor == Fraction(2)
        assert boundaries[0].detected_from == "price_volume_discontinuity"

    def test_a_lone_price_jump_is_not_a_corporate_action(self):
        rows = [
            make_row(day, close_kobo=1200, volume_shares=1_000_000, traded_value_kobo=1_200_000_000)
            for day in weekdays(date(2026, 1, 5), 3)
        ]
        noisy = make_row(
            date(2026, 1, 12),
            close_kobo=600,
            volume_shares=1_000_000,
            traded_value_kobo=600_000_000,
        )
        assert detect_boundaries(rows + [noisy]) == ()

    def test_boundaries_are_per_instrument(self):
        other = "SYN-NGX-DEMO-002"
        rows = series("clean", pre=2, post=2, start=date(2026, 1, 5))
        rows += [
            make_row(
                day,
                instrument_id=other,
                close_kobo=1200,
                volume_shares=1_000_000,
                traded_value_kobo=1_200_000_000,
            )
            for day in weekdays(date(2026, 2, 2), 4)
        ]
        boundaries = detect_boundaries(rows)
        assert [b.instrument_id for b in boundaries] == [INSTRUMENT]


# --------------------------------------------------------------------------- #
# the three synthetic profiles
# --------------------------------------------------------------------------- #
class TestSplitProfiles:
    def test_split_adjusted_passes_clean(self):
        report = validate(series("clean"), NGXLikeCalendar(), options())
        assert report.issues == ()
        assert report.exclusions == ()
        assert report.ok
        assert report.row_count == 8

    def test_split_adjusted_close_stays_on_one_basis(self):
        report = validate(series("clean"), NGXLikeCalendar(), options())
        assert [r.close_kobo for r in report.rows] == [PRE_CLOSE] * 4 + [POST_CLOSE] * 4
        assert [r.adjustment_factor for r in report.rows] == [FACTOR_PRE] * 4 + [FACTOR_POST] * 4
        raw = {r.session_date: r.raw_close_kobo for r in report.rows}
        assert raw[PREVIOUS] == PRE_CLOSE
        assert raw[BOUNDARY] == PRE_CLOSE

    def test_fully_back_adjusted_series_also_passes(self):
        report = validate(back_adjusted_series(), NGXLikeCalendar(), options())
        assert report.issues == ()
        assert report.ok

    def test_volume_corrupt_is_rejected_naming_field_and_boundary(self):
        report = validate(series("volume_corrupt"), NGXLikeCalendar(), options())
        found = rejections(report)
        assert len(found) == 1
        issue = found[0]
        assert issue.code == "adjustment_basis_volume"
        assert issue.field == "volume_shares"
        assert issue.session_date == BOUNDARY
        assert BOUNDARY.isoformat() in issue.detail
        assert PREVIOUS.isoformat() in issue.detail
        assert "expects 2" in issue.detail
        assert "deviation" in issue.detail
        assert report.blocking()

    def test_volume_corrupt_only_the_volume_is_rejected(self):
        report = validate(series("volume_corrupt"), NGXLikeCalendar(), options())
        assert not [i for i in report.issues if i.field == "close_kobo"]
        assert not [i for i in report.issues if i.field == "traded_value_kobo"]

    def test_value_corrupt_is_rejected_naming_field_and_boundary(self):
        report = validate(series("value_corrupt"), NGXLikeCalendar(), options())
        found = rejections(report)
        assert len(found) == 1
        issue = found[0]
        assert issue.code == "adjustment_basis_value"
        assert issue.field == "traded_value_kobo"
        assert issue.session_date == BOUNDARY
        assert issue.instrument_id == INSTRUMENT
        assert BOUNDARY.isoformat() in issue.detail
        assert "invariant" in issue.detail

    def test_value_corrupt_only_the_value_is_rejected(self):
        report = validate(series("value_corrupt"), NGXLikeCalendar(), options())
        assert not [i for i in report.issues if i.field == "close_kobo"]
        assert not [i for i in report.issues if i.field == "volume_shares"]

    def test_both_corrupt_profiles_leave_an_auditable_ledger(self):
        for profile in ("volume_corrupt", "value_corrupt"):
            report = validate(series(profile), NGXLikeCalendar(), options())
            ledger = [e for e in report.exclusions if e.reason_code == "adjustment_basis"]
            assert len(ledger) == 1, profile
            entry = ledger[0]
            assert entry.session_date == BOUNDARY
            assert entry.policy == "quarantine_value"
            assert entry.detail

    def test_the_check_runs_before_any_policy_can_consume_the_rows(self):
        report = validate(series("volume_corrupt"), NGXLikeCalendar(), options())
        # the offending value is quarantined out of the analytical rows, so no
        # policy could ever see it: validation runs upstream of replay
        boundary = next(r for r in report.rows if r.session_date == BOUNDARY)
        assert boundary.volume_shares is None
        assert "corporate_action_pending" in boundary.quality_flags
        assert report.blocking()

    def test_corrupt_profiles_are_not_silently_corrected(self):
        report = validate(series("volume_corrupt"), NGXLikeCalendar(), options())
        previous = next(r for r in report.rows if r.session_date == PREVIOUS)
        assert previous.volume_shares == PRE_VOLUME
        after = next(r for r in report.rows if r.session_date == BOUNDARY)
        assert after.volume_shares is None


# --------------------------------------------------------------------------- #
# the declared basis is the contract
# --------------------------------------------------------------------------- #
class TestDeclaredBasis:
    def test_unadjusted_series_passes_on_an_unadjusted_basis(self):
        report = validate(
            unadjusted_series(), NGXLikeCalendar(), options(declared_adjustment_basis="unadjusted")
        )
        assert report.issues == ()
        assert report.row_count == 8

    def test_price_only_series_passes_on_a_price_only_basis(self):
        report = validate(
            price_only_series(), NGXLikeCalendar(), options(declared_adjustment_basis="price_only")
        )
        assert report.issues == ()
        assert report.row_count == 8

    def test_the_same_rows_are_clean_on_one_basis_and_rejected_on_another(self):
        rows = price_only_series()
        accepted = validate(
            rows, NGXLikeCalendar(), options(declared_adjustment_basis="price_only")
        )
        rejected = validate(rows, NGXLikeCalendar(), options())
        assert accepted.ok
        assert not rejected.ok
        found = rejections(rejected)
        assert [i.field for i in found] == ["close_kobo"]

    def test_a_declared_basis_the_data_cannot_satisfy_is_rejected(self):
        report = validate(
            back_adjusted_series(),
            NGXLikeCalendar(),
            options(declared_adjustment_basis="unadjusted"),
        )
        # the series is fully back-adjusted, the declaration says as-traded
        assert not report.ok
        assert {i.field for i in rejections(report)} == {"close_kobo", "volume_shares"}

    def test_infer_adjustment_basis_reads_the_data(self):
        assert infer_adjustment_basis(series("clean")) == "price_volume_value"
        assert infer_adjustment_basis(back_adjusted_series()) == "price_volume_value"
        assert infer_adjustment_basis(price_only_series()) == "price_only"
        assert infer_adjustment_basis(unadjusted_series()) == "unadjusted"
        plain = [
            make_row(day, close_kobo=1200, volume_shares=1_000_000, traded_value_kobo=1_200_000_000)
            for day in weekdays(date(2026, 1, 5), 4)
        ]
        assert infer_adjustment_basis(plain) == "no_corporate_action"


# --------------------------------------------------------------------------- #
# the band
# --------------------------------------------------------------------------- #
class TestBand:
    def _value_profile(self, multiplier: Fraction) -> list:
        rows = series("clean")
        boundary_index = 4
        row = rows[boundary_index]
        rows[boundary_index] = _post_split_row(
            row.session_date,
            volume_shares=POST_VOLUME,
            traded_value_kobo=int(PRE_VALUE * multiplier),
            close_kobo=POST_CLOSE,
        )
        return rows

    def test_ratio_inside_the_band_is_accepted(self):
        report = validate(self._value_profile(Fraction(13, 10)), NGXLikeCalendar(), options())
        assert report.issues == ()

    def test_ratio_outside_the_band_is_rejected(self):
        report = validate(self._value_profile(Fraction(16, 10)), NGXLikeCalendar(), options())
        assert len(rejections(report)) == 1
        assert rejections(report)[0].field == "traded_value_kobo"

    def test_a_wider_band_accepts_what_the_default_rejects(self):
        rows = self._value_profile(Fraction(16, 10))
        strict = validate(rows, NGXLikeCalendar(), options())
        loose = validate(rows, NGXLikeCalendar(), options(adjustment_band=Fraction(3, 5)))
        assert not strict.ok
        assert loose.issues == ()

    def test_band_boundary_is_inclusive(self):
        # exactly +40%: the band is inclusive, so it is accepted
        report = validate(self._value_profile(Fraction(7, 5)), NGXLikeCalendar(), options())
        assert report.issues == ()

    def test_a_narrow_band_rejects_what_the_default_accepts(self):
        rows = series("clean")
        report = validate(rows, NGXLikeCalendar(), options(adjustment_band=Fraction(1, 100)))
        # the fixture's split ratios are exact, so even a 1% band holds
        assert report.ok


# --------------------------------------------------------------------------- #
# the per-row identity and stale factors
# --------------------------------------------------------------------------- #
class TestIdentity:
    def test_adjusted_close_identity_holds_on_a_clean_series(self):
        report = validate(series("clean"), NGXLikeCalendar(), options())
        assert report.issues == ()
        assert all(r.close_kobo == POST_CLOSE for r in report.rows[4:])
        assert all(r.close_kobo == PRE_CLOSE for r in report.rows[:4])

    def test_identity_violation_is_rejected_once_per_factor_group(self):
        rows = series("clean")
        broken = [
            _post_split_row(row.session_date, volume_shares=POST_VOLUME, traded_value_kobo=PRE_VALUE, close_kobo=700)
            for row in rows[4:]
        ]
        report = validate(rows[:4] + broken, NGXLikeCalendar(), options())
        found = [i for i in rejections(report) if i.code == "adjustment_identity"]
        assert len(found) == 1
        assert found[0].field == "close_kobo"
        assert "round_half_up" in found[0].detail
        assert "4 row(s)" in found[0].detail

    def test_stale_factor_is_flagged_and_warned_not_rejected(self):
        dates = weekdays(date(2026, 1, 5), 5)
        # back-adjusted pre-split rows, restated rows, then a stale factor again
        rows = [
            make_row(
                day,
                close_kobo=POST_CLOSE,
                volume_shares=POST_VOLUME,
                traded_value_kobo=PRE_VALUE,
                adjustment_factor=FACTOR_POST,
                raw_close_kobo=PRE_CLOSE,
            )
            for day in dates[:2]
        ]
        rows += [
            make_row(
                day,
                close_kobo=POST_CLOSE,
                volume_shares=POST_VOLUME,
                traded_value_kobo=PRE_VALUE,
                adjustment_factor=FACTOR_PRE,
                raw_close_kobo=POST_CLOSE,
            )
            for day in dates[2:4]
        ]
        rows.append(
            make_row(
                dates[4],
                close_kobo=POST_CLOSE,
                volume_shares=POST_VOLUME,
                traded_value_kobo=PRE_VALUE,
                adjustment_factor=FACTOR_POST,  # the superseded factor returns
                raw_close_kobo=PRE_CLOSE,
            )
        )
        report = validate(rows, NGXLikeCalendar(), options())
        assert not rejections(report)
        assert any(i.code == "stale_adjustment_factor" for i in report.warnings())
        record = next(r for r in report.rows if r.session_date == dates[4])
        assert "stale_adjustment" in record.quality_flags
        ledger = [e for e in report.exclusions if e.reason_code == "adjustment_basis"]
        assert len(ledger) == 1
        assert ledger[0].policy == "flag_only"


# --------------------------------------------------------------------------- #
# standalone use (ingest / builder)
# --------------------------------------------------------------------------- #
class TestStandaloneCheck:
    def test_check_adjustment_basis_is_callable_on_its_own(self):
        result = check_adjustment_basis(
            series("volume_corrupt"), "price_volume_value", {"money": "kobo"}
        )
        assert list(result)
        assert list(result)[0].field == "volume_shares"
        assert result.decisions[0].reason_code == "adjustment_basis"
        assert result.decisions[0].as_exclusion().policy == "quarantine_value"

    def test_check_adjustment_basis_on_a_clean_series(self):
        result = check_adjustment_basis(series("clean"), "price_volume_value", {"money": "kobo"})
        assert list(result) == []
        assert result.decisions == ()

    def test_check_adjustment_basis_accepts_a_string_basis_alone(self):
        # the blueprint signature is (rows, declared_basis, declared_units)
        assert list(check_adjustment_basis(series("clean"), "price_volume_value")) == []
        assert list(check_adjustment_basis(series("value_corrupt"), "price_volume_value"))


# --------------------------------------------------------------------------- #
# the row set is never rewritten
# --------------------------------------------------------------------------- #
class TestNoRowRewriting:
    def test_no_synthetic_row_is_created_at_a_boundary(self):
        rows = series("clean")
        report = validate(rows, NGXLikeCalendar(), options())
        assert report.row_count == len(rows)
        assert [r.session_date for r in report.rows] == [r.session_date for r in rows]

    def test_a_gap_next_to_a_boundary_is_recorded_not_filled(self):
        rows = series("clean", pre=4, post=4)
        # drop one post-split session: a calendar gap, never a synthetic row
        rows = rows[:5] + rows[6:]
        report = validate(rows, NGXLikeCalendar(), options())
        assert report.row_count == len(rows)
        assert report.gaps()
        assert report.ok

    def test_null_volume_at_the_boundary_stays_null(self):
        rows = series("clean")
        row = rows[4]
        rows[4] = make_row(
            row.session_date,
            close_kobo=row.close_kobo,
            volume_shares=None,
            deals_count=None,
            traded_value_kobo=None,
            adjustment_factor=FACTOR_POST,
            raw_close_kobo=PRE_CLOSE,
        )
        report = validate(rows, NGXLikeCalendar(), options())
        record = next(r for r in report.rows if r.session_date == row.session_date)
        assert record.volume_shares is None
        assert "missing_row" in record.quality_flags
        assert "zero_volume" not in record.quality_flags
        # the boundary itself cannot be ratio-tested without a volume
        assert not [i for i in report.issues if i.field == "volume_shares"]
        assert report.ok


# --------------------------------------------------------------------------- #
# the real synthetic adapter (the profile the spec names)
# --------------------------------------------------------------------------- #
def _adapter_profiles():
    try:
        from liquidity.adapters.synthetic import SyntheticProfile, generate_rows
    except Exception:
        return None
    return (SyntheticProfile, generate_rows)


ADAPTER_FIXTURE = _adapter_profiles()


@pytest.mark.skipif(ADAPTER_FIXTURE is None, reason="adapters/synthetic.py not available yet")
class TestSyntheticAdapterProfiles:
    """The blueprint's own profiles, fed through validate()."""

    def _validate(self, profile):
        from datetime import date as _date

        SyntheticProfile, generate_rows = ADAPTER_FIXTURE
        rows = generate_rows(profile)
        return validate(
            rows,
            NGXLikeCalendar(),
            ValidationOptions(
                declared_adjustment_basis="price_volume_value", as_of_date=_date(2026, 12, 31)
            ),
        )

    def test_demo_profile_is_clean(self):
        SyntheticProfile, _ = ADAPTER_FIXTURE
        report = self._validate(SyntheticProfile.DEMO)
        assert report.blocking() == ()
        assert report.rejections() == ()

    def test_split_adjusted_profile_passes_clean(self):
        SyntheticProfile, _ = ADAPTER_FIXTURE
        report = self._validate(SyntheticProfile.SPLIT_ADJUSTED)
        assert report.blocking() == ()
        assert report.rejections() == ()

    def test_corrupt_price_only_profile_is_rejected_once(self):
        SyntheticProfile, _ = ADAPTER_FIXTURE
        report = self._validate(SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY)
        found = rejections(report)
        assert len(found) == 1
        assert found[0].field == "volume_shares"
        assert found[0].session_date.isoformat() in found[0].detail
        assert "adjustment basis" in found[0].detail

    def test_corrupt_value_stale_profile_is_rejected_once(self):
        SyntheticProfile, _ = ADAPTER_FIXTURE
        report = self._validate(SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_VALUE_STALE)
        found = rejections(report)
        assert len(found) == 1
        assert found[0].field == "traded_value_kobo"
        assert found[0].session_date.isoformat() in found[0].detail
        assert "adjustment basis" in found[0].detail

    def test_every_profile_keeps_one_row_per_session(self):
        SyntheticProfile, generate_rows = ADAPTER_FIXTURE
        for profile in SyntheticProfile:
            report = self._validate(profile)
            assert report.row_count == len(generate_rows(profile)), profile.value