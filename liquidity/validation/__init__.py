"""Validation: canonical rows in, flagged SessionRecords and an auditable
exclusion ledger out (docs/blueprint-phase2.md section "validation/").

Nothing in this package imports the adapters at module import time: rows are
duck-typed, so ``liquidity.validation`` is importable before, during and after
any adapter exists. The single entry point is :func:`validate`; every individual
check is exported so ingest and the builder can reuse a check on its own.

Rules enforced here (docs/contracts.md section 2):

  * never forward-fill a volume;
  * a missing row never becomes a no-trade day (``missing_row`` vs
    ``zero_volume``);
  * a calendar gap is recorded and never filled;
  * every exclusion is row-level auditable;
  * a float in a money or shares field is rejected, never truncated;
  * an adjustment-basis conflict is rejected before any policy runs.
"""

from __future__ import annotations

from .adjustments import (
    AdjustmentBoundary,
    check_adjustment_basis,
    check_adjustment_identity,
    check_stale_adjustment,
    detect_boundaries,
    infer_adjustment_basis,
)
from .calendar import NGXLikeCalendar, SessionsCalendar
from .integrity import (
    check_calendar_alignment,
    check_contradictions,
    check_duplicates,
    check_future_sessions,
    check_integrity,
)
from .issues import (
    EXCLUSION_POLICIES,
    EXCLUSION_REASON_CODES,
    QUALITY_FLAGS,
    CheckResult,
    RowDecision,
    Severity,
    ValidationIssue,
    ValidationReport,
    normalize_flags,
    row_field,
)
from .options import (
    INTEGER_FIELDS,
    SUPPORTED_ADJUSTMENT_BASES,
    ValidationOptions,
)
from .runner import validate
from .schema import check_row_shape, check_schema
from .units import detect_unit_conflict

__all__ = [
    # vocabulary
    "Severity",
    "ValidationIssue",
    "ValidationReport",
    "CheckResult",
    "RowDecision",
    "QUALITY_FLAGS",
    "EXCLUSION_REASON_CODES",
    "EXCLUSION_POLICIES",
    "normalize_flags",
    "row_field",
    # calendars
    "SessionsCalendar",
    "NGXLikeCalendar",
    # options
    "ValidationOptions",
    "INTEGER_FIELDS",
    "SUPPORTED_ADJUSTMENT_BASES",
    # the orchestrator and the checks
    "validate",
    "check_schema",
    "check_row_shape",
    "detect_unit_conflict",
    "check_duplicates",
    "check_future_sessions",
    "check_contradictions",
    "check_calendar_alignment",
    "check_integrity",
    "check_adjustment_basis",
    "check_adjustment_identity",
    "check_stale_adjustment",
    "detect_boundaries",
    "infer_adjustment_basis",
    "AdjustmentBoundary",
]