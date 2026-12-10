"""Tests for exact arithmetic. Every case is an integer/Fraction case; no float appears."""

from fractions import Fraction

import pytest

from liquidity.exact import (
    exceeds_alpha,
    floor_div,
    fraction_from_str,
    fraction_to_str,
    median_fraction,
    participation_ratio,
    round_half_up,
)


class TestFloorDiv:
    def test_positive_floor(self):
        assert floor_div(7, 2) == 3

    def test_negative_floor_is_true_floor(self):
        assert floor_div(-7, 2) == -4  # not -3: Python // floors

    def test_zero_denominator_raises(self):
        with pytest.raises(ZeroDivisionError):
            floor_div(1, 0)


class TestRoundHalfUp:
    def test_ties_away_from_zero_positive(self):
        assert round_half_up(Fraction(1, 2)) == 1

    def test_ties_away_from_zero_negative(self):
        assert round_half_up(Fraction(-1, 2)) == -1

    def test_rounds_down_below_half(self):
        assert round_half_up(Fraction(1, 4)) == 0

    def test_rounds_up_above_half(self):
        assert round_half_up(Fraction(3, 4)) == 1

    def test_rejects_float_argument(self):
        with pytest.raises(TypeError):
            round_half_up(0.5)  # type: ignore[arg-type]


class TestMedianFraction:
    def test_odd_count(self):
        assert median_fraction([3, 1, 2]) == Fraction(2)

    def test_even_count_is_exact_mean_of_middles(self):
        assert median_fraction([1, 2, 3, 4]) == Fraction(5, 2)

    def test_empty_returns_none(self):
        assert median_fraction([]) is None

    def test_zeros_included_when_present(self):
        assert median_fraction([0, 0, 5, 5]) == Fraction(5, 2)


class TestParticipationRatio:
    def test_none_when_volume_missing(self):
        assert participation_ratio(10, None) is None

    def test_none_when_volume_zero(self):
        assert participation_ratio(0, 0) is None

    def test_ratio_is_exact(self):
        assert participation_ratio(10, 5) == Fraction(2)


class TestFractionCodec:
    def test_roundtrip(self):
        assert fraction_from_str(fraction_to_str(Fraction(20, 60))) == Fraction(1, 3)

    def test_rejects_decimal_text(self):
        with pytest.raises(ValueError):
            fraction_from_str("3.5")

    def test_rejects_scientific_text(self):
        with pytest.raises(ValueError):
            fraction_from_str("1e3")

    def test_rejects_missing_denominator(self):
        with pytest.raises(ValueError):
            fraction_from_str("3")


class TestExceedsAlpha:
    def test_at_cap_is_not_a_breach(self):
        assert not exceeds_alpha(100, 1000, Fraction(1, 10))

    def test_above_cap_is_a_breach(self):
        assert exceeds_alpha(101, 1000, Fraction(1, 10))

    def test_zero_allocated_is_never_a_breach(self):
        assert not exceeds_alpha(0, 0, Fraction(1, 10))

    def test_positive_into_zero_volume_is_a_breach(self):
        assert exceeds_alpha(1, 0, Fraction(1, 10))

    def test_positive_into_missing_volume_is_a_breach(self):
        assert exceeds_alpha(1, None, Fraction(1, 10))