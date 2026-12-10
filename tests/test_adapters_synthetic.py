"""Tests for the synthetic adapter (docs/synthetic-dataset-spec.md, blueprint gate 2).

The 6-stage table must be exact: 4 zero sessions, one None, one 6.0M spike, and
the price path from ₦12.00 to ₦13.20 through the decline, held flat through the
no-trade run, spiking to ₦14.10, withheld on the missing session, fading to
₦12.60. The same seed must always produce byte-identical payload bytes, and the
adjustment-basis profiles must each break exactly one field.
"""

from __future__ import annotations

import math
from datetime import date
from fractions import Fraction

import pytest

from liquidity.adapters import SyntheticAdapter, SyntheticProfile, get_adapter
from liquidity.adapters.base import FetchRequest
from liquidity.adapters import synthetic as syn
from liquidity.exact import round_half_up
from liquidity.snapshots.hashing import sha256_bytes

PRE = syn.PRE_START_SESSIONS
T = syn.REPLAY_SESSIONS


def replay_rows(profile: SyntheticProfile = SyntheticProfile.DEMO) -> list[syn.CanonicalRow.__class__]:
    """Rows for the 40 replay sessions (t=1..t=40)."""
    return list(syn.generate_rows(profile))[PRE:]


def all_rows(profile: SyntheticProfile = SyntheticProfile.DEMO):
    return syn.generate_rows(profile)


def replay_volumes(profile: SyntheticProfile = SyntheticProfile.DEMO) -> list[int | None]:
    return [row.volume_shares for row in replay_rows(profile)]


def adapter_request(adapter: SyntheticAdapter) -> FetchRequest:
    return adapter.default_request()


# ------------------------------------------------------------------ window layout
class TestWindowLayout:
    def test_52_sessions_no_weekends(self):
        rows = all_rows()
        assert len(rows) == PRE + T == 52
        for row in rows:
            assert row.session_date.weekday() < 5  # Mon-Fri placeholder calendar
        assert [r.session_date for r in rows] == sorted(r.session_date for r in rows)

    def test_dates_are_consecutive_business_days(self):
        dates = syn.synthetic_session_dates()
        assert dates[0] == date(2025, 12, 8)
        assert dates[-1] == date(2026, 2, 17)  # 52nd session, Mon-Fri, no holidays
        assert len(set(dates)) == len(dates)
        for earlier, later in zip(dates, dates[1:]):
            assert (later - earlier).days in (1, 3)  # weekday, or across a weekend

    def test_replay_index_mapping(self):
        assert syn.replay_session_of(0) == 1 - PRE  # first pre-start session
        assert syn.replay_session_of(PRE) == 1  # first replay session
        assert syn.replay_session_of(PRE + 39) == 40  # last replay session

    def test_instrument_identity_is_preserved(self):
        rows = all_rows()
        assert {r.instrument_id for r in rows} == {syn.SYNTHETIC_INSTRUMENT_ID}
        assert {r.original_instrument_id for r in rows} == {syn.ORIGINAL_INSTRUMENT_ID}


# -------------------------------------------------------------------- 6-stage table
class TestSixStageVolumeTable:
    def test_pre_start_is_active_around_1_8m(self):
        pre_start = [r.volume_shares for r in all_rows()[:PRE]]
        assert all(v is not None and v > 0 for v in pre_start)
        central = sum(pre_start) / len(pre_start)
        assert 1_200_000 < central < 2_600_000  # lognormal around ~1.8M shares/day

    def test_pre_start_median_is_the_hc_capacity_anchor(self):
        """ADR-5: the pre-start median is 2,048,352, so HC's C = 204,835 shares."""
        pre_start = sorted(r.volume_shares for r in all_rows()[:PRE])
        median = (pre_start[5] + pre_start[6]) // 2
        assert median == 2_048_352
        assert (median * Fraction(1, 10)).__floor__() == 204_835

    def test_stage1_active_around_2m(self):
        volumes = sorted(replay_volumes()[0:10])
        assert all(v > 0 for v in volumes)
        median = (volumes[4] + volumes[5]) / 2
        assert 1_700_000 < median < 2_400_000  # lognormal around 2.0M shares/day

    def test_stage2_declines_to_0_4m(self):
        volumes = replay_volumes()
        stage2 = volumes[10:20]
        assert all(v > 0 for v in stage2)
        assert stage2[0] > stage2[-1]  # monotone-ish decline in the central trend
        assert 300_000 < stage2[-1] < 520_000  # central trend lands on 0.4M
        # the central trend halves every 5 sessions (2.0M -> ~0.89M -> 0.4M)
        assert syn.volume_central_shares(15) < syn.volume_central_shares(14)
        assert syn.volume_central_shares(20) == 400_000
        assert 1_500_000 < syn.volume_central_shares(11) < 2_000_000
        assert 750_000 < syn.volume_central_shares(15) < 950_000

    def test_stage3_exactly_zero_with_flag(self):
        volumes = replay_volumes()
        assert volumes[20:24] == [0, 0, 0, 0]
        for row in replay_rows()[20:24]:
            assert "zero_volume" in row.quality_flags
            assert "stale_reference_price" in row.quality_flags
            assert row.deals_count == 0  # no trades, no deals
            assert row.traded_value_kobo == 0

    def test_stage4_spike_is_exactly_6m(self):
        assert replay_volumes()[24] == 6_000_000
        assert "zero_volume" not in replay_rows()[24].quality_flags

    def test_stage5_missing_row_is_none_not_zero(self):
        row = replay_rows()[25]
        assert row.volume_shares is None  # null = MISSING, never conflated with 0
        assert "missing_row" in row.quality_flags
        assert "zero_volume" not in row.quality_flags
        # a missing row carries no price and no deal information either
        assert (row.open_kobo, row.high_kobo, row.low_kobo, row.close_kobo) == (None, None, None, None)
        assert row.raw_close_kobo is None
        assert row.deals_count is None
        assert row.traded_value_kobo is None

    def test_stage6_recovers_from_0_3m_to_0_9m(self):
        volumes = replay_volumes()
        stage6 = volumes[26:40]
        assert len(stage6) == 14
        assert all(v > 0 for v in stage6)
        assert sum(stage6) / len(stage6) > 400_000  # ramping up off the trough
        assert syn.volume_central_shares(27) > 300_000
        assert syn.volume_central_shares(40) == 900_000


# ---------------------------------------------------------------------- price path
class TestPricePath:
    def test_closes_follow_the_spec_path(self):
        closes = [r.close_kobo for r in replay_rows()]
        assert closes[0] == 1200  # ₦12.00 baseline
        assert closes[9] == 1233  # mild drift through stage 1
        assert closes[10:20] == sorted(closes[10:20])  # rising into thin trading
        assert closes[19] == 1320  # ₦13.20
        assert closes[20:24] == [1320, 1320, 1320, 1320]  # held flat, no trades
        assert closes[24] == 1410  # ₦14.10 spike
        assert closes[25] is None  # withheld on the missing session
        assert closes[26] == 1400
        assert closes[27:40] == sorted(closes[27:40], reverse=True)  # fading
        assert closes[39] == 1260  # ₦12.60 by t=40

    def test_pre_start_baseline_is_12_00(self):
        assert [r.close_kobo for r in all_rows()[:PRE]] == [1200] * PRE

    def test_no_trade_run_is_flagged_stale_and_still_priced(self):
        rows = replay_rows()[20:24]
        assert all(r.close_kobo == 1320 for r in rows)
        assert all("stale_reference_price" in r.quality_flags for r in rows)

    def test_ohlc_is_internally_consistent_everywhere(self):
        for row in all_rows():
            if row.close_kobo is None:
                continue
            assert row.high_kobo >= max(row.open_kobo, row.close_kobo)
            assert row.low_kobo <= min(row.open_kobo, row.close_kobo)
            assert min(row.open_kobo, row.high_kobo, row.low_kobo, row.close_kobo) > 0

    def test_money_and_shares_are_whole_numbers(self):
        for row in all_rows():
            for value in (row.open_kobo, row.high_kobo, row.low_kobo, row.close_kobo):
                if value is not None:
                    assert isinstance(value, int)
            if row.volume_shares is not None:
                assert isinstance(row.volume_shares, int)
                assert row.volume_shares >= 0


# -------------------------------------------------------------------- determinism
class TestDeterminism:
    def test_same_seed_gives_byte_identical_payload(self):
        first = SyntheticAdapter()
        second = SyntheticAdapter()
        payload_a = first.fetch(adapter_request(first))
        payload_b = second.fetch(adapter_request(second))
        assert sha256_bytes(payload_a.raw_bytes) == sha256_bytes(payload_b.raw_bytes)

    def test_repeated_fetch_of_one_adapter_is_stable(self):
        adapter = SyntheticAdapter()
        assert (
            sha256_bytes(adapter.fetch(adapter_request(adapter)).raw_bytes)
            == sha256_bytes(adapter.fetch(adapter_request(adapter)).raw_bytes)
        )

    def test_different_seed_changes_bytes(self):
        baseline = SyntheticAdapter().fetch(SyntheticAdapter().default_request()).raw_bytes
        other_seed = SyntheticAdapter(seed=20260202).fetch(
            SyntheticAdapter(seed=20260202).default_request()
        ).raw_bytes
        assert sha256_bytes(baseline) != sha256_bytes(other_seed)

    def test_sigma_is_honoured_and_kept_exact(self):
        default = SyntheticAdapter()
        assert default.sigma == Fraction(1, 4)
        wider = SyntheticAdapter(sigma=Fraction(1, 2))
        assert wider.sigma == Fraction(1, 2)
        # a different noise scale must move the volumes (but never the price path)
        default_rows = default.rows()
        wider_rows = wider.rows()
        assert [r.volume_shares for r in default_rows] != [r.volume_shares for r in wider_rows]
        assert [r.close_kobo for r in default_rows] == [r.close_kobo for r in wider_rows]

    def test_non_positive_sigma_is_rejected(self):
        with pytest.raises(ValueError):
            SyntheticAdapter(sigma=Fraction(0))

    def test_profiles_are_distinct_payloads(self):
        digests = set()
        for profile in SyntheticProfile:
            adapter = SyntheticAdapter(profile)
            digests.add(sha256_bytes(adapter.fetch(adapter_request(adapter)).raw_bytes))
        assert len(digests) == len(list(SyntheticProfile))

    def test_volume_and_price_streams_are_independent(self, monkeypatch):
        """Volumes must not depend on the price stream, and prices not on volumes."""
        baseline_rows = all_rows()

        monkeypatch.setattr(syn, "_ohlc", lambda close, rng: (close, close, close))
        price_neutral = all_rows()
        assert [r.volume_shares for r in baseline_rows] == [r.volume_shares for r in price_neutral]

        monkeypatch.setattr(syn, "_draw_volume", lambda rng, central, sigma: 1_000_000)
        volume_neutral = all_rows()
        assert [r.close_kobo for r in baseline_rows] == [r.close_kobo for r in volume_neutral]

    def test_parse_is_a_real_parse_of_the_payload(self):
        adapter = SyntheticAdapter()
        payload = adapter.fetch(adapter_request(adapter))
        parsed = list(adapter.parse(payload))
        generated = syn.generate_rows()
        assert len(parsed) == len(generated)
        for left, right in zip(parsed, generated):
            assert left.instrument_id == right.instrument_id
            assert left.session_date == right.session_date
            assert left.close_kobo == right.close_kobo
            assert left.volume_shares == right.volume_shares
            assert left.quality_flags == right.quality_flags
            assert left.source_ref == f"synthetic://DEMO/{right.session_date.isoformat()}"
            assert left.snapshot_id == ""  # ingest binds it to the snapshot

    def test_request_narrows_rows_but_not_snapshot_bytes(self):
        adapter = SyntheticAdapter()
        window = syn.synthetic_window()
        narrow = FetchRequest(
            provider="liquidity_research_synthetic",
            instrument_ids=(syn.SYNTHETIC_INSTRUMENT_ID,),
            start=window.start,
            end=window.start,
        )
        payload = adapter.fetch(narrow)
        assert len(list(adapter.parse(payload))) == 1
        assert len(list(adapter.parse(adapter.fetch(adapter.default_request())))) == 52
        assert len(payload.raw_bytes) == len(adapter.fetch(adapter.default_request()).raw_bytes)


# ------------------------------------------------------------------ adjustment basis
def _row_adjustment_ok(row) -> bool:
    if row.close_kobo is None:
        return row.raw_close_kobo is None
    return row.close_kobo == round_half_up(Fraction(row.raw_close_kobo) * row.adjustment_factor)


def _boundary_ratios(profile: SyntheticProfile) -> tuple[Fraction, Fraction, Fraction]:
    rows = all_rows(profile)
    index = PRE + syn.SPLIT_EFFECTIVE_SESSION - 2  # last row before the boundary
    before, after = rows[index], rows[index + 1]
    price_ratio = Fraction(before.close_kobo, after.close_kobo)
    volume_ratio = Fraction(after.volume_shares, before.volume_shares)
    value_ratio = Fraction(after.traded_value_kobo, before.traded_value_kobo)
    return price_ratio, volume_ratio, value_ratio


class TestSplitAdjustedProfile:
    def test_factor_changes_once_at_the_boundary(self):
        rows = all_rows(SyntheticProfile.SPLIT_ADJUSTED)
        factors = [r.adjustment_factor for r in rows]
        assert set(factors) == {Fraction(1), Fraction(1, 2)}
        boundary = PRE + syn.SPLIT_EFFECTIVE_SESSION - 1
        assert factors[:boundary] == [Fraction(1)] * boundary
        assert factors[boundary:] == [Fraction(1, 2)] * len(factors[boundary:])

    def test_every_row_satisfies_adjusted_equals_raw_times_factor(self):
        for profile in SyntheticProfile:
            rows = all_rows(profile)
            assert all(_row_adjustment_ok(r) for r in rows), profile.value

    def test_price_volume_and_value_are_consistent(self):
        price_ratio, volume_ratio, value_ratio = _boundary_ratios(SyntheticProfile.SPLIT_ADJUSTED)
        assert abs(price_ratio - 2) < Fraction(1, 10)  # price halved at the boundary
        assert abs(volume_ratio - 2) < Fraction(1, 2)  # volume restated on the new share count
        assert abs(value_ratio - 1) < Fraction(1, 2)  # traded value is split-invariant

    def test_split_preserves_the_six_stage_table(self):
        for profile in (
            SyntheticProfile.SPLIT_ADJUSTED,
            SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_VALUE_STALE,
        ):
            rows = replay_rows(profile)
            assert rows[20:24] and all(r.volume_shares == 0 for r in rows[20:24])
            assert rows[24].volume_shares == 6_000_000 * 2  # post-split share count
            assert rows[25].volume_shares is None
            assert [r.close_kobo for r in rows][24] == round_half_up(Fraction(1410) * Fraction(1, 2))
        # the price-only corruption leaves the spike volume on the pre-split basis
        rows = replay_rows(SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY)
        assert rows[24].volume_shares == 6_000_000
        assert rows[24].close_kobo == round_half_up(Fraction(1410) * Fraction(1, 2))

    def test_registry_serves_every_profile(self):
        for profile in SyntheticProfile:
            adapter = get_adapter(f"synthetic:{profile.value.lower()}")
            assert isinstance(adapter, SyntheticAdapter)
            assert adapter.profile is profile
            assert adapter.adapter_id == f"synthetic:{profile.value.lower()}"


class TestCorruptProfilesBreakExactlyOneField:
    def _broken_fields(self, profile: SyntheticProfile) -> list[str]:
        """Validation-style ratio check across the split boundary (docs section)."""
        price_ratio, volume_ratio, value_ratio = _boundary_ratios(profile)
        broken = []
        if not (Fraction(12, 10) < price_ratio < Fraction(28, 10)):  # expect ~f = 2
            broken.append("close_kobo")
        if not (Fraction(12, 10) < volume_ratio < Fraction(28, 10)):  # expect ~f = 2
            broken.append("volume_shares")
        if not (Fraction(6, 10) < value_ratio < Fraction(14, 10)):  # expect ~1
            broken.append("traded_value_kobo")
        return broken

    def test_clean_profile_breaks_nothing(self):
        assert self._broken_fields(SyntheticProfile.SPLIT_ADJUSTED) == []

    def test_price_only_corruption_breaks_only_volume(self):
        assert self._broken_fields(SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY) == [
            "volume_shares"
        ]

    def test_stale_value_corruption_breaks_only_traded_value(self):
        assert self._broken_fields(SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_VALUE_STALE) == [
            "traded_value_kobo"
        ]

    def test_corruptions_are_visible_in_the_rows(self):
        clean = all_rows(SyntheticProfile.SPLIT_ADJUSTED)
        price_only = all_rows(SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY)
        stale_value = all_rows(SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_VALUE_STALE)
        index = PRE + syn.SPLIT_EFFECTIVE_SESSION - 1
        assert price_only[index].volume_shares == clean[index].volume_shares // 2
        assert stale_value[index].volume_shares == clean[index].volume_shares
        assert stale_value[index].traded_value_kobo == 2 * clean[index].traded_value_kobo


# ------------------------------------------------------------------------ CSV parse
class TestCsvPayload:
    def test_roundtrip_through_csv_preserves_every_field(self):
        for profile in SyntheticProfile:
            adapter = SyntheticAdapter(profile)
            payload = adapter.fetch(adapter_request(adapter))
            parsed = list(adapter.parse(payload))
            generated = syn.generate_rows(profile)
            assert len(parsed) == len(generated)
            for left, right in zip(parsed, generated):
                assert left == right.__class__(**{**right.__dict__, "source_ref": left.source_ref})

    def test_header_carries_every_column(self):
        adapter = SyntheticAdapter()
        payload = adapter.fetch(adapter_request(adapter))
        header = payload.raw_bytes.decode("utf-8").splitlines()[0].split(",")
        assert header == list(syn.CSV_COLUMNS)

    def test_missing_session_serialises_as_empty_cells(self):
        adapter = SyntheticAdapter()
        payload = adapter.fetch(adapter_request(adapter))
        text = payload.raw_bytes.decode("utf-8")
        missing_line = text.splitlines()[PRE + syn.MISSING_SESSION]
        assert missing_line.count(",,") >= 1

    def test_float_text_is_rejected(self):
        with pytest.raises(ValueError):
            syn.rows_from_csv_bytes(
                b"instrument_id,session_date,close_kobo,volume_shares\nA,2026-01-05,1200.5,1000\n",
                SyntheticProfile.DEMO,
            )

    def test_missing_required_column_raises(self):
        with pytest.raises(ValueError):
            syn.rows_from_csv_bytes(
                b"instrument_id,session_date\nA,2026-01-05\n", SyntheticProfile.DEMO
            )

    def test_empty_volume_is_not_zero(self):
        rows = syn.rows_from_csv_bytes(
            b"instrument_id,session_date,close_kobo,volume_shares\nA,2026-01-05,1200,\n",
            SyntheticProfile.DEMO,
        )
        assert rows[0].volume_shares is None
        assert rows[0].close_kobo == 1200


# ------------------------------------------------------------------ stage coverage
class TestStageLabels:
    def test_every_stage_is_reachable(self):
        labels = {syn.session_stage(t) for t in range(-PRE + 1, T + 1)}
        assert labels == {
            "pre_start",
            "stage1_active",
            "stage2_decline",
            "stage3_no_trade",
            "stage4_spike",
            "stage5_missing",
            "stage6_recovery",
        }

    def test_central_trend_is_documented_for_every_stage(self):
        assert syn.volume_central_shares(-1) == 1_800_000
        assert syn.volume_central_shares(1) == 2_000_000
        assert syn.volume_central_shares(20) == 400_000
        assert syn.volume_central_shares(21) == 0
        assert syn.volume_central_shares(25) == 6_000_000
        assert syn.volume_central_shares(26) is None
        assert syn.volume_central_shares(40) == 900_000

    def test_prices_are_derived_without_floats(self):
        """Exact Fraction arithmetic: the rounding helper is the only conversion."""
        assert round_half_up(Fraction(1200) * Fraction(1003, 1000)) == 1204
        assert syn.price_central_kobo(2) == 1204
        assert syn.price_central_kobo(20) == 1320
        assert syn.price_central_kobo(40) == 1260
        assert math.isclose(float(syn.PRICE_DRIFT_PER_SESSION), 0.003)