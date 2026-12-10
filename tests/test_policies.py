"""Tests for the four frozen policies (docs/contracts.md section 4, ADR-1/ADR-3)."""

from datetime import date
from fractions import Fraction

import pytest

from liquidity.exact import median_fraction
from liquidity.policies import (
    BlockCode,
    DecisionInput,
    ExPostInput,
    PolicyParams,
    SessionObservation,
    build_equal_share_schedule,
    trailing_capacity,
)
from liquidity.policies.adaptive_trailing import AdaptiveTrailingPolicy
from liquidity.policies.equal_share import EqualSharePolicy
from liquidity.policies.historical_capacity import HistoricalCapacityPolicy
from liquidity.policies.realized_volume import RealizedVolumePolicy

D0 = date(2026, 1, 5)


def obs(index: int, volume: int | None, flags: tuple[str, ...] = ("ok",)) -> SessionObservation:
    return SessionObservation(
        session_index=index,
        session_date=date(2026, 1, 4 + index),
        volume_shares=volume,
        close_kobo=1_200,
        quality_flags=flags,
        usable=("missing_row" not in flags and "suspended_session" not in flags),
    )


def input_for(prior: tuple[SessionObservation, ...], t: int, remaining: int = 10**9, **kw) -> DecisionInput:
    return DecisionInput(
        t=t, remaining=remaining, prior=prior, pre_start_capacity=kw.get("pre_start_capacity"), schedule=kw.get("schedule")
    )


class TestEqualShare:
    def test_remainder_lands_on_earliest_sessions(self):
        schedule = build_equal_share_schedule(order_shares=100, sessions=3)
        assert schedule == (34, 33, 33)  # 99 + 1 remainder -> earliest session

    def test_remainder_stays_deterministic_for_large_numbers(self):
        schedule = build_equal_share_schedule(order_shares=8_000_000, sessions=30)
        assert sum(schedule) == 8_000_000
        assert schedule[0] == 266_667
        assert schedule[29] == 266_666

    def test_schedule_is_exactly_s_sessions(self):
        policy = EqualSharePolicy(PolicyParams(policy_id="EW", sessions=5))
        d = DecisionInput(t=6, remaining=10**9, prior=(), pre_start_capacity=None, schedule=(1, 2, 3, 4, 5))
        assert policy.decide(d).allocated_shares == 0  # schedule expired (ADR-1)

    def test_halts_on_confirmed_no_trade_is_false(self):
        assert EqualSharePolicy(PolicyParams(policy_id="EW", sessions=5)).halts_on_confirmed_no_trade is False

    def test_proposes_regardless_of_prior_volume(self):
        policy = EqualSharePolicy(PolicyParams(policy_id="EW", sessions=2))
        d = DecisionInput(t=1, remaining=10**9, prior=(), pre_start_capacity=None, schedule=(500_000, 500_000))
        assert policy.decide(d).allocated_shares == 500_000  # posture: volume-blind


class TestHistoricalCapacity:
    def make(self) -> HistoricalCapacityPolicy:
        return HistoricalCapacityPolicy(PolicyParams(policy_id="HC"))

    def test_uses_only_pre_start_capacity(self):
        # prior volumes are deliberately huge; HC must ignore them entirely
        prior = tuple(obs(i, 9_000_000) for i in range(1, 6))
        d = input_for(prior, t=6, pre_start_capacity=204_835)
        assert self.make().decide(d).allocated_shares == 204_835

    def test_empty_pre_start_is_insufficient_history(self):
        d = input_for((), t=1, pre_start_capacity=None)
        decision = self.make().decide(d)
        assert decision.block == BlockCode.INSUFFICIENT_HISTORY
        assert decision.allocated_shares == 0


class TestAdaptiveTrailing:
    def make(self, **kw) -> AdaptiveTrailingPolicy:
        defaults = dict(policy_id="AT", kappa=Fraction(1, 10), window=5, min_prior=1)
        defaults.update(kw)
        return AdaptiveTrailingPolicy(PolicyParams(**defaults))

    def test_null_excluded_zero_included(self):
        prior = (obs(1, None), obs(2, 0), obs(3, 0), obs(4, 0), obs(5, 6_000_000))
        capacity, sample = trailing_capacity(prior, window=5, min_prior=1, kappa=Fraction(1, 10))
        # population is [0, 0, 0, 6_000_000]; median = 0 -> the spike is invisible (ADR-3)
        assert sample == 4
        assert capacity == 0

    def test_capacity_matches_independent_median(self):
        prior = tuple(obs(i, v) for i, v in enumerate([100, 200, 300, 400, 500], start=1))
        capacity, sample = trailing_capacity(prior, window=5, min_prior=1, kappa=Fraction(1, 10))
        assert sample == 5
        assert capacity == median_fraction([100, 200, 300, 400, 500]) * Fraction(1, 10) // 1

    def test_insufficient_history_blocks(self):
        policy = self.make(min_prior=3, window=5)
        d = input_for((obs(1, 1_000_000),), t=2)
        decision = policy.decide(d)
        assert decision.block == BlockCode.INSUFFICIENT_HISTORY

    def test_window_limits_to_trailing_sessions(self):
        prior = (obs(1, 50), obs(2, 60), obs(3, 70), obs(4, 80), obs(5, 90), obs(6, 10**9))
        d = input_for(prior, t=7)
        # window=3 sees only (80, 90, 10**9): median = 90, x kappa(1/10) = 9
        assert self.make(window=3).decide(d).capacity_used == 9


class TestRealizedVolume:
    def make(self, alpha=Fraction(1, 10)) -> RealizedVolumePolicy:
        return RealizedVolumePolicy(PolicyParams(policy_id="RV", alpha=alpha))

    def test_ex_post_flag(self):
        assert self.make().ex_post is True

    def test_pre_session_decide_raises(self):
        with pytest.raises(TypeError):
            self.make().decide(input_for((), t=1))

    def test_uses_final_volume(self):
        d = ExPostInput(t=1, remaining=10**9, final_volume=2_000_000, quality_flags=("ok",))
        assert self.make().decide_ex_post(d).allocated_shares == 200_000

    def test_missing_volume_blocks(self):
        d = ExPostInput(t=1, remaining=10**9, final_volume=None, quality_flags=("missing_row",))
        assert self.make().decide_ex_post(d).block == BlockCode.MISSING_VOLUME

    def test_zero_volume_blocks(self):
        d = ExPostInput(t=1, remaining=10**9, final_volume=0, quality_flags=("zero_volume",))
        assert self.make().decide_ex_post(d).block == BlockCode.CONFIRMED_NO_TRADE