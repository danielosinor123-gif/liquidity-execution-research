"""Exact arithmetic primitives. No float ever enters stored money, shares, or ratios.

Money is integer kobo, quantities are whole shares, and ratios are
fractions.Fraction. Floats are rejected explicitly where they could enter the
system (see fraction_from_str).
"""

from __future__ import annotations

from fractions import Fraction
from typing import Sequence


def floor_div(numerator: int, denominator: int) -> int:
    """Exact floor division for signed integers (Python int // already floors)."""
    if denominator == 0:
        raise ZeroDivisionError("floor_div: denominator must be non-zero")
    return numerator // denominator


def round_half_up(value: Fraction) -> int:
    """Round a Fraction to the nearest integer, ties away from zero. Never touches float."""
    if not isinstance(value, Fraction):
        raise TypeError(f"round_half_up expects Fraction, got {type(value).__name__}")
    num, den = value.numerator, value.denominator
    if num >= 0:
        return (2 * num + den) // (2 * den)
    return -((-2 * num + den) // (2 * den))


def median_fraction(values: Sequence[int | Fraction]) -> Fraction | None:
    """Exact median. Even count -> mean of the two middle values (exact). Empty -> None.

    Ordering is by exact value, never float.
    """
    if not values:
        return None
    vals = sorted(Fraction(v) for v in values)
    n = len(vals)
    mid = n // 2
    if n % 2 == 1:
        return vals[mid]
    return (vals[mid - 1] + vals[mid]) / 2


def participation_ratio(allocated: int, volume: int | None) -> Fraction | None:
    """Allocation as a fraction of session volume.

    None when volume is missing or non-positive. Absence of data is never
    reported as zero participation.
    """
    if volume is None or volume <= 0:
        return None
    return Fraction(allocated, volume)


def fraction_to_str(value: Fraction) -> str:
    """Canonical "num/den" text, reduced, denominator > 0."""
    f = Fraction(value)
    if f.denominator < 0:
        f = Fraction(-f.numerator, -f.denominator)
    return f"{f.numerator}/{f.denominator}"


def fraction_from_str(text: str) -> Fraction:
    """Inverse of fraction_to_str. Rejects decimal text outright: floats cannot enter here."""
    s = text.strip()
    if "." in s or "e" in s.lower():
        raise ValueError(f"fraction_from_str rejects float text: {text!r}")
    if "/" not in s:
        raise ValueError(f'fraction_from_str expects "num/den": {text!r}')
    num_s, _, den_s = s.partition("/")
    try:
        num, den = int(num_s), int(den_s)
    except ValueError as exc:
        raise ValueError(f"fraction_from_str expects integers: {text!r}") from exc
    if den == 0:
        raise ValueError(f"fraction_from_str: denominator must be non-zero: {text!r}")
    return Fraction(num, den)


def exceeds_alpha(allocated: int, volume: int | None, alpha: Fraction) -> bool:
    """True when allocated exceeds alpha * volume (a participation breach).

    volume is None or <= 0 with allocated > 0 is a breach: the proposal has no
    supported liquidity basis.
    """
    if volume is None or volume <= 0:
        return allocated > 0
    return Fraction(allocated, volume) > alpha