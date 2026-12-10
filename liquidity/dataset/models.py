"""Frozen dataset contracts (docs/contracts.md section 2-3).

This module must not import pandas: these dataclasses are the single source of
truth, and parquet/DataFrame conversion lives entirely in dataset/serialize.py.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from typing import Any, Iterator, Sequence

from .. import ENGINE_VERSION


@dataclass(frozen=True)
class SessionRecord:
    instrument_id: str
    session_date: date
    calendar_id: str
    timezone: str
    open_kobo: int | None
    high_kobo: int | None
    low_kobo: int | None
    close_kobo: int | None
    raw_close_kobo: int | None
    volume_shares: int | None  # None = MISSING, 0 = CONFIRMED-NO-TRADE
    deals_count: int | None
    traded_value_kobo: int | None  # supplied only; never computed
    adjustment_factor: Fraction
    quality_flags: tuple[str, ...]
    source_ref: str
    snapshot_id: str

    def canonical_dict(self) -> dict[str, Any]:
        def num(frac: Fraction) -> dict[str, int]:
            return {"num": frac.numerator, "den": frac.denominator}

        return {
            "instrument_id": self.instrument_id,
            "session_date": self.session_date.isoformat(),
            "calendar_id": self.calendar_id,
            "timezone": self.timezone,
            "open_kobo": self.open_kobo,
            "high_kobo": self.high_kobo,
            "low_kobo": self.low_kobo,
            "close_kobo": self.close_kobo,
            "raw_close_kobo": self.raw_close_kobo,
            "volume_shares": self.volume_shares,
            "deals_count": self.deals_count,
            "traded_value_kobo": self.traded_value_kobo,
            "adjustment_factor": num(self.adjustment_factor),
            "quality_flags": sorted(self.quality_flags),
            "source_ref": self.source_ref,
            "snapshot_id": self.snapshot_id,
        }


@dataclass(frozen=True)
class Exclusion:
    """Row-level auditable exclusion; every dropped/flagged row keeps its reason."""

    instrument_id: str
    session_date: date
    field: str
    reason_code: str  # unit_conflict | contradiction | duplicate_session | adjustment_basis | outlier_rejected
    policy: str  # quarantine_value | drop_row | flag_only
    detail: str

    def canonical_dict(self) -> dict[str, Any]:
        d = dict(self.__dict__)
        d["session_date"] = self.session_date.isoformat()
        return d


@dataclass(frozen=True)
class DatasetManifest:
    manifest_version: str = "1.0"
    dataset_id: str = ""
    engine_version: str = ENGINE_VERSION
    provider: str = ""
    underlying_source: str = ""
    adapter_id: str = ""
    adapter_version: str = ""
    snapshot_ids: tuple[str, ...] = ()
    retrieval_started_utc: str = ""
    retrieval_finished_utc: str = ""
    calendar_id: str = ""
    calendar_version: str = ""
    adjustment_basis: str = ""  # unadjusted | price_only | price_volume_value
    units: dict[str, str] = field(default_factory=dict)
    per_instrument_date_ranges: dict[str, list[str]] = field(default_factory=dict)
    exclusions: tuple[Exclusion, ...] = ()
    licensing_mode: str = "internal_research_only"
    row_count: int = 0
    derived_from: tuple[str, ...] = ()

    def canonical_dict(self) -> dict[str, Any]:
        d = dict(self.__dict__)
        d["exclusions"] = [e.canonical_dict() for e in self.exclusions]
        return d


@dataclass(frozen=True)
class AnalyticalDataset:
    instrument_id: str
    calendar_id: str
    calendar_version: str
    sessions: tuple[SessionRecord, ...]  # sorted by session_date
    manifest: DatasetManifest
    schema_version: str = "1.0"

    @property
    def session_count(self) -> int:
        return len(self.sessions)

    @property
    def date_range(self) -> tuple[date, date]:
        return self.sessions[0].session_date, self.sessions[-1].session_date

    def index_of(self, session_date: date) -> int | None:
        for i, rec in enumerate(self.sessions):
            if rec.session_date == session_date:
                return i
        return None

    def sessions_before(self, index: int) -> tuple[SessionRecord, ...]:
        """Sessions strictly before position `index` (1-based position semantics)."""
        return self.sessions[: index - 1]

    def rows_usable(self) -> tuple[SessionRecord, ...]:
        """Rows with no blocking-quality flags (missing/suspended are not usable)."""
        blocking = {"missing_row", "volume_suppressed", "suspended_session", "unit_conflict"}
        return tuple(r for r in self.sessions if not (blocking & set(r.quality_flags)))

    def iter_records(self) -> Iterator[SessionRecord]:
        return iter(self.sessions)


def compute_dataset_id(
    sessions: Sequence[SessionRecord], calendar_version: str, engine_version: str = ENGINE_VERSION
) -> str:
    """Content-addressed id: sessions + calendar version + engine version. No timestamps."""
    payload = {
        "sessions": [r.canonical_dict() for r in sessions],
        "calendar_version": calendar_version,
        "engine_version": engine_version,
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return f"ds:{hashlib.sha256(blob).hexdigest()}"