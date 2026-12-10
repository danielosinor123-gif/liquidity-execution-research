"""Schema checks: identifiers, dates, field presence and dtypes.

The dtype rule that matters most: money and shares fields are integer kobo and
whole shares. A ``float`` arrives as a REJECTION, never as a truncation — the
value is quarantined (or the row dropped) and the ledger keeps the original text
so nothing is lost silently.
"""

from __future__ import annotations

from datetime import date, datetime
from fractions import Fraction
from typing import Any, Iterable, Sequence

from .issues import (
    FLAG_MISSING_ROW,
    FLAG_ZERO_VOLUME,
    QUALITY_FLAGS,
    ROW_FIELD,
    CheckResult,
    RowDecision,
    Severity,
    UNPARSEABLE_DATE,
    ValidationIssue,
    normalize_flags,
    row_field,
)
from .options import INTEGER_FIELDS, ValidationOptions


def as_fraction(value: Any) -> Fraction | None:
    """Exact Fraction for an int or a Fraction; anything else is not a ratio."""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return Fraction(value)
    return None


def check_schema(rows: Sequence[Any], options: ValidationOptions | None = None) -> CheckResult:
    """Field/dtype checks over the canonical rows (input order preserved)."""
    opts = options if options is not None else ValidationOptions()
    issues: list[ValidationIssue] = []
    decisions: list[RowDecision] = []

    for position, row in enumerate(rows):
        instrument_id = row_field(row, "instrument_id")
        session_date = row_field(row, "session_date")

        if not isinstance(instrument_id, str) or not instrument_id.strip():
            detail = f"instrument_id={instrument_id!r} is not a non-empty identifier (row {position})"
            decision = RowDecision(
                instrument_id=instrument_id if isinstance(instrument_id, str) else repr(instrument_id),
                session_date=UNPARSEABLE_DATE,
                field=ROW_FIELD,
                reason_code="contradiction",
                policy="drop_row",
                detail=detail,
                code="invalid_instrument_id",
                position=position,
                dedupe_key=f"invalid_instrument_id|{position}",
            )
            issues.append(decision.as_issue())
            decisions.append(decision)
            continue

        if not isinstance(session_date, date) or isinstance(session_date, datetime):
            detail = (
                f"session_date={session_date!r} is not a calendar date "
                "(datetimes and strings are rejected: session dates are exchange dates)"
            )
            decision = RowDecision(
                instrument_id=instrument_id,
                session_date=UNPARSEABLE_DATE,
                field="session_date",
                reason_code="contradiction",
                policy="drop_row",
                detail=detail,
                code="invalid_session_date",
                position=position,
                dedupe_key=f"invalid_session_date|{instrument_id}|{position}",
            )
            issues.append(decision.as_issue())
            decisions.append(decision)
            continue

        # --- integer money / shares / count fields --------------------------
        for name in INTEGER_FIELDS:
            value = row_field(row, name)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int):
                kind = "float" if isinstance(value, float) else type(value).__name__
                detail = (
                    f"{name}={value!r} is a {kind}, not an integer; floats are rejected "
                    "rather than truncated (money is kobo, shares are whole shares)"
                )
                decision = RowDecision(
                    instrument_id=instrument_id,
                    session_date=session_date,
                    field=name,
                    reason_code="unit_conflict",
                    policy=opts.unit_conflict_treatment,
                    detail=detail,
                    code="non_integer_value",
                    flag="unit_conflict",
                    position=position,
                )
                issues.append(decision.as_issue())
                decisions.append(decision)

        # --- adjustment factors must be exact -------------------------------
        raw_factor = row_field(row, "adjustment_factor")
        if raw_factor is not None and as_fraction(raw_factor) is None:
            detail = (
                f"adjustment_factor={raw_factor!r} is not an exact rational; ratios are "
                "Fraction-typed end to end"
            )
            decision = RowDecision(
                instrument_id=instrument_id,
                session_date=session_date,
                field="adjustment_factor",
                reason_code="unit_conflict",
                policy="drop_row",
                detail=detail,
                code="adjustment_factor_not_rational",
                flag="unit_conflict",
                position=position,
            )
            issues.append(decision.as_issue())
            decisions.append(decision)

        issues.extend(_check_flag_consistency(row, instrument_id, session_date))

    return CheckResult(issues=tuple(issues), decisions=tuple(decisions))


def _check_flag_consistency(row: Any, instrument_id: str, session_date: date) -> tuple[ValidationIssue, ...]:
    """Adapter flags must agree with the row's own values (warnings only)."""
    issues: list[ValidationIssue] = []
    flags = normalize_flags(row_field(row, "quality_flags", ()) or ())
    unknown = [f for f in flags if f not in QUALITY_FLAGS]
    if unknown:
        issues.append(
            ValidationIssue(
                code="unknown_quality_flag",
                severity=Severity.WARNING,
                instrument_id=instrument_id,
                session_date=session_date,
                field="quality_flags",
                detail=(
                    f"unrecognised quality flags {unknown} kept verbatim; the frozen "
                    f"vocabulary is {list(QUALITY_FLAGS)}"
                ),
            )
        )
    volume = row_field(row, "volume_shares")
    if volume is None and FLAG_ZERO_VOLUME in flags and FLAG_MISSING_ROW not in flags:
        issues.append(
            ValidationIssue(
                code="flag_volume_mismatch",
                severity=Severity.WARNING,
                instrument_id=instrument_id,
                session_date=session_date,
                field="volume_shares",
                detail=(
                    "row carries flag zero_volume but volume_shares is null; missing is not "
                    "a confirmed no-trade, so missing_row is used"
                ),
            )
        )
    if volume is not None and FLAG_MISSING_ROW in flags:
        issues.append(
            ValidationIssue(
                code="flag_volume_mismatch",
                severity=Severity.WARNING,
                instrument_id=instrument_id,
                session_date=session_date,
                field="volume_shares",
                detail=f"row carries flag missing_row but volume_shares={volume} is supplied",
            )
        )
    return tuple(issues)


def check_row_shape(rows: Iterable[Any], required: Sequence[str]) -> tuple[ValidationIssue, ...]:
    """Presence check for a named column set (used by adapters and ingest)."""
    issues: list[ValidationIssue] = []
    for position, row in enumerate(rows):
        missing = [name for name in required if row_field(row, name, None) is None]
        if missing:
            issues.append(
                ValidationIssue(
                    code="missing_field",
                    severity=Severity.ERROR,
                    instrument_id=str(row_field(row, "instrument_id", "")),
                    session_date=row_field(row, "session_date"),
                    field=",".join(missing),
                    detail=f"row {position} is missing required fields {missing}",
                )
            )
    return tuple(issues)