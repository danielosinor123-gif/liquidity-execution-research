"""Normalization of canonical rows into a versioned analytical dataset.

The builder sits between validation and the engine in the data flow
(adapters -> snapshots -> validation -> builder -> engine). Its edges are duck
typed on purpose so it never imports the modules it produces inputs for
(docs/contracts.md section 3, blueprint section 2):

* ``rows`` - a sequence of anything exposing the ``CanonicalRow`` field set from
  docs/blueprint-phase2.md (adapters/base.py section), optionally carrying
  ``original_instrument_id``, ``calendar_id``, ``timezone``, ``raw_close_kobo``,
  ``adjustment_factor``, ``quality_flags``, ``source_ref`` and ``snapshot_id``
  along for the ride. An already-normalized ``SessionRecord`` is passed through
  unchanged.
* ``validation_report`` - anything exposing ``.rows`` (a tuple of
  ``SessionRecord``) and ``.exclusions`` (a tuple of ``Exclusion``).
* ``adapter`` - anything exposing ``.provider``, ``.underlying_source``,
  ``.adapter_id`` and ``.adapter_version`` (see :class:`AdapterMeta`, whose
  ``coerce`` also understands an adapter object with a ``licensing_mode()``
  method).

Nothing is silently dropped here: a duplicate session keeps an auditable
``Exclusion`` row with ``reason_code="duplicate_session"`` in the manifest, and
``dataset_id`` is content-addressed over the surviving sessions, so two
independent builds of identical inputs agree byte for byte.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from typing import Any, Mapping, Sequence

from .. import ENGINE_VERSION
from .identifiers import (
    canonical_instrument_id,
    detect_identifier_change,
    is_canonical_instrument_id,
)
from .models import (
    AnalyticalDataset,
    DatasetManifest,
    Exclusion,
    SessionRecord,
    compute_dataset_id,
)
from .serialize import SCHEMA_VERSION

#: Units dictionary stamped into every dataset manifest (contracts section 1).
DEFAULT_UNITS: dict[str, str] = {
    "money": "kobo_int",
    "shares": "int",
    "ratio": "Fraction",
}

#: Placeholder calendar timezone (contracts section 1: Africa/Lagos for NGX).
DEFAULT_TIMEZONE = "Africa/Lagos"

DEFAULT_ADJUSTMENT_BASIS = "unadjusted"
LICENSING_INTERNAL = "internal_research_only"
LICENSING_DEMONSTRATION = "demonstration_permitted"

DUPLICATE_SESSION_REASON = "duplicate_session"


class DatasetBuildError(ValueError):
    """Raised when a dataset cannot be built from the given rows."""


@dataclass(frozen=True)
class AdapterMeta:
    """Adapter provenance recorded in the dataset manifest.

    Any object exposing these four attributes satisfies the contract; see
    :meth:`coerce` for the adapter-object case where ``licensing_mode`` is a
    method rather than an attribute.
    """

    provider: str
    underlying_source: str
    adapter_id: str
    adapter_version: str
    licensing_mode: str = LICENSING_INTERNAL

    @classmethod
    def coerce(cls, source: Any, licensing_mode: str | None = None) -> "AdapterMeta":
        if isinstance(source, AdapterMeta):
            if licensing_mode is None or licensing_mode == source.licensing_mode:
                return source
            return cls(
                provider=source.provider,
                underlying_source=source.underlying_source,
                adapter_id=source.adapter_id,
                adapter_version=source.adapter_version,
                licensing_mode=licensing_mode,
            )
        if source is None:
            source = object()
        mode = getattr(source, "licensing_mode", None)
        if callable(mode):
            mode = mode()
        return cls(
            provider=str(getattr(source, "provider", "") or ""),
            underlying_source=str(getattr(source, "underlying_source", "") or ""),
            adapter_id=str(getattr(source, "adapter_id", "") or ""),
            adapter_version=str(getattr(source, "adapter_version", "") or ""),
            licensing_mode=str(licensing_mode or mode or LICENSING_INTERNAL),
        )


@dataclass(frozen=True)
class BuildContext:
    """Everything the manifest needs that the rows themselves cannot carry."""

    adapter: AdapterMeta
    snapshot_ids: tuple[str, ...] = ()
    retrieval_started_utc: str = ""
    retrieval_finished_utc: str = ""
    calendar_id: str = ""
    calendar_version: str = ""
    adjustment_basis: str = DEFAULT_ADJUSTMENT_BASIS
    units: Mapping[str, str] = field(default_factory=dict)
    timezone: str = DEFAULT_TIMEZONE
    derived_from: tuple[str, ...] = ()
    licensing_mode: str = ""
    instrument_id: str = ""

    def resolved_units(self) -> dict[str, str]:
        return dict(self.units) if self.units else dict(DEFAULT_UNITS)

    def resolved_licensing_mode(self) -> str:
        return self.licensing_mode or self.adapter.licensing_mode or LICENSING_INTERNAL


def build_context(
    adapter: Any,
    calendar_id: str = "",
    calendar_version: str = "",
    *,
    instrument_id: str = "",
    timezone: str | None = None,
    adjustment_basis: str | None = None,
    units: Mapping[str, str] | None = None,
    snapshot_ids: Sequence[str] | None = None,
    retrieval_started_utc: str | None = None,
    retrieval_finished_utc: str | None = None,
    derived_from: Sequence[str] | None = None,
    licensing_mode: str | None = None,
) -> BuildContext:
    """Convenience constructor: calendar strings, adapter object, or both."""
    return BuildContext(
        adapter=AdapterMeta.coerce(adapter, licensing_mode),
        snapshot_ids=tuple(snapshot_ids or ()),
        retrieval_started_utc=retrieval_started_utc or "",
        retrieval_finished_utc=retrieval_finished_utc or "",
        calendar_id=calendar_id,
        calendar_version=calendar_version,
        adjustment_basis=adjustment_basis or DEFAULT_ADJUSTMENT_BASIS,
        units=units or dict(DEFAULT_UNITS),
        timezone=timezone or DEFAULT_TIMEZONE,
        derived_from=tuple(derived_from or ()),
        licensing_mode=licensing_mode or "",
        instrument_id=instrument_id,
    )


@dataclass(frozen=True)
class DatasetBuild:
    """Dataset + manifest + the validation report it was built from."""

    dataset: AnalyticalDataset
    manifest: DatasetManifest
    validation_report: Any | None

    @property
    def sessions(self) -> tuple[SessionRecord, ...]:
        return self.dataset.sessions

    @property
    def row_count(self) -> int:
        return len(self.dataset.sessions)

    @property
    def identifier_mapping(self) -> dict[str, Any]:
        """Original -> canonical identifier mapping table for these sessions."""
        from .identifiers import build_identifier_mapping

        return build_identifier_mapping(self.dataset.sessions)

    @property
    def identifier_events(self) -> tuple[Any, ...]:
        """Canonical-id changes detected while normalizing these sessions."""
        from .identifiers import detect_identifier_change

        return detect_identifier_change(self.dataset.sessions)[1]

    def to_frame(self):
        from .serialize import to_frame

        return to_frame(self.dataset)

    def write_parquet(self, path: str) -> str:
        from .serialize import write_parquet

        return write_parquet(self.dataset, path)


# --------------------------------------------------------------------------
# row normalization (duck typed)
# --------------------------------------------------------------------------


def _text_attr(row: Any, name: str, default: str = "") -> str:
    value = getattr(row, name, None)
    if value is None:
        return default
    return str(value).strip()


def _session_date_of(row: Any) -> date:
    value = getattr(row, "session_date", None)
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise DatasetBuildError(
                f"session_date {value!r} is not an ISO calendar date"
            ) from exc
    if not isinstance(value, date):
        raise DatasetBuildError(
            f"session_date must be a date, got {type(value).__name__}: {value!r}"
        )
    return value


def _factor_of(row: Any) -> Fraction:
    value = getattr(row, "adjustment_factor", None)
    if value is None:
        return Fraction(1, 1)
    return Fraction(value)


def _canonical_id_for(row: Any, declared: str) -> str:
    """Resolve one row's canonical instrument id.

    Order of resolution: a recorded canonical id is preserved as-is; otherwise
    the preserved original identifier, the recorded identifier, and finally the
    caller-declared id is normalized into ``SYN:``/``INST:`` form. Re-keying
    never happens silently: the derived ids stay visible in the identifier
    mapping table on the DatasetBuild.
    """
    recorded = _text_attr(row, "instrument_id")
    if recorded and is_canonical_instrument_id(recorded):
        return recorded
    original = _text_attr(row, "original_instrument_id")
    source = original or recorded or declared
    if not source:
        raise DatasetBuildError("row carries no instrument identifier at all")
    if is_canonical_instrument_id(source):
        return source
    return canonical_instrument_id(source)


def _session_from_row(row: Any, context: BuildContext, declared: str) -> SessionRecord:
    if isinstance(row, SessionRecord):
        return row
    return SessionRecord(
        instrument_id=_canonical_id_for(row, declared),
        session_date=_session_date_of(row),
        calendar_id=_text_attr(row, "calendar_id") or context.calendar_id,
        timezone=_text_attr(row, "timezone") or context.timezone,
        open_kobo=getattr(row, "open_kobo", None),
        high_kobo=getattr(row, "high_kobo", None),
        low_kobo=getattr(row, "low_kobo", None),
        close_kobo=getattr(row, "close_kobo", None),
        raw_close_kobo=getattr(row, "raw_close_kobo", None),
        volume_shares=getattr(row, "volume_shares", None),
        deals_count=getattr(row, "deals_count", None),
        traded_value_kobo=getattr(row, "traded_value_kobo", None),
        adjustment_factor=_factor_of(row),
        quality_flags=_flag_tuple(getattr(row, "quality_flags", None)),
        source_ref=_text_attr(row, "source_ref"),
        snapshot_id=_text_attr(row, "snapshot_id"),
    )


def _flag_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(flag) for flag in value)


def _rows_of(rows: Sequence[Any] | None, validation_report: Any | None) -> Sequence[Any]:
    if rows is not None:
        return rows
    if validation_report is None:
        raise DatasetBuildError(
            "build_dataset needs rows or a validation report exposing .rows"
        )
    report_rows = getattr(validation_report, "rows", None)
    if report_rows is None:
        raise DatasetBuildError("validation report exposes no .rows")
    return report_rows


def _exclusions_of(*sources: Any) -> tuple[Exclusion, ...]:
    collected: list[Exclusion] = []
    for source in sources:
        if source is None:
            continue
        for item in getattr(source, "exclusions", ()) or ():
            if isinstance(item, Exclusion):
                collected.append(item)
    return tuple(collected)


def _date_ranges(sessions: Sequence[SessionRecord]) -> dict[str, list[str]]:
    bounds: dict[str, list[date]] = {}
    for row in sessions:
        current = bounds.setdefault(row.instrument_id, [])
        if not current:
            current.extend([row.session_date, row.session_date])
        else:
            current[0] = min(current[0], row.session_date)
            current[1] = max(current[1], row.session_date)
    return {
        instrument_id: [current[0].isoformat(), current[1].isoformat()]
        for instrument_id, current in bounds.items()
    }


# --------------------------------------------------------------------------
# public entry point
# --------------------------------------------------------------------------


def build_dataset(
    rows: Sequence[Any] | None = None,
    validation_report: Any | None = None,
    *,
    context: BuildContext | None = None,
    adapter: Any | None = None,
    calendar: Any | None = None,
    calendar_id: str | None = None,
    calendar_version: str | None = None,
    instrument_id: str | None = None,
    timezone: str | None = None,
    adjustment_basis: str | None = None,
    units: Mapping[str, str] | None = None,
    snapshot_ids: Sequence[str] | None = None,
    retrieval_started_utc: str | None = None,
    retrieval_finished_utc: str | None = None,
    derived_from: Sequence[str] | None = None,
    licensing_mode: str | None = None,
) -> DatasetBuild:
    """Build an AnalyticalDataset from validated canonical rows.

    ``rows`` wins when given; pass ``rows=None`` to build from
    ``validation_report.rows`` instead. The returned manifest records the adapter
    provenance, the constituent snapshot ids, the calendar, the units dictionary
    and every exclusion applied on the way in.
    """
    resolved = _resolve_context(
        context,
        adapter=adapter,
        calendar=calendar,
        calendar_id=calendar_id,
        calendar_version=calendar_version,
        instrument_id=instrument_id,
        timezone=timezone,
        adjustment_basis=adjustment_basis,
        units=units,
        snapshot_ids=snapshot_ids,
        retrieval_started_utc=retrieval_started_utc,
        retrieval_finished_utc=retrieval_finished_utc,
        derived_from=derived_from,
        licensing_mode=licensing_mode,
    )
    declared = resolved.instrument_id or (instrument_id or "")

    source_rows = tuple(_rows_of(rows, validation_report))
    sessions: list[SessionRecord] = []
    dropped: list[Exclusion] = []
    seen: dict[tuple[str, date], int] = {}

    for row in source_rows:
        record = _session_from_row(row, resolved, declared)
        key = (record.instrument_id, record.session_date)
        if key in seen:
            dropped.append(
                Exclusion(
                    instrument_id=record.instrument_id,
                    session_date=record.session_date,
                    field="session_date",
                    reason_code=DUPLICATE_SESSION_REASON,
                    policy="drop_row",
                    detail=(
                        f"duplicate session for {record.instrument_id} on "
                        f"{record.session_date.isoformat()}; first row retained "
                        f"(row {seen[key]})"
                    ),
                )
            )
            continue
        seen[key] = len(sessions)
        sessions.append(record)

    sessions.sort(key=lambda record: (record.session_date, record.instrument_id))
    instrument_ids = sorted({record.instrument_id for record in sessions})
    if len(instrument_ids) > 1:
        raise DatasetBuildError(
            "rows span multiple instruments "
            f"({', '.join(instrument_ids)}): an AnalyticalDataset is single-instrument, "
            "build one dataset per instrument"
        )

    manifest = DatasetManifest(
        dataset_id=compute_dataset_id(sessions, resolved.calendar_version),
        engine_version=ENGINE_VERSION,
        provider=resolved.adapter.provider,
        underlying_source=resolved.adapter.underlying_source,
        adapter_id=resolved.adapter.adapter_id,
        adapter_version=resolved.adapter.adapter_version,
        snapshot_ids=resolved.snapshot_ids,
        retrieval_started_utc=resolved.retrieval_started_utc,
        retrieval_finished_utc=resolved.retrieval_finished_utc,
        calendar_id=resolved.calendar_id or (sessions[0].calendar_id if sessions else ""),
        calendar_version=resolved.calendar_version,
        adjustment_basis=resolved.adjustment_basis,
        units=resolved.resolved_units(),
        per_instrument_date_ranges=_date_ranges(sessions),
        exclusions=_exclusions_of(validation_report) + tuple(dropped),
        licensing_mode=resolved.resolved_licensing_mode(),
        row_count=len(sessions),
        derived_from=resolved.derived_from,
    )

    dataset = AnalyticalDataset(
        instrument_id=instrument_ids[0] if instrument_ids else declared,
        calendar_id=manifest.calendar_id,
        calendar_version=manifest.calendar_version,
        sessions=tuple(sessions),
        manifest=manifest,
        schema_version=SCHEMA_VERSION,
    )
    return DatasetBuild(
        dataset=dataset, manifest=manifest, validation_report=validation_report
    )


_OVERRIDE_KEYS = (
    "adapter",
    "calendar",
    "calendar_id",
    "calendar_version",
    "instrument_id",
    "timezone",
    "adjustment_basis",
    "units",
    "snapshot_ids",
    "retrieval_started_utc",
    "retrieval_finished_utc",
    "derived_from",
    "licensing_mode",
)


def _resolve_context(
    context: BuildContext | None,
    **overrides: Any,
) -> BuildContext:
    if context is not None:
        supplied = [key for key, value in overrides.items() if value is not None and key in _OVERRIDE_KEYS]
        if supplied:
            raise DatasetBuildError(
                "pass either a BuildContext or per-build provenance "
                f"({', '.join(supplied)}), not both"
            )
        return context
    adapter = overrides.get("adapter")
    calendar = overrides.get("calendar")
    if adapter is None and calendar is None:
        raise DatasetBuildError(
            "build_dataset needs adapter provenance (AdapterMeta, adapter object, or a "
            "BuildContext) to fill the dataset manifest"
        )
    licensing_mode = overrides.get("licensing_mode")
    return BuildContext(
        adapter=AdapterMeta.coerce(adapter, licensing_mode),
        snapshot_ids=tuple(overrides.get("snapshot_ids") or ()),
        retrieval_started_utc=overrides.get("retrieval_started_utc") or "",
        retrieval_finished_utc=overrides.get("retrieval_finished_utc") or "",
        calendar_id=(
            overrides["calendar_id"]
            if overrides.get("calendar_id") is not None
            else str(getattr(calendar, "calendar_id", "") or "")
        ),
        calendar_version=(
            overrides["calendar_version"]
            if overrides.get("calendar_version") is not None
            else str(getattr(calendar, "calendar_version", "") or "")
        ),
        adjustment_basis=overrides.get("adjustment_basis") or DEFAULT_ADJUSTMENT_BASIS,
        units=overrides.get("units") or dict(DEFAULT_UNITS),
        timezone=(
            overrides.get("timezone")
            or str(getattr(calendar, "timezone", "") or "")
            or DEFAULT_TIMEZONE
        ),
        derived_from=tuple(overrides.get("derived_from") or ()),
        licensing_mode=licensing_mode or str(getattr(calendar, "licensing_mode", "") or ""),
        instrument_id=overrides.get("instrument_id") or "",
    )


__all__ = [
    "DEFAULT_ADJUSTMENT_BASIS",
    "DEFAULT_TIMEZONE",
    "DEFAULT_UNITS",
    "DUPLICATE_SESSION_REASON",
    "LICENSING_DEMONSTRATION",
    "LICENSING_INTERNAL",
    "AdapterMeta",
    "BuildContext",
    "DatasetBuild",
    "DatasetBuildError",
    "build_context",
    "build_dataset",
]