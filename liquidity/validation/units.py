"""Unit checks: the declared units must be the units the rows are actually in.

Money is integer kobo (contracts section 1). Two things can go wrong and both
are detectable:

  1. the source *declares* a unit that is not kobo -- a naira declaration is a
     conflict, never a conversion we perform;
  2. the rows are internally inconsistent by a large factor, which is what a
     naira/kobo mix-up looks like from inside the data:
     ``traded_value_kobo / volume_shares`` is the implied average price in kobo
     and it must be the same order of magnitude as ``close_kobo``.

The second signal is gated on the declared adjustment basis: only when price
and volume are expressed on the same basis is the implied average price
comparable to the close. A small disagreement is a warning (an intraday VWAP can
legitimately sit away from the close); a factor-of-ten disagreement is a unit
conflict and a rejection.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction
from typing import Any, Iterable, Sequence

from .issues import (
    FLAG_UNIT_CONFLICT,
    CheckResult,
    RowDecision,
    Severity,
    ValidationIssue,
    row_field,
)
from .options import MONEY_UNIT, SHARE_UNIT, ValidationOptions

#: An implied average price at least this many times away from the close is a
#: unit conflict rather than a noisy VWAP.
UNIT_CONFLICT_FACTOR = Fraction(10, 1)

_MONEY_KEYS = ("money", "money_kobo", "kobo")
_VOLUME_KEYS = ("volume_shares", "volume", "shares")
#: Bases in which price and volume share a basis, so value/volume is comparable
#: to the adjusted close.
SAME_BASIS_BASES = ("", "unadjusted", "price_volume", "price_volume_value")


def _int(row: Any, name: str) -> int | None:
    value = row_field(row, name)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _first(units: dict[str, str], keys: tuple[str, ...]) -> str:
    for key in keys:
        if key in units:
            return units[key]
    return ""


def _first_rows(rows: Iterable[Any]) -> list[tuple[str, object]]:
    """One (instrument, first session) pair per instrument, in first-seen order."""
    seen: dict[str, Any] = {}
    for row in rows:
        instrument_id = row_field(row, "instrument_id")
        session_date = row_field(row, "session_date")
        if isinstance(instrument_id, str) and instrument_id not in seen:
            seen[instrument_id] = session_date
    return [(iid, seen[iid]) for iid in seen]


def _pct(deviation: Fraction) -> str:
    scaled = deviation * 100
    if scaled.denominator == 1:
        return f"{scaled.numerator}%"
    return f"{scaled.numerator}/{scaled.denominator}%"


def detect_unit_conflict(
    rows: Sequence[Any],
    units: dict[str, str] | None = None,
    *,
    declared_basis: str = "price_volume_value",
    band: Fraction | None = None,
    treatment: str | None = None,
) -> CheckResult:
    """Declared-unit and implied-price scale checks over the rows."""
    declared = dict(units) if units else {}
    defaults = ValidationOptions()
    tolerance = band if band is not None else defaults.unit_band
    policy = treatment if treatment is not None else defaults.implied_price_treatment
    same_basis = declared_basis in SAME_BASIS_BASES

    issues: list[ValidationIssue] = []
    decisions: list[RowDecision] = []

    # --- what the source declares ---------------------------------------- #
    declared_money = _first(declared, _MONEY_KEYS)
    declared_shares = _first(declared, _VOLUME_KEYS)
    wrong: list[str] = []
    if declared_money and declared_money != MONEY_UNIT:
        wrong.append(f"money={declared_money!r} (money is integer kobo)")
    if declared_shares and declared_shares != SHARE_UNIT:
        wrong.append(f"volume_shares={declared_shares!r} (quantities are whole shares)")
    if wrong:
        for instrument_id, session_date in _first_rows(rows):
            detail = (
                f"declared units disagree with the frozen contract: {'; '.join(wrong)}; "
                "the platform never converts a unit, it rejects the dataset"
            )
            decision = RowDecision(
                instrument_id=instrument_id,
                session_date=session_date if isinstance(session_date, date) else date.min,
                field="units",
                reason_code="unit_conflict",
                policy="flag_only",
                detail=detail,
                code="declared_unit_conflict",
                flag=FLAG_UNIT_CONFLICT,
                dedupe_key=f"declared_unit_conflict|{instrument_id}",
            )
            issues.append(decision.as_issue())
            decisions.append(decision)

    # --- what the rows imply --------------------------------------------- #
    if same_basis:
        for position, row in enumerate(rows):
            instrument_id = row_field(row, "instrument_id")
            session_date = row_field(row, "session_date")
            if not isinstance(instrument_id, str) or not isinstance(session_date, date):
                continue
            close = _int(row, "close_kobo")
            volume = _int(row, "volume_shares")
            value = _int(row, "traded_value_kobo")
            if close is None or close <= 0 or volume is None or volume <= 0 or value is None:
                continue
            implied = Fraction(value, volume)
            price = Fraction(close)
            deviation = abs(implied / price - 1)
            if deviation <= tolerance:
                continue
            gross = implied > UNIT_CONFLICT_FACTOR * price or price > UNIT_CONFLICT_FACTOR * implied
            detail = (
                f"unit conflict: traded_value_kobo/volume_shares = {implied.numerator}/"
                f"{implied.denominator} kobo per share disagrees with close_kobo={close} by "
                f"{_pct(deviation)}; a factor near 100 means one field is in naira while the "
                "others are in kobo"
            )
            decision = RowDecision(
                instrument_id=instrument_id,
                session_date=session_date,
                field="traded_value_kobo",
                reason_code="unit_conflict",
                policy=policy,
                detail=detail,
                code="implied_price_unit_conflict",
                severity=Severity.REJECTION if gross else Severity.WARNING,
                flag=FLAG_UNIT_CONFLICT,
                position=position,
            )
            issues.append(decision.as_issue())
            decisions.append(decision)

    return CheckResult(issues=tuple(issues), decisions=tuple(decisions))