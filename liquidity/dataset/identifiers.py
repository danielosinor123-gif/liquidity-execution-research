"""Original -> canonical instrument identifier mapping (docs/contracts.md section 2).

A canonical internal identifier is either a normalized trading symbol
(``SYN:<SYMBOL>``) or a content hash of the original provider identifier
(``INST:sha256:<16 hex>``) when that identifier is opaque (UUIDs, long numeric
provider keys, anything outside ticker shape).

Original identifiers are never overwritten: this module produces a mapping
*table*, and the same original symbol resolving to different canonical ids over
time raises an identifier-change event rather than a silent re-key. Rows that
carry the ``identifier_change`` flag keep their original id in the mapping so
the event stays row-level auditable.

The functions here accept duck-typed rows: anything exposing the CanonicalRow
field set from docs/blueprint-phase2.md (adapters/base.py section), i.e.
``instrument_id`` plus an optional ``original_instrument_id``. Nothing in this
module imports pandas; it is pure stdlib.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Sequence

SYMBOL_PREFIX = "SYN:"
HASH_PREFIX = "INST:sha256:"

#: Accepted spellings of an already-canonical id. This module always *writes*
#: ``SYN:``/``INST:sha256:``; a ``SYN-`` spelled id that arrives from another
#: producer is preserved rather than re-keyed (re-keying must be an auditable
#: identifier-change event, never a silent rewrite).
_CANONICAL_PREFIXES = ("SYN:", "SYN-", "INST:sha256:", "INST:")

#: Additive quality flag raised on rows whose canonical id changed over time.
IDENTIFIER_CHANGE_FLAG = "identifier_change"

_SYMBOL_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9._-]{0,31}$")
_NUMERIC_KEY_PATTERN = re.compile(r"^\d{7,}$")
_UUID_PATTERN = re.compile(r"^[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}$")


class IdentifierError(ValueError):
    """Raised when an identifier cannot be normalized into a canonical id."""


@dataclass(frozen=True)
class IdentifierMapping:
    """One row of the original -> canonical identifier mapping table."""

    original_id: str
    normalized: str
    canonical_id: str
    kind: str  # "symbol" | "hashed"
    first_session_date: date | None = None
    last_session_date: date | None = None
    row_count: int = 0
    observed_ids: tuple[str, ...] = ()  # distinct canonical ids, in first-seen order
    first_seen_by_id: tuple[tuple[str, str], ...] = ()  # (canonical_id, iso date)


@dataclass(frozen=True)
class IdentifierChangeEvent:
    """The same original identifier resolved to a different canonical id over time."""

    original_id: str
    normalized: str
    session_date: date | None
    previous_canonical_id: str
    new_canonical_id: str
    kind: str  # "recorded_id_conflict" | "rule_mismatch"
    detail: str


def normalize_instrument_id(original_id: str) -> str:
    """Canonical text form of a raw identifier: NFKC, no whitespace, upper-case."""
    if original_id is None:
        raise IdentifierError("instrument identifier must not be None")
    text = unicodedata.normalize("NFKC", str(original_id)).upper()
    return "".join(ch for ch in text.strip() if ch.isprintable() and not ch.isspace())


def is_symbol_like(normalized: str) -> bool:
    """True when a normalized identifier looks like a trading symbol (ticker)."""
    if not normalized:
        return False
    if not _SYMBOL_PATTERN.match(normalized):
        return False
    if _UUID_PATTERN.match(normalized):
        return False
    if _NUMERIC_KEY_PATTERN.match(normalized):
        return False  # long numeric provider key, not a symbol
    return True


def canonical_instrument_id(original_id: str) -> str:
    """SYN:<SYMBOL> for symbol-like ids, INST:sha256:<16 hex> for opaque ones."""
    normalized = normalize_instrument_id(original_id)
    if is_symbol_like(normalized):
        return f"{SYMBOL_PREFIX}{normalized}"
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    return f"{HASH_PREFIX}{digest}"


def identifier_kind(canonical_id: str) -> str:
    """"symbol" or "hashed", derived from the canonical id prefix."""
    if not is_canonical_instrument_id(canonical_id):
        raise IdentifierError(f"not a canonical instrument id: {canonical_id!r}")
    if canonical_id.startswith(SYMBOL_PREFIX) or canonical_id.startswith("SYN-"):
        return "symbol"
    return "hashed"


def is_canonical_instrument_id(value: str) -> bool:
    """True when a value already carries a canonical (SYN:/INST:) id marker."""
    return bool(value) and value.startswith(_CANONICAL_PREFIXES)


@dataclass(frozen=True)
class _RowView:
    """Normalized read of one duck-typed row: original id, recorded id, date."""

    original_id: str
    original_is_recorded: bool  # True when the row carries no separate original id
    canonical_id: str
    session_date: date | None


def _row_view(row: Any) -> _RowView:
    original = getattr(row, "original_instrument_id", None)
    original_is_recorded = not (isinstance(original, str) and original.strip())
    if original_is_recorded:
        original = getattr(row, "instrument_id", "") or ""
    recorded = getattr(row, "instrument_id", "") or ""
    session_date = getattr(row, "session_date", None)
    if isinstance(session_date, str):
        session_date = date.fromisoformat(session_date)
    elif not isinstance(session_date, date):
        session_date = None
    return _RowView(
        original_id=str(original).strip(),
        original_is_recorded=original_is_recorded,
        canonical_id=str(recorded).strip(),
        session_date=session_date,
    )


def _resolve(view: _RowView) -> str:
    if view.canonical_id:
        return view.canonical_id
    if not view.original_id:
        return ""
    return canonical_instrument_id(view.original_id)


def _observe(rows: Iterable[Any]) -> list[tuple[_RowView, str]]:
    seen: list[tuple[_RowView, str]] = []
    for row in rows:
        view = _row_view(row)
        seen.append((view, _resolve(view)))
    return seen


def _first_seen_by_canonical(
    observed: Iterable[tuple[_RowView, str]],
) -> dict[str, dict[str, date]]:
    """normalized original key -> {canonical id: first session date}."""
    first: dict[str, dict[str, date]] = {}
    for view, canonical_id in observed:
        if not view.original_id or not canonical_id or view.session_date is None:
            continue
        key = normalize_instrument_id(view.original_id)
        first.setdefault(key, {}).setdefault(canonical_id, view.session_date)
    return first


def build_identifier_mapping(rows: Iterable[Any]) -> dict[str, IdentifierMapping]:
    """Mapping table keyed by normalized original id, deterministic ordering.

    The table never drops an original identifier: every distinct original id
    seen in ``rows`` keeps its row count, date range, and observed canonical ids.
    """
    observed = _observe(rows)
    first_seen = _first_seen_by_canonical(observed)
    entries: dict[str, dict[str, Any]] = {}
    for view, canonical_id in observed:
        key = normalize_instrument_id(view.original_id)
        entry = entries.get(key)
        if entry is None:
            entry = {
                "original_id": view.original_id,
                "normalized": key,
                "kind": identifier_kind(canonical_id) if canonical_id else "",
                "observed": [],
                "dates": [],
                "count": 0,
                "canonical": canonical_id,
            }
            entries[key] = entry
        entry["count"] += 1
        if canonical_id and canonical_id not in entry["observed"]:
            entry["observed"].append(canonical_id)
        if view.session_date is not None:
            entry["dates"].append(view.session_date)

    mapping: dict[str, IdentifierMapping] = {}
    for key in sorted(entries):
        entry = entries[key]
        dates: list[date] = entry["dates"]
        resolved = entry["canonical"] or (entry["observed"][0] if entry["observed"] else "")
        mapping[key] = IdentifierMapping(
            original_id=entry["original_id"],
            normalized=key,
            canonical_id=resolved,
            kind=entry["kind"] or (identifier_kind(resolved) if resolved else ""),
            first_session_date=min(dates) if dates else None,
            last_session_date=max(dates) if dates else None,
            row_count=entry["count"],
            observed_ids=tuple(entry["observed"]),
            first_seen_by_id=tuple(
                (canonical_id, seen.isoformat())
                for canonical_id, seen in sorted(first_seen.get(key, {}).items())
            ),
        )
    return mapping


def detect_identifier_change(
    rows: Iterable[Any],
) -> tuple[dict[str, IdentifierMapping], tuple[IdentifierChangeEvent, ...]]:
    """Return (mapping table, change events) for a row sequence.

    An event fires when one original identifier resolves to more than one
    canonical id:

    * ``recorded_id_conflict`` - the rows themselves carry different canonical
      ids for the same original identifier (the provider re-labelled it, or the
      normalization rule changed between builds).
    * ``rule_mismatch`` - the recorded canonical id disagrees with the
      canonical id this module computes from the preserved original identifier.
    """
    observed = _observe(rows)
    mapping = build_identifier_mapping(rows)
    first_seen = _first_seen_by_canonical(observed)
    events: list[IdentifierChangeEvent] = []

    recorded: dict[str, dict[str, Any]] = {}
    recomputed: dict[str, dict[str, Any]] = {}
    for view, canonical_id in observed:
        if not view.original_id or not canonical_id:
            continue
        key = normalize_instrument_id(view.original_id)
        bucket = recorded.setdefault(key, {"original": view.original_id, "ids": []})
        if canonical_id not in bucket["ids"]:
            bucket["ids"].append(canonical_id)
        if not view.original_is_recorded:
            expected = canonical_instrument_id(view.original_id)
            if expected != canonical_id:
                mismatched = recomputed.setdefault(
                    key, {"original": view.original_id, "expected": expected, "seen": []}
                )
                if canonical_id not in mismatched["seen"]:
                    mismatched["seen"].append(canonical_id)

    for key, bucket in recorded.items():
        ids: list[str] = bucket["ids"]
        if len(ids) < 2:
            continue
        previous_id, new_id = ids[0], ids[-1]
        events.append(
            IdentifierChangeEvent(
                original_id=bucket["original"],
                normalized=key,
                session_date=first_seen.get(key, {}).get(new_id),
                previous_canonical_id=previous_id,
                new_canonical_id=new_id,
                kind="recorded_id_conflict",
                detail=(
                    f"original identifier {bucket['original']!r} resolved to "
                    f"{len(ids)} canonical ids over time: {', '.join(ids)}"
                ),
            )
        )

    for key, bucket in recomputed.items():
        if len(bucket["seen"]) < 2:
            continue
        observed_ids = mapping[key].observed_ids
        events.append(
            IdentifierChangeEvent(
                original_id=bucket["original"],
                normalized=key,
                session_date=first_seen.get(key, {}).get(observed_ids[-1]),
                previous_canonical_id=observed_ids[0],
                new_canonical_id=bucket["expected"],
                kind="rule_mismatch",
                detail=(
                    f"recorded canonical ids {', '.join(bucket['seen'])} disagree with the "
                    f"identifier derived from the preserved original "
                    f"{bucket['expected']!r}; the normalization rule changed between builds"
                ),
            )
        )

    return mapping, tuple(events)


def canonical_ids_for_rows(rows: Iterable[Any]) -> tuple[str, ...]:
    """Resolved canonical id per row, in row order (empty string when unknown)."""
    return tuple(canonical_id for _, canonical_id in _observe(rows))


def identifier_change_dates(
    events: Sequence[IdentifierChangeEvent],
) -> dict[str, tuple[date, ...]]:
    """Session dates on which an identifier change was observed, per original id."""
    dates: dict[str, list[date]] = {}
    for event in events:
        if event.session_date is None:
            dates.setdefault(event.original_id, [])
            continue
        dates.setdefault(event.original_id, []).append(event.session_date)
    return {key: tuple(sorted(values)) for key, values in dates.items()}


__all__ = [
    "HASH_PREFIX",
    "IDENTIFIER_CHANGE_FLAG",
    "SYMBOL_PREFIX",
    "IdentifierChangeEvent",
    "IdentifierError",
    "IdentifierMapping",
    "build_identifier_mapping",
    "canonical_ids_for_rows",
    "canonical_instrument_id",
    "detect_identifier_change",
    "identifier_kind",
    "identifier_change_dates",
    "is_canonical_instrument_id",
    "is_symbol_like",
    "normalize_instrument_id",
]