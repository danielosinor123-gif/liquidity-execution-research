"""``validate``: the one orchestration point between ingest and the dataset builder.

Order matters and is part of the contract:

  1. schema (identifiers, dates, dtypes: a float in a money field is a
     rejection, never a truncation),
  2. duplicates (a second row for a session is rejected, naming both refs),
  3. contradictions (high < low, negative prices) and future-dated sessions,
  4. **the adjustment-basis check** -- before any policy can run, because a
     series that is not on its declared basis cannot be replayed at all,
  5. unit conflicts (declared units, and the implied-price scale sanity check),
  6. flags: a null volume stays null (``missing_row``/``volume_suppressed``), a
     confirmed no-trade stays zero (``zero_volume``),
  7. calendar gaps: recorded as issues, never filled -- no synthetic row is
     ever created, so ``len(rows)`` is unchanged by a gap.

What comes out is a ``ValidationReport``: findings, ``SessionRecord`` rows with
additive quality flags, and an exclusion ledger where every dropped, quarantined
or flagged value keeps its reason.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction
from typing import Any, Iterable, Sequence

from ..dataset.models import SessionRecord
from .adjustments import check_adjustment_basis
from .calendar import NGXLikeCalendar, SessionsCalendar
from .integrity import (
    check_calendar_alignment,
    check_contradictions,
    check_duplicates,
    check_future_sessions,
)
from .issues import (
    FLAG_OK,
    ROW_FIELD,
    CheckResult,
    RowDecision,
    ValidationIssue,
    ValidationReport,
    normalize_flags,
    row_field,
)
from .options import ValidationOptions
from .schema import as_fraction, check_schema
from .units import detect_unit_conflict

DEFAULT_TIMEZONE = "Africa/Lagos"


def validate(
    rows: Iterable[Any],
    calendar: SessionsCalendar | None = None,
    options: ValidationOptions | None = None,
) -> ValidationReport:
    """Validate canonical rows into flagged SessionRecords plus an exclusion ledger."""
    opts = options if options is not None else ValidationOptions()
    cal = calendar if calendar is not None else NGXLikeCalendar()

    ordered = _normalize(rows)
    issues: list[ValidationIssue] = []
    decisions: list[RowDecision] = []
    seen_issues: set[tuple] = set()
    seen_keys: set[str] = set()

    def absorb(result: CheckResult) -> None:
        for issue in result.issues:
            key = (issue.code, issue.instrument_id, issue.session_date, issue.field, issue.dedupe_key)
            if key in seen_issues:
                # One finding per (code, row, field, occurrence): a derived
                # signal that lands on the same defect does not restate it.
                continue
            seen_issues.add(key)
            issues.append(issue)
        for decision in result.decisions:
            if decision.key in seen_keys:
                # One auditable ledger entry per (row, field) as well.
                continue
            seen_keys.add(decision.key)
            decisions.append(decision)

    # --- 1-3: row level checks that can remove a row ---------------------- #
    current: list[Any] = ordered
    for check in (
        lambda rs: check_schema(rs, opts),
        lambda rs: check_duplicates(rs, opts),
        lambda rs: check_contradictions(rs, opts),
        lambda rs: check_future_sessions(rs, opts),
    ):
        result = check(current)
        absorb(result)
        current = _surviving(current, result.decisions)

    # --- 4: adjustment basis (before any policy can touch the data) ------- #
    adjustment_result = check_adjustment_basis(
        current,
        opts.declared_adjustment_basis,
        opts.declared_units,
        adjustment_band=opts.adjustment_band,
        treatment=opts.adjustment_basis_treatment,
    )
    absorb(adjustment_result)
    current = _surviving(current, adjustment_result.decisions)

    # --- 5: units ---------------------------------------------------------- #
    unit_result = detect_unit_conflict(
        current,
        opts.declared_units,
        declared_basis=opts.declared_adjustment_basis,
        band=opts.unit_band,
        treatment=opts.implied_price_treatment,
    )
    absorb(unit_result)
    current = _surviving(current, unit_result.decisions)

    # --- 7: calendar gaps (recorded, never filled) ------------------------ #
    absorb(check_calendar_alignment(current, cal, opts))

    # --- 6: flags and row construction ----------------------------------- #
    quarantined: dict[tuple[str, date], set[str]] = {}
    flags_by_row: dict[tuple[str, date], list[str]] = {}
    for decision in decisions:
        row_key = (decision.instrument_id, decision.session_date)
        if decision.policy == "quarantine_value" and decision.field != ROW_FIELD:
            quarantined.setdefault(row_key, set()).add(decision.field)
        if decision.flag:
            flags_by_row.setdefault(row_key, []).append(decision.flag)

    records: list[SessionRecord] = []
    for row in current:
        instrument_id = row_field(row, "instrument_id")
        session_date = row_field(row, "session_date")
        row_key = (instrument_id, session_date)
        flags = _derive_flags(row, flags_by_row.get(row_key, []))

        records.append(
            _build_record(
                row,
                cal,
                flags,
                quarantined.get(row_key, set()),
                source_ref=row_field(row, "source_ref", "") or "",
                snapshot_id=row_field(row, "snapshot_id", "") or "",
            )
        )

    exclusions = tuple(sorted((d.as_exclusion() for d in decisions), key=_exclusion_sort_key))
    return ValidationReport(
        issues=tuple(issues),
        rows=tuple(records),
        exclusions=exclusions,
    )


def _exclusion_sort_key(exclusion: Any) -> tuple[str, str, str, str, str]:
    return (
        exclusion.instrument_id,
        exclusion.session_date.isoformat(),
        exclusion.field,
        exclusion.reason_code,
        exclusion.policy,
    )


def _normalize(rows: Iterable[Any]) -> list[Any]:
    """Group by instrument (first-seen order), then sort by session date.

    Sorting first makes duplicate detection, boundary detection and gap
    detection all operate on session order rather than on arrival order, and a
    stable sort keeps the first arrival of a duplicated session first.
    """
    grouped: dict[str, list[tuple[Any, int]]] = {}
    order: list[str] = []
    for position, row in enumerate(rows):
        instrument_id = row_field(row, "instrument_id")
        key = instrument_id if isinstance(instrument_id, str) else repr(instrument_id)
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append((row, position))
    ordered: list[Any] = []
    for key in order:
        entries = sorted(
            grouped[key],
            key=lambda item: (_date_key(item[0]), item[1]),
        )
        ordered.extend(row for row, _ in entries)
    return ordered


def _date_key(row: Any) -> str:
    session_date = row_field(row, "session_date")
    if isinstance(session_date, date):
        return session_date.isoformat()
    return ""


def _surviving(rows: Sequence[Any], decisions: Sequence[RowDecision]) -> list[Any]:
    """Drop the rows a check rejected.

    Positions are used when the check recorded them (they identify one
    occurrence exactly); otherwise the (instrument, session) pair is used.
    """
    positional = {
        d.position for d in decisions if d.policy == "drop_row" and d.position is not None
    }
    keyed = {
        (d.instrument_id, d.session_date.isoformat())
        for d in decisions
        if d.policy == "drop_row" and d.position is None
    }
    if positional:
        return [row for index, row in enumerate(rows) if index not in positional]
    if keyed:
        kept: list[Any] = []
        for row in rows:
            instrument_id = row_field(row, "instrument_id")
            session_date = row_field(row, "session_date")
            if (instrument_id, session_date.isoformat()) in keyed:
                continue
            kept.append(row)
        return kept
    return list(rows)


def _derive_flags(row: Any, extra: Iterable[str]) -> tuple[str, ...]:
    """Additive flags for one row. Missing is never zero and zero is never missing.

    A source flag that contradicts the row's own value (``zero_volume`` on a row
    with no volume) is removed rather than kept: keeping it would let the engine
    read a missing session as a confirmed no-trade, which the contracts forbid.
    A warning is issued for it by ``check_schema``.
    """
    flags: list[str] = [
        f for f in (row_field(row, "quality_flags", ()) or ()) if isinstance(f, str)
    ]
    flags.extend(extra)
    volume = row_field(row, "volume_shares")
    deals = row_field(row, "deals_count")
    if volume is None:
        flags = [f for f in flags if f != "zero_volume"]
        if "missing_row" not in flags and "volume_suppressed" not in flags:
            if isinstance(deals, int) and not isinstance(deals, bool) and deals > 0:
                flags.append("volume_suppressed")
            else:
                flags.append("missing_row")
    elif volume == 0:
        flags = [f for f in flags if f not in ("missing_row", "volume_suppressed")]
        flags.append("zero_volume")
    original = row_field(row, "original_instrument_id", "") or ""
    instrument_id = row_field(row, "instrument_id", "")
    if isinstance(original, str) and original and original != instrument_id:
        flags.append("identifier_change")
    normalized = normalize_flags(flags)
    if not normalized:
        normalized = (FLAG_OK,)
    return normalized


def _build_record(
    row: Any,
    calendar: SessionsCalendar,
    flags: tuple[str, ...],
    nulled: set[str],
    *,
    source_ref: str,
    snapshot_id: str,
) -> SessionRecord:
    def value(name: str) -> int | None:
        if name in nulled:
            return None
        return row_field(row, name)

    close = value("close_kobo")
    raw_close = value("raw_close_kobo")
    factor = as_fraction(row_field(row, "adjustment_factor"))
    if factor is None:
        factor = Fraction(1)
    if raw_close is None and close is not None and factor == 1:
        # Unadjusted source: the raw close is the close. When a factor other
        # than 1 is in play and the source supplied no raw close, the raw close
        # stays unknown rather than being back-solved from a rounded number.
        raw_close = close

    return SessionRecord(
        instrument_id=row_field(row, "instrument_id"),
        session_date=row_field(row, "session_date"),
        calendar_id=getattr(calendar, "calendar_id", ""),
        timezone=getattr(calendar, "timezone", DEFAULT_TIMEZONE),
        open_kobo=value("open_kobo"),
        high_kobo=value("high_kobo"),
        low_kobo=value("low_kobo"),
        close_kobo=close,
        raw_close_kobo=raw_close,
        volume_shares=value("volume_shares"),
        deals_count=value("deals_count"),
        traded_value_kobo=value("traded_value_kobo"),
        adjustment_factor=factor,
        quality_flags=flags,
        source_ref=source_ref,
        snapshot_id=snapshot_id,
    )


__all__ = [
    "DEFAULT_TIMEZONE",
    "ValidationOptions",
    "ValidationReport",
    "validate",
]