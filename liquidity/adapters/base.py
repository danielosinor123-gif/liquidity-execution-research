"""The frozen adapter boundary (docs/blueprint-phase2.md, section "adapters/base.py").

An adapter is a *source reader* and nothing else:

* ``fetch(request)`` returns one immutable :class:`SourcePayload` (raw bytes +
  provenance). It performs I/O; it never interprets.
* ``parse(payload)`` turns those bytes into pre-normalization
  :class:`CanonicalRow` records. It never repairs, fills, or re-bases data.

Adapters know nothing about calendars, policies, validation, or datasets: a
missing value arrives as ``None`` and stays ``None`` until the dataset builder
(or an auditable exclusion) decides otherwise. Money is integer kobo, shares are
whole numbers, and ``adjustment_factor`` is an exact ``Fraction`` — no float ever
enters a canonical row.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from fractions import Fraction
from typing import Iterator, Protocol


@dataclass(frozen=True)
class FetchRequest:
    """What a caller asks a source for. Adapters must never widen this silently."""

    provider: str
    instrument_ids: tuple[str, ...]
    start: date
    end: date


@dataclass(frozen=True)
class SourcePayload:
    """One immutable raw retrieval: bytes plus the provenance a snapshot needs."""

    raw_bytes: bytes
    media_type: str
    encoding: str
    uri: str
    provider: str
    underlying_source: str
    license_tier: str

    def decoded_text(self) -> str:
        """Decode with the declared encoding. Never guesses."""
        return self.raw_bytes.decode(self.encoding)


@dataclass(frozen=True)
class CanonicalRow:
    """Pre-normalization row.

    Same fields as ``dataset.models.SessionRecord``, but raw and un-validated:
    nothing here has been checked against a calendar, and no gap has been filled.
    ``original_instrument_id`` preserves the identifier exactly as the source
    spelled it, so a later identifier change is auditable instead of silent.
    """

    instrument_id: str
    session_date: date
    open_kobo: int | None
    high_kobo: int | None
    low_kobo: int | None
    close_kobo: int | None
    volume_shares: int | None
    deals_count: int | None
    traded_value_kobo: int | None
    original_instrument_id: str = ""
    raw_close_kobo: int | None = None
    adjustment_factor: Fraction = field(default=Fraction(1, 1))
    quality_flags: tuple[str, ...] = field(default_factory=tuple)
    source_ref: str = ""
    snapshot_id: str = ""
    calendar_id: str = ""
    timezone: str = ""

    def with_snapshot_id(self, snapshot_id: str) -> "CanonicalRow":
        """Return a copy bound to the immutable snapshot it was parsed from."""
        return replace(self, snapshot_id=snapshot_id)


class SourceAdapter(Protocol):
    """Structural type every adapter satisfies (see module docstring)."""

    adapter_id: str
    adapter_version: str

    def fetch(self, request: FetchRequest) -> SourcePayload: ...

    def parse(self, payload: SourcePayload) -> Iterator[CanonicalRow]: ...

    def licensing_mode(self) -> str: ...