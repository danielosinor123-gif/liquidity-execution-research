"""The adjustment-basis check: the boundary ratio test.

A corporate action (a split) makes one field move and the others move with it,
or the series stops being comparable across the boundary. For a split factor
``f`` at boundary session ``B`` the ratios a validator sees are:

===========================  ==========================  ==========================
field                        ratio across the boundary   expected
===========================  ==========================  ==========================
``close_kobo``               ``close[B-1] / close[B]``   ``f`` or ``1``
``volume_shares``            ``volume[B] / volume[B-1]`` ``f`` or ``1``
``traded_value_kobo``        ``value[B] / value[B-1]``   ``1``: a split leaves
                                                        traded value invariant
close vs raw close           ``close == round_half_up(  holds for every row that
                             raw_close * factor)``      carries a raw close and
                                                        a factor
===========================  ==========================  ==========================

``f`` is the magnitude of the ``adjustment_factor`` change at the boundary, so
it is the same number whichever direction the source expresses the adjustment
in. Which of ``f`` / ``1`` a field must show depends on the declared basis:

===========================  ==========================  ==========================
declared basis               price      volume     meaning
===========================  ==========================  ==========================
``unadjusted``               ``f``      ``f``      nothing restated: both
                                                     fields as traded
``price_only``               ``f``/``1`` ``f``      price restated (either
                                                     direction), volume not
``price_volume_value``       ``f``      ``f``      every field restated on the
                                              /``1`` post-split basis, or every
                                                     field back-adjusted to the
                                                     pre-split basis
===========================  ==========================  ==========================

``price_volume_value`` admits both restatement directions because they are the
same statement ("the split was propagated to every field"); validation picks
the direction the rows actually follow and rejects the field that does not
follow it. A ratio further than ``adjustment_band`` (default +-40%) from the
expectation is a REJECTION naming the field, the boundary session date and the
expected vs observed values. Nothing is corrected: the offending value is
quarantined and the ledger detail keeps the observed number.

This runs inside ``validate``, therefore before any policy can touch the data.

The boundary is detected from ``adjustment_factor`` changes in the rows, which
is the frozen source of truth for a corporate action. When the source supplies
no factors at all, a boundary is only inferred from a price *and* volume jump of
the same magnitude -- the signature of an unadjusted split -- so a lone noisy
move never becomes a corporate action.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Any, Iterable, Sequence

from ..exact import fraction_to_str, round_half_up
from .issues import (
    FLAG_CORPORATE_ACTION_PENDING,
    FLAG_STALE_ADJUSTMENT,
    CheckResult,
    RowDecision,
    Severity,
    ValidationIssue,
    row_field,
)
from .schema import as_fraction

DEFAULT_BAND = Fraction(2, 5)

#: Fields the ratio test covers, in report order.
PRICE_FIELD = "close_kobo"
VOLUME_FIELD = "volume_shares"
VALUE_FIELD = "traded_value_kobo"

_ONE = Fraction(1)


def expected_patterns(declared_basis: str, split_factor: Fraction) -> tuple[tuple[Fraction, ...], ...]:
    """Admissible (price, volume, value) ratio expectations for a declared basis.

    Returns at least one pattern; ``price_volume_value`` and ``price_only``
    admit both restatement directions because a source may restate the rows on
    either side of the corporate action.
    """
    f = split_factor
    if declared_basis in ("price_volume_value", "price_volume", ""):
        return ((f, f, _ONE), (_ONE, _ONE, _ONE))
    if declared_basis == "price_only":
        return ((f, f, _ONE), (_ONE, f, _ONE))
    if declared_basis == "unadjusted":
        return ((f, f, _ONE),)
    raise ValueError(f"unsupported declared adjustment basis: {declared_basis!r}")


@dataclass(frozen=True)
class AdjustmentBoundary:
    """One corporate action: the last session before it and the first after it."""

    instrument_id: str
    session_date: date
    previous_date: date
    split_factor: Fraction
    detected_from: str
    factor_ratio: Fraction = _ONE
    factor_before: Fraction | None = None
    factor_after: Fraction | None = None

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "instrument_id": self.instrument_id,
            "session_date": self.session_date.isoformat(),
            "previous_date": self.previous_date.isoformat(),
            "split_factor": fraction_to_str(self.split_factor),
            "factor_ratio": fraction_to_str(self.factor_ratio),
            "detected_from": self.detected_from,
        }


def _group(rows: Iterable[Any]) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = {}
    for row in rows:
        instrument_id = row_field(row, "instrument_id")
        session_date = row_field(row, "session_date")
        if not isinstance(instrument_id, str) or not isinstance(session_date, date):
            continue
        grouped.setdefault(instrument_id, []).append(row)
    for instrument_id in grouped:
        grouped[instrument_id].sort(key=lambda r: row_field(r, "session_date"))
    return grouped


def _factor(row: Any) -> Fraction | None:
    return as_fraction(row_field(row, "adjustment_factor"))


def _int(row: Any, name: str) -> int | None:
    value = row_field(row, name)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _ratio(numerator: Any, denominator: Any) -> Fraction | None:
    """Exact ``numerator / denominator``; None when either side is not a number."""
    num = numerator if isinstance(numerator, int) else None
    den = denominator if isinstance(denominator, int) else None
    if num is None or den is None or isinstance(num, bool) or isinstance(den, bool):
        return None
    if num == 0 or den == 0:
        return None
    return Fraction(num, den)


def _magnitude(value: Fraction) -> Fraction:
    """The size of a factor change, direction-free: a 2-for-1 split is 2 either way."""
    if value < 0:
        value = -value
    if value == 0:
        return _ONE
    return value if value >= 1 else 1 / value


def _split_candidates() -> tuple[Fraction, ...]:
    """Simple split ratios (2..20 and their reciprocals)."""
    candidates: list[Fraction] = []
    for n in range(2, 21):
        candidates.append(Fraction(n))
        candidates.append(Fraction(1, n))
    return tuple(candidates)


def _matches(value: Fraction, expected: Fraction, band: Fraction) -> bool:
    return abs(value / expected - 1) <= band


def _fmt(value: Fraction) -> str:
    return fraction_to_str(value)


def _fmt_ratio(ratio: Fraction, places: int = 2) -> str:
    """Readable exact rendering: integers as integers, other ratios to 2 places."""
    if ratio.denominator == 1:
        return str(ratio.numerator)
    scaled = ratio * (10**places)
    units = scaled.numerator // scaled.denominator
    whole = units // (10**places)
    digits = units % (10**places)
    return f"{whole}.{digits:0{places}d}"


def _pct(deviation: Fraction) -> str:
    scaled = deviation * 100
    if scaled.denominator == 1:
        return f"{scaled.numerator}%"
    return f"{_fmt(scaled)}%"


def _deviation(observed: Fraction, expected: Fraction) -> Fraction:
    return abs(observed / expected - 1)


def detect_boundaries(
    rows: Sequence[Any], band: Fraction = DEFAULT_BAND
) -> tuple[AdjustmentBoundary, ...]:
    """Corporate-action boundaries, per instrument, in session order."""
    boundaries: list[AdjustmentBoundary] = []
    candidates = _split_candidates()
    for instrument_id, seq in _group(rows).items():
        factors = [_factor(row) for row in seq]
        seen_factors: set[Fraction] = set()
        if factors and factors[0] is not None:
            seen_factors.add(factors[0])
        for index in range(1, len(seq)):
            previous, current = seq[index - 1], seq[index]
            previous_date = row_field(previous, "session_date")
            current_date = row_field(current, "session_date")
            factor_before, factor_after = factors[index - 1], factors[index]
            if factor_before is not None or factor_after is not None:
                if (
                    factor_before is not None
                    and factor_after is not None
                    and factor_before != factor_after
                    and factor_before != 0
                ):
                    ratio = factor_after / factor_before
                    if factor_after in seen_factors:
                        # The factor returns to a regime the series already
                        # left: staleness, not a new corporate action. The
                        # ratio checks below would reject a consistent series
                        # for an action that never happened; the stale checker
                        # flags the rows instead.
                        continue
                    seen_factors.add(factor_after)
                    boundaries.append(
                        AdjustmentBoundary(
                            instrument_id=instrument_id,
                            session_date=current_date,
                            previous_date=previous_date,
                            split_factor=_magnitude(ratio),
                            detected_from="adjustment_factor",
                            factor_ratio=ratio,
                            factor_before=factor_before,
                            factor_after=factor_after,
                        )
                    )
                continue
            # No factors at all: only a price AND volume jump of the same
            # magnitude is the signature of an unadjusted split.
            price_ratio = _ratio(
                _int(previous, PRICE_FIELD), _int(current, PRICE_FIELD)
            )
            volume_ratio = _ratio(
                _int(current, VOLUME_FIELD), _int(previous, VOLUME_FIELD)
            )
            if price_ratio is None or volume_ratio is None:
                continue
            for candidate in candidates:
                if _matches(price_ratio, candidate, band) and _matches(
                    volume_ratio, candidate, band
                ):
                    boundaries.append(
                        AdjustmentBoundary(
                            instrument_id=instrument_id,
                            session_date=current_date,
                            previous_date=previous_date,
                            split_factor=_magnitude(candidate),
                            detected_from="price_volume_discontinuity",
                            factor_ratio=candidate,
                        )
                    )
                    break
    return tuple(boundaries)


def check_adjustment_basis(
    rows: Sequence[Any],
    declared_basis: str,
    declared_units: dict[str, str] | None = None,
    *,
    adjustment_band: Fraction | None = None,
    treatment: str | None = None,
) -> CheckResult:
    """Boundary ratio test + per-row adjusted-close identity + stale factors.

    Returns a ``CheckResult``: iterating it yields the issues and
    ``.decisions`` carries the row-level ledger entries.
    """
    band = adjustment_band if adjustment_band is not None else DEFAULT_BAND
    policy = treatment if treatment is not None else "quarantine_value"
    units = dict(declared_units) if declared_units else {}
    money_unit = units.get("money", units.get("money_kobo", "")) or "kobo"
    unit_note = f"declared units money={money_unit}"
    basis_label = declared_basis or "price_volume_value"

    issues: list[ValidationIssue] = []
    decisions: list[RowDecision] = []
    rejected_fields: set[str] = set()
    grouped = _group(rows)

    for boundary in detect_boundaries(rows, band):
        seq = grouped[boundary.instrument_id]
        index = next(
            i for i, r in enumerate(seq) if row_field(r, "session_date") == boundary.session_date
        )
        previous, current = seq[index - 1], seq[index]
        f = boundary.split_factor
        previous_date = boundary.previous_date.isoformat()
        current_date = boundary.session_date.isoformat()

        observed_ratios = {
            PRICE_FIELD: _ratio(_int(previous, PRICE_FIELD), _int(current, PRICE_FIELD)),
            VOLUME_FIELD: _ratio(_int(current, VOLUME_FIELD), _int(previous, VOLUME_FIELD)),
            VALUE_FIELD: _ratio(_int(current, VALUE_FIELD), _int(previous, VALUE_FIELD)),
        }
        patterns = expected_patterns(declared_basis, f)

        def score(pattern: tuple[Fraction, ...]) -> Fraction:
            total = Fraction(0)
            for position, (field, observed) in enumerate(observed_ratios.items()):
                if observed is None:
                    continue
                total += _deviation(observed, pattern[position])
            return total

        pattern = min(patterns, key=score)
        expected = dict(zip(observed_ratios.keys(), pattern))

        for field, observed in observed_ratios.items():
            if observed is None or field in rejected_fields:
                continue
            deviation = _deviation(observed, expected[field])
            if deviation <= band:
                continue
            if field == PRICE_FIELD:
                detail = (
                    f"adjustment basis conflict: close_kobo ratio "
                    f"close[{previous_date}]/close[{current_date}] = "
                    f"{_fmt_ratio(observed)}x but the declared basis {basis_label} expects "
                    f"{_fmt_ratio(expected[field])}x for a {_fmt(f)} corporate action at "
                    f"boundary session {current_date} (detected from "
                    f"{boundary.detected_from}; deviation {_pct(deviation)}); {unit_note}"
                )
                code = "adjustment_basis_price"
            elif field == VOLUME_FIELD:
                detail = (
                    f"adjustment basis conflict: volume_shares ratio "
                    f"volume[{current_date}]/volume[{previous_date}] = "
                    f"{_fmt_ratio(observed)}x but the declared basis {basis_label} expects "
                    f"{_fmt_ratio(expected[field])}x for a {_fmt(f)} corporate action at "
                    f"boundary session {current_date} (detected from "
                    f"{boundary.detected_from}; deviation {_pct(deviation)}); {unit_note}"
                )
                code = "adjustment_basis_volume"
            else:
                detail = (
                    f"adjustment basis conflict: traded_value_kobo ratio "
                    f"value[{current_date}]/value[{previous_date}] = "
                    f"{_fmt_ratio(observed)}x but the declared basis {basis_label} expects "
                    f"{_fmt_ratio(expected[field])}x because traded value is invariant under a "
                    f"{_fmt(f)} split, at boundary session {current_date} (detected from "
                    f"{boundary.detected_from}; deviation {_pct(deviation)}); {unit_note}"
                )
                code = "adjustment_basis_value"
            _reject(
                issues,
                decisions,
                rejected_fields,
                instrument_id=boundary.instrument_id,
                session_date=boundary.session_date,
                field=field,
                code=code,
                policy=policy,
                detail=detail,
            )

        # The implied average price (``traded_value_kobo / volume_shares``) is
        # not re-tested here: with the price and volume ratios checked above it
        # can only deviate as far as the value ratio already does, so a second
        # signal would restate the same finding. The independent implied-price
        # check (a naira/kobo confusion) lives in units.detect_unit_conflict.

    identity = check_adjustment_identity(rows, treatment=policy)
    issues.extend(identity.issues)
    decisions.extend(identity.decisions)
    stale = check_stale_adjustment(rows)
    issues.extend(stale.issues)
    decisions.extend(stale.decisions)

    return CheckResult(issues=tuple(issues), decisions=tuple(decisions))


def _reject(
    issues: list[ValidationIssue],
    decisions: list[RowDecision],
    rejected_fields: set[str],
    *,
    instrument_id: str,
    session_date: date,
    field: str,
    code: str,
    policy: str,
    detail: str,
) -> None:
    rejected_fields.add(field)
    decision = RowDecision(
        instrument_id=instrument_id,
        session_date=session_date,
        field=field,
        reason_code="adjustment_basis",
        policy=policy,
        detail=detail,
        code=code,
        flag=FLAG_CORPORATE_ACTION_PENDING,
    )
    issues.append(decision.as_issue())
    decisions.append(decision)


def check_adjustment_identity(
    rows: Sequence[Any], treatment: str = "quarantine_value"
) -> CheckResult:
    """``close_kobo == round_half_up(raw_close_kobo * adjustment_factor)``.

    One issue per (instrument, factor group) so a mis-scaled block of rows is
    reported once, naming the first offending row and the block size.
    """
    issues: list[ValidationIssue] = []
    decisions: list[RowDecision] = []
    offending_by_group: dict[tuple[str, Fraction], list[Any]] = {}
    for row in rows:
        raw_close = row_field(row, "raw_close_kobo")
        factor = _factor(row)
        close = row_field(row, "close_kobo")
        instrument_id = row_field(row, "instrument_id")
        session_date = row_field(row, "session_date")
        if raw_close is None or factor is None or close is None:
            continue
        if not isinstance(instrument_id, str) or not isinstance(session_date, date):
            continue
        if round_half_up(Fraction(raw_close) * factor) != close:
            offending_by_group.setdefault((instrument_id, factor), []).append(row)

    for (instrument_id, factor), offending in offending_by_group.items():
        first = offending[0]
        raw_close = row_field(first, "raw_close_kobo")
        close = row_field(first, "close_kobo")
        expected = round_half_up(Fraction(raw_close) * factor)
        detail = (
            f"adjustment basis conflict: close_kobo={close} != "
            f"round_half_up(raw_close_kobo={raw_close} * adjustment_factor={_fmt(factor)}) = "
            f"{expected} for session {row_field(first, 'session_date').isoformat()}; "
            f"{len(offending)} row(s) on this factor disagree, the first one is named here"
        )
        decision = RowDecision(
            instrument_id=instrument_id,
            session_date=row_field(first, "session_date"),
            field="close_kobo",
            reason_code="adjustment_basis",
            policy=treatment,
            detail=detail,
            code="adjustment_identity",
            flag=FLAG_CORPORATE_ACTION_PENDING,
            dedupe_key=f"adjustment_identity|{instrument_id}|{_fmt(factor)}",
        )
        issues.append(decision.as_issue())
        decisions.append(decision)

    return CheckResult(issues=tuple(issues), decisions=tuple(decisions))


def check_stale_adjustment(rows: Sequence[Any]) -> CheckResult:
    """Rows whose adjustment factor was superseded and then came back.

    A factor that reappears after a later factor has been applied means part of
    the series is still on the old basis: flagged ``stale_adjustment`` and
    recorded in the ledger. The value itself is kept (a warning, not a rejection).
    """
    issues: list[ValidationIssue] = []
    decisions: list[RowDecision] = []
    for instrument_id, seq in _group(rows).items():
        latest: Fraction | None = None
        superseded: set[Fraction] = set()
        for row in seq:
            factor = _factor(row)
            session_date = row_field(row, "session_date")
            if factor is None:
                continue
            if latest is None or factor != latest:
                if latest is not None:
                    superseded.add(latest)
                latest = factor
            if factor in superseded:
                detail = (
                    f"stale adjustment: session {session_date.isoformat()} still carries "
                    f"adjustment_factor={_fmt(factor)} after factor {_fmt(latest)} was "
                    "applied; the row is flagged, not corrected"
                )
                decision = RowDecision(
                    instrument_id=instrument_id,
                    session_date=session_date,
                    field="adjustment_factor",
                    reason_code="adjustment_basis",
                    policy="flag_only",
                    detail=detail,
                    code="stale_adjustment_factor",
                    severity=Severity.WARNING,
                    flag=FLAG_STALE_ADJUSTMENT,
                    dedupe_key=f"stale_adjustment|{instrument_id}|{session_date.isoformat()}",
                )
                issues.append(decision.as_issue())
                decisions.append(decision)
    return CheckResult(issues=tuple(issues), decisions=tuple(decisions))


def infer_adjustment_basis(rows: Sequence[Any], band: Fraction = DEFAULT_BAND) -> str:
    """Best-effort reading of the basis the rows are actually on.

    Used by the builder to cross-check a declared basis; never used to silently
    accept data.
    """
    boundaries = detect_boundaries(rows, band)
    if not boundaries:
        return "no_corporate_action"
    if not any(
        (factor := _factor(row)) is not None and factor != _ONE for row in rows
    ):
        # every factor is 1 (or unset): nothing was restated
        return "unadjusted"
    grouped = _group(rows)
    scores: dict[str, Fraction] = {}
    for basis in ("price_volume_value", "price_only", "unadjusted"):
        total = Fraction(0)
        for boundary in boundaries:
            seq = grouped[boundary.instrument_id]
            index = next(
                i
                for i, r in enumerate(seq)
                if row_field(r, "session_date") == boundary.session_date
            )
            previous, current = seq[index - 1], seq[index]
            observed = (
                _ratio(_int(previous, PRICE_FIELD), _int(current, PRICE_FIELD)),
                _ratio(_int(current, VOLUME_FIELD), _int(previous, VOLUME_FIELD)),
                _ratio(_int(current, VALUE_FIELD), _int(previous, VALUE_FIELD)),
            )
            best: Fraction | None = None
            for pattern in expected_patterns(basis, boundary.split_factor):
                local = Fraction(0)
                for value, expected in zip(observed, pattern):
                    if value is None:
                        continue
                    local += _deviation(value, expected)
                if best is None or local < best:
                    best = local
            total += best if best is not None else Fraction(0)
        scores[basis] = total
    preference = ("price_volume_value", "price_only", "unadjusted")
    return min(preference, key=lambda name: (scores[name], preference.index(name)))