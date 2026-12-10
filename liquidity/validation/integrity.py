"""Integrity checks: duplicates, future sessions, contradictions, calendar gaps.

Three hard rules from docs/contracts.md section 2 live here:

  * a duplicate session is a REJECTION that names both source references;
  * a calendar gap is recorded as an issue and is NEVER filled — no synthetic
    row is created for a missing session, so the row count of a dataset is the
    row count of its source;
  * a missing volume is never turned into a confirmed no-trade, and a row with a
    null volume is never dropped silently (that is the runner's job: it keeps the
    row and flags it ``missing_row``).
"""

from __future__ import annotations

from datetime import date
from typing import Any, Sequence

from .issues import (
    ROW_FIELD,
    CheckResult,
    RowDecision,
    Severity,
    ValidationIssue,
    row_field,
)
from .options import ValidationOptions


# --------------------------------------------------------------------------- #
# duplicates
# --------------------------------------------------------------------------- #
def check_duplicates(rows: Sequence[Any], options: ValidationOptions | None = None) -> CheckResult:
    """One row per instrument x session. Later duplicates are rejected."""
    opts = options if options is not None else ValidationOptions()
    policy = opts.duplicate_treatment
    issues: list[ValidationIssue] = []
    decisions: list[RowDecision] = []
    first_seen: dict[tuple[str, date], tuple[str, int]] = {}
    counts: dict[tuple[str, date], int] = {}

    for position, row in enumerate(rows):
        key = (row_field(row, "instrument_id"), row_field(row, "session_date"))
        if not isinstance(key[1], date):
            continue
        counts[key] = counts.get(key, 0) + 1
        if key in first_seen:
            kept_ref, kept_position = first_seen[key]
            rejected_ref = _source_ref(row, position)
            detail = (
                f"duplicate session {key[1].isoformat()}: occurrence {counts[key]} of "
                f"{key[0]} rejected; kept row from {kept_ref!r} (position {kept_position}), "
                f"rejected row from {rejected_ref!r} (position {position})"
            )
            if policy == "quarantine_value":
                detail += f"; quarantined payload={_payload_digest(row)!r}"
            decision = RowDecision(
                instrument_id=key[0],
                session_date=key[1],
                field=ROW_FIELD,
                reason_code="duplicate_session",
                policy=policy,
                detail=detail,
                code="duplicate_session",
                flag=None,
                position=position,
                dedupe_key=f"duplicate_session|{key[0]}|{key[1].isoformat()}|{position}",
            )
            issues.append(decision.as_issue())
            decisions.append(decision)
        else:
            first_seen[key] = (_source_ref(row, position), position)

    return CheckResult(issues=tuple(issues), decisions=tuple(decisions))


def _source_ref(row: Any, position: int) -> str:
    ref = row_field(row, "source_ref", "")
    return ref if isinstance(ref, str) and ref else f"<row {position}>"


def _payload_digest(row: Any) -> str:
    fields = (
        "open_kobo",
        "high_kobo",
        "low_kobo",
        "close_kobo",
        "raw_close_kobo",
        "volume_shares",
        "deals_count",
        "traded_value_kobo",
    )
    parts = []
    for name in fields:
        value = row_field(row, name, None)
        parts.append(f"{name}={value!r}" if value is not None else f"{name}=null")
    return ",".join(parts)


# --------------------------------------------------------------------------- #
# future sessions
# --------------------------------------------------------------------------- #
def check_future_sessions(rows: Sequence[Any], options: ValidationOptions | None = None) -> CheckResult:
    """A session dated after the as-of boundary contradicts the as-of rule."""
    opts = options if options is not None else ValidationOptions()
    as_of = opts.as_of_date if opts.as_of_date is not None else date.today()
    issues: list[ValidationIssue] = []
    decisions: list[RowDecision] = []
    for position, row in enumerate(rows):
        session_date = row_field(row, "session_date")
        instrument_id = row_field(row, "instrument_id")
        if not isinstance(session_date, date) or not isinstance(instrument_id, str):
            continue
        if session_date > as_of:
            detail = (
                f"session_date={session_date.isoformat()} is after the as-of boundary "
                f"{as_of.isoformat()}; the as-of rule forbids sessions that have not occurred"
            )
            decision = RowDecision(
                instrument_id=instrument_id,
                session_date=session_date,
                field="session_date",
                reason_code="contradiction",
                policy=opts.future_session_treatment,
                detail=detail,
                code="future_session",
                position=position,
            )
            issues.append(decision.as_issue())
            decisions.append(decision)
    return CheckResult(issues=tuple(issues), decisions=tuple(decisions))


# --------------------------------------------------------------------------- #
# contradictions
# --------------------------------------------------------------------------- #
def check_contradictions(rows: Sequence[Any], options: ValidationOptions | None = None) -> CheckResult:
    """high < low, negative prices/volumes/values, and the softer out-of-range cases."""
    opts = options if options is not None else ValidationOptions()
    issues: list[ValidationIssue] = []
    decisions: list[RowDecision] = []

    for position, row in enumerate(rows):
        instrument_id = row_field(row, "instrument_id")
        session_date = row_field(row, "session_date")
        if not isinstance(instrument_id, str) or not isinstance(session_date, date):
            continue

        def reject(field: str, code: str, detail: str) -> None:
            decision = RowDecision(
                instrument_id=instrument_id,
                session_date=session_date,
                field=field,
                reason_code="contradiction",
                policy=opts.contradiction_treatment,
                detail=detail,
                code=code,
                position=position,
            )
            issues.append(decision.as_issue())
            decisions.append(decision)

        high = row_field(row, "high_kobo")
        low = row_field(row, "low_kobo")
        if isinstance(high, int) and isinstance(low, int) and high < low:
            reject(
                "high_kobo",
                "high_below_low",
                f"high_kobo={high} is below low_kobo={low} for session "
                f"{session_date.isoformat()}; the OHLC bar contradicts itself",
            )

        for name in (
            "open_kobo",
            "high_kobo",
            "low_kobo",
            "close_kobo",
            "raw_close_kobo",
            "traded_value_kobo",
            "volume_shares",
            "deals_count",
        ):
            value = row_field(row, name)
            if isinstance(value, int) and not isinstance(value, bool) and value < 0:
                reject(
                    name,
                    "negative_value",
                    f"{name}={value} is negative; prices are kobo and quantities are "
                    f"whole shares for session {session_date.isoformat()}",
                )

        # Softer cases: kept in the dataset, reported as warnings so a noisy but
        # plausible bar is never silently discarded.
        close = row_field(row, "close_kobo")
        open_kobo = row_field(row, "open_kobo")
        if (
            isinstance(high, int)
            and isinstance(low, int)
            and isinstance(close, int)
            and not (low <= close <= high)
        ):
            issues.append(
                ValidationIssue(
                    code="close_outside_high_low",
                    severity=Severity.WARNING,
                    instrument_id=instrument_id,
                    session_date=session_date,
                    field="close_kobo",
                    detail=(
                        f"close_kobo={close} is outside [{low}, {high}] for session "
                        f"{session_date.isoformat()}; recorded, not corrected"
                    ),
                )
            )
        if (
            isinstance(high, int)
            and isinstance(low, int)
            and isinstance(open_kobo, int)
            and not (low <= open_kobo <= high)
        ):
            issues.append(
                ValidationIssue(
                    code="open_outside_high_low",
                    severity=Severity.WARNING,
                    instrument_id=instrument_id,
                    session_date=session_date,
                    field="open_kobo",
                    detail=(
                        f"open_kobo={open_kobo} is outside [{low}, {high}] for session "
                        f"{session_date.isoformat()}; recorded, not corrected"
                    ),
                )
            )

    return CheckResult(issues=tuple(issues), decisions=tuple(decisions))


# --------------------------------------------------------------------------- #
# calendar alignment and gaps
# --------------------------------------------------------------------------- #
def check_calendar_alignment(
    rows: Sequence[Any],
    calendar: Any,
    options: ValidationOptions | None = None,
) -> CheckResult:
    """Off-calendar rows and calendar gaps. Gaps are recorded, never filled."""
    issues: list[ValidationIssue] = []
    decisions: list[RowDecision] = []

    sessions_between = getattr(calendar, "sessions_between", None)
    is_session = getattr(calendar, "is_session", None)

    by_instrument: dict[str, list[Any]] = {}
    for row in rows:
        instrument_id = row_field(row, "instrument_id")
        session_date = row_field(row, "session_date")
        if not isinstance(instrument_id, str) or not isinstance(session_date, date):
            continue
        by_instrument.setdefault(instrument_id, []).append(row)
        if is_session is not None and not is_session(session_date):
            issues.append(
                ValidationIssue(
                    code="off_calendar_session",
                    severity=Severity.WARNING,
                    instrument_id=instrument_id,
                    session_date=session_date,
                    field="session_date",
                    detail=(
                        f"session_date={session_date.isoformat()} is not a session of calendar "
                        f"{getattr(calendar, 'calendar_id', 'unknown')}; the row is kept, "
                        "calendar alignment is the builder's decision"
                    ),
                )
            )

    if sessions_between is None:
        issues.append(
            ValidationIssue(
                code="calendar_capability_missing",
                severity=Severity.WARNING,
                instrument_id="",
                session_date=None,
                field="calendar",
                detail="calendar does not implement sessions_between; gap detection skipped",
            )
        )
        return CheckResult(issues=tuple(issues), decisions=tuple(decisions))

    for instrument_id in by_instrument:
        seq = sorted(by_instrument[instrument_id], key=lambda r: row_field(r, "session_date"))
        present = {row_field(r, "session_date") for r in seq}
        for previous, current in zip(seq, seq[1:]):
            previous_date = row_field(previous, "session_date")
            current_date = row_field(current, "session_date")
            expected = set(sessions_between(previous_date, current_date))
            missing = sorted(expected - present - {previous_date, current_date})
            if missing:
                issues.append(
                    ValidationIssue(
                        code="calendar_gap",
                        severity=Severity.WARNING,
                        instrument_id=instrument_id,
                        session_date=previous_date,
                        field="session_date",
                        detail=(
                            f"{len(missing)} calendar session(s) missing between "
                            f"{previous_date.isoformat()} and {current_date.isoformat()}: "
                            f"{[d.isoformat() for d in missing]}; recorded as a gap, "
                            "no synthetic row was created and no volume was forward-filled"
                        ),
                    )
                )

    return CheckResult(issues=tuple(issues), decisions=tuple(decisions))


def check_integrity(
    rows: Sequence[Any],
    calendar: Any,
    options: ValidationOptions | None = None,
) -> CheckResult:
    """All integrity checks in one call (duplicates -> future -> contradictions)."""
    return CheckResult.merge(
        [
            check_duplicates(rows, options),
            check_future_sessions(rows, options),
            check_contradictions(rows, options),
        ]
    )