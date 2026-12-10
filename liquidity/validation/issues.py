"""Validation vocabulary: severities, issues, row decisions and the report.

This module is imported by every other validation module, so it imports neither
adapters (rows are duck-typed: ``row_field`` reads dataclass attributes or
mapping keys) nor the engine. It only depends on the frozen dataset contracts.

Nothing here ever reports absence of data as a zero value: a missing row is
flagged, a confirmed no-trade session is flagged, and the two flags are
different facts (docs/contracts.md section 2, hard data rules).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Any, Iterable, Iterator, Sequence

from ..dataset.models import Exclusion, SessionRecord

# --- quality flag vocabulary (contracts section 2, additive) -----------------
FLAG_OK = "ok"
FLAG_ZERO_VOLUME = "zero_volume"
FLAG_MISSING_ROW = "missing_row"
FLAG_VOLUME_SUPPRESSED = "volume_suppressed"
FLAG_STALE_ADJUSTMENT = "stale_adjustment"
FLAG_CORPORATE_ACTION_PENDING = "corporate_action_pending"
FLAG_SUSPENDED_SESSION = "suspended_session"
FLAG_IDENTIFIER_CHANGE = "identifier_change"
FLAG_UNIT_CONFLICT = "unit_conflict"
FLAG_OUTLIER_REJECTED = "outlier_rejected"

QUALITY_FLAGS: tuple[str, ...] = (
    FLAG_OK,
    FLAG_ZERO_VOLUME,
    FLAG_MISSING_ROW,
    FLAG_VOLUME_SUPPRESSED,
    FLAG_STALE_ADJUSTMENT,
    FLAG_CORPORATE_ACTION_PENDING,
    FLAG_SUSPENDED_SESSION,
    FLAG_IDENTIFIER_CHANGE,
    FLAG_UNIT_CONFLICT,
    FLAG_OUTLIER_REJECTED,
)
_FLAG_RANK: dict[str, int] = {name: i for i, name in enumerate(QUALITY_FLAGS)}

# --- exclusion ledger vocabulary (contracts section 2, row-level auditable) --
EXCLUSION_REASON_CODES: tuple[str, ...] = (
    "unit_conflict",
    "contradiction",
    "duplicate_session",
    "adjustment_basis",
    "outlier_rejected",
)
EXCLUSION_POLICIES: tuple[str, ...] = ("quarantine_value", "drop_row", "flag_only")

#: Field name used when a decision concerns the whole row rather than a column.
ROW_FIELD = "row"
#: Sentinel date for rows whose ``session_date`` is not a date at all: the
#: exclusion ledger still gets a row-level entry, it just cannot be dated.
UNPARSEABLE_DATE = date.min


class Severity(str, Enum):
    """Issue severity. ``REJECTION`` always blocks an experiment."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    REJECTION = "rejection"

    @property
    def is_blocking(self) -> bool:
        return self in (Severity.ERROR, Severity.REJECTION)


def row_field(row: Any, name: str, default: Any = None) -> Any:
    """Read ``name`` off a canonical row, dataclass attribute or mapping.

    Adapter rows are pre-normalization objects and may or may not carry the
    optional fields (``raw_close_kobo``, ``adjustment_factor``, ``source_ref``,
    ``quality_flags``); validation must not care which ones exist.
    """
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def normalize_flags(flags: Iterable[str]) -> tuple[str, ...]:
    """Deterministic flag tuple: deduped, in the frozen vocabulary order."""
    unique = {f for f in flags if isinstance(f, str) and f}
    return tuple(sorted(unique, key=lambda f: (_FLAG_RANK.get(f, len(_FLAG_RANK)), f)))


@dataclass(frozen=True)
class ValidationIssue:
    """One finding about one instrument/session/field."""

    code: str
    severity: Severity
    instrument_id: str
    session_date: date | None
    field: str
    detail: str
    #: Distinguishes repeated occurrences of the same defect (the 2nd and 3rd
    #: row of a triple duplicate). Not part of the canonical shape.
    dedupe_key: str | None = None

    @property
    def blocking(self) -> bool:
        return self.severity.is_blocking

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "instrument_id": self.instrument_id,
            "session_date": self.session_date.isoformat() if self.session_date else None,
            "field": self.field,
            "detail": self.detail,
        }

    def __str__(self) -> str:  # human readable, used in CLI/test output
        when = self.session_date.isoformat() if self.session_date else "-"
        return (
            f"[{self.severity.value}] {self.code} {self.instrument_id} "
            f"{when} {self.field}: {self.detail}"
        )


@dataclass(frozen=True)
class RowDecision:
    """What validation decided about one row (or one field of one row).

    A decision is the bridge between a check and its two records: the
    ``ValidationIssue`` (the finding) and the ``Exclusion`` (the row-level
    auditable ledger entry).
    """

    instrument_id: str
    session_date: date
    field: str
    reason_code: str
    policy: str
    detail: str
    code: str
    severity: Severity = Severity.REJECTION
    flag: str | None = None
    #: Position of the row inside the sequence the check was given, so a
    #: whole-row drop removes exactly that occurrence and not every row that
    #: shares its session date.
    position: int | None = None
    #: Overrides the dedupe key so that several occurrences of the same defect
    #: (e.g. the 2nd and 3rd row of a triple duplicate) each stay auditable.
    dedupe_key: str | None = None

    @property
    def key(self) -> str:
        if self.dedupe_key:
            return self.dedupe_key
        return f"{self.instrument_id}|{self.session_date.isoformat()}|{self.field}"

    def as_issue(self) -> ValidationIssue:
        return ValidationIssue(
            code=self.code,
            severity=self.severity,
            instrument_id=self.instrument_id,
            session_date=self.session_date,
            field=self.field,
            detail=self.detail,
            dedupe_key=self.dedupe_key,
        )

    def as_exclusion(self) -> Exclusion:
        return Exclusion(
            instrument_id=self.instrument_id,
            session_date=self.session_date,
            field=self.field,
            reason_code=self.reason_code,
            policy=self.policy,
            detail=self.detail,
        )


@dataclass(frozen=True)
class CheckResult:
    """Issues plus row decisions produced by one check.

    Iterating a result yields its issues, so ``if check(...)`` and
    ``for issue in check(...)`` behave the way a reader expects.
    """

    issues: tuple[ValidationIssue, ...] = ()
    decisions: tuple[RowDecision, ...] = ()

    def __iter__(self) -> Iterator[ValidationIssue]:
        return iter(self.issues)

    def __len__(self) -> int:
        return len(self.issues)

    def __bool__(self) -> bool:
        return bool(self.issues)

    def rejections(self) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.severity is Severity.REJECTION)

    @classmethod
    def merge(cls, results: Sequence["CheckResult"]) -> "CheckResult":
        issues: list[ValidationIssue] = []
        decisions: list[RowDecision] = []
        for result in results:
            issues.extend(result.issues)
            decisions.extend(result.decisions)
        return cls(issues=tuple(issues), decisions=tuple(decisions))


@dataclass(frozen=True)
class ValidationReport:
    """The whole outcome of ``validate``: findings, rows, exclusion ledger."""

    issues: tuple[ValidationIssue, ...] = ()
    rows: tuple[SessionRecord, ...] = ()
    exclusions: tuple[Exclusion, ...] = ()

    # --- the ledger ---------------------------------------------------------
    def blocking(self) -> tuple[ValidationIssue, ...]:
        """Issues that must stop an experiment before any policy runs.

        An adjustment-basis rejection belongs here: it is raised inside
        ``validate``, which is upstream of the dataset builder and of replay.
        """
        return tuple(i for i in self.issues if i.blocking)

    def rejections(self) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.severity is Severity.REJECTION)

    def errors(self) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.severity is Severity.ERROR)

    def warnings(self) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.severity is Severity.WARNING)

    def issues_with_code(self, code: str) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.code == code)

    @property
    def ok(self) -> bool:
        """True when nothing blocks an experiment."""
        return not self.blocking()

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def gaps(self) -> tuple[ValidationIssue, ...]:
        """Calendar gaps: recorded, never filled (no synthetic rows exist)."""
        return self.issues_with_code("calendar_gap")

    def rows_for(self, instrument_id: str) -> tuple[SessionRecord, ...]:
        return tuple(r for r in self.rows if r.instrument_id == instrument_id)

    def exclusions_for(self, instrument_id: str) -> tuple[Exclusion, ...]:
        return tuple(e for e in self.exclusions if e.instrument_id == instrument_id)

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "issues": [i.canonical_dict() for i in self.issues],
            "rows": [r.canonical_dict() for r in self.rows],
            "exclusions": [e.canonical_dict() for e in self.exclusions],
        }