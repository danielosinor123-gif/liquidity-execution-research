"""Market-agnostic reference adapter over a CSV file (docs/blueprint-phase2.md).

This adapter exists to prove that ingestion is *not* NGX-specific: it knows
nothing about Nigerian equities, calendars, currencies, or kobo semantics beyond
"money is an integer in whatever unit the file uses". Given a CSV path with a
header it produces the same :class:`~liquidity.adapters.base.CanonicalRow`
records as any other adapter, so swapping in a licensed dataset is a change of
adapter, never a change of engine.

Required columns
    ``instrument_id``, ``session_date`` (ISO ``YYYY-MM-DD``), ``close_kobo``,
    ``volume_shares`` (empty cell = **not supplied**, which is NOT the same as a
    zero).

Optional columns (absent or empty -> ``None``)
    ``original_instrument_id``, ``open_kobo``, ``high_kobo``, ``low_kobo``,
    ``raw_close_kobo``, ``deals_count``, ``traded_value_kobo``,
    ``adjustment_factor`` (``"num/den"``), ``quality_flags`` (``"|"``-separated).

Nothing is inferred, filled, or re-based: a missing price stays missing.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, replace
from datetime import date
from fractions import Fraction
from io import StringIO
from pathlib import Path
from typing import Iterator, Sequence

from ..exact import fraction_from_str
from .base import CanonicalRow, FetchRequest, SourceAdapter, SourcePayload

REQUIRED_CSV_COLUMNS = ("instrument_id", "session_date", "close_kobo", "volume_shares")
OPTIONAL_CSV_COLUMNS = (
    "original_instrument_id",
    "open_kobo",
    "high_kobo",
    "low_kobo",
    "raw_close_kobo",
    "deals_count",
    "traded_value_kobo",
    "adjustment_factor",
    "quality_flags",
)


def _cell_int(text: str, column: str) -> int | None:
    text = text.strip()
    if text == "":
        return None  # empty means "not supplied" — never zero
    try:
        return int(text)
    except ValueError as exc:
        raise ValueError(f"csv column {column!r} is not an integer: {text!r}") from exc


@dataclass(frozen=True)
class CsvSource:
    """A parsed CSV row, before any normalisation (diagnostics/round-trip helper)."""

    instrument_id: str
    original_instrument_id: str
    session_date: date
    open_kobo: int | None
    high_kobo: int | None
    low_kobo: int | None
    close_kobo: int | None
    raw_close_kobo: int | None
    volume_shares: int | None
    deals_count: int | None
    traded_value_kobo: int | None
    adjustment_factor: Fraction
    quality_flags: tuple[str, ...]

    def to_canonical_row(self) -> CanonicalRow:
        return CanonicalRow(
            instrument_id=self.instrument_id,
            session_date=self.session_date,
            open_kobo=self.open_kobo,
            high_kobo=self.high_kobo,
            low_kobo=self.low_kobo,
            close_kobo=self.close_kobo,
            volume_shares=self.volume_shares,
            deals_count=self.deals_count,
            traded_value_kobo=self.traded_value_kobo,
            original_instrument_id=self.original_instrument_id,
            raw_close_kobo=self.raw_close_kobo,
            adjustment_factor=self.adjustment_factor,
            quality_flags=self.quality_flags,
            source_ref="",
            snapshot_id="",
        )


def parse_csv_rows(raw: bytes, encoding: str = "utf-8") -> tuple[CsvSource, ...]:
    """Parse CSV bytes into rows. Raises on a missing required column or bad integer."""
    reader = csv.reader(StringIO(raw.decode(encoding), newline=""))
    try:
        header = [name.strip() for name in next(reader)]
    except StopIteration as exc:
        raise ValueError("CSV source is empty: no header row") from exc
    for column in REQUIRED_CSV_COLUMNS:
        if column not in header:
            raise ValueError(f"CSV source is missing required column {column!r}")
    index = {name: i for i, name in enumerate(header)}
    width = len(header)

    def cell(record: Sequence[str], column: str) -> str:
        position = index.get(column, -1)
        if position < 0 or position >= len(record):
            return ""
        return record[position].strip()

    rows: list[CsvSource] = []
    for line_no, record in enumerate(reader, start=2):
        if not record or all(value.strip() == "" for value in record):
            continue
        if len(record) != width:
            raise ValueError(
                f"CSV source line {line_no} has {len(record)} cells, expected {width}"
            )
        flags_text = cell(record, "quality_flags")
        factor_text = cell(record, "adjustment_factor")
        rows.append(
            CsvSource(
                instrument_id=cell(record, "instrument_id"),
                original_instrument_id=cell(record, "original_instrument_id"),
                session_date=date.fromisoformat(cell(record, "session_date")),
                open_kobo=_cell_int(cell(record, "open_kobo"), "open_kobo"),
                high_kobo=_cell_int(cell(record, "high_kobo"), "high_kobo"),
                low_kobo=_cell_int(cell(record, "low_kobo"), "low_kobo"),
                close_kobo=_cell_int(cell(record, "close_kobo"), "close_kobo"),
                raw_close_kobo=_cell_int(cell(record, "raw_close_kobo"), "raw_close_kobo"),
                volume_shares=_cell_int(cell(record, "volume_shares"), "volume_shares"),
                deals_count=_cell_int(cell(record, "deals_count"), "deals_count"),
                traded_value_kobo=_cell_int(cell(record, "traded_value_kobo"), "traded_value_kobo"),
                adjustment_factor=fraction_from_str(factor_text or "1/1"),
                quality_flags=tuple(f for f in flags_text.split("|") if f),
            )
        )
    return tuple(rows)


class CsvFileAdapter:
    """Reads one local CSV file and yields canonical rows. No market-specific logic."""

    adapter_id = "csv_file"
    adapter_version = "1.0"

    def __init__(
        self,
        path: str | Path,
        *,
        provider: str = "local_csv",
        underlying_source: str | None = None,
        license_tier: str = "unverified_local_copy",
        encoding: str = "utf-8",
        timezone: str = "UTC",
    ) -> None:
        self.path = Path(path)
        self.provider = provider
        self.underlying_source = underlying_source or str(self.path)
        self.license_tier = license_tier
        self.encoding = encoding
        self.timezone = timezone
        self._request: FetchRequest | None = None

    def licensing_mode(self) -> str:
        """A local file's licence is unknown: treat it as internal research only."""
        return "internal_research_only"

    def uri(self) -> str:
        return self.path.resolve().as_uri()

    def fetch(self, request: FetchRequest) -> SourcePayload:
        """Read the whole file into one immutable payload (no partial reads)."""
        self._request = request
        if not self.path.exists():
            raise FileNotFoundError(f"CSV source not found: {self.path}")
        return SourcePayload(
            raw_bytes=self.path.read_bytes(),
            media_type="text/csv",
            encoding=self.encoding,
            uri=self.uri(),
            provider=self.provider,
            underlying_source=self.underlying_source,
            license_tier=self.license_tier,
        )

    def parse(self, payload: SourcePayload) -> Iterator[CanonicalRow]:
        """Map the file to canonical rows, honouring the request's instruments/dates."""
        request = self._request
        wanted = set(request.instrument_ids) if request else set()
        start = request.start if request else None
        end = request.end if request else None
        for row in parse_csv_rows(payload.raw_bytes, payload.encoding):
            if wanted and row.instrument_id not in wanted:
                continue
            if start is not None and row.session_date < start:
                continue
            if end is not None and row.session_date > end:
                continue
            canonical = row.to_canonical_row()
            yield replace(
                canonical,
                source_ref=f"csv://{self.path.name}#{row.session_date.isoformat()}",
                timezone=self.timezone,
            )