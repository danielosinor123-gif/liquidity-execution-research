"""Source adapters.

The registry maps a stable adapter id to a ready adapter instance, so a caller
(name a pipeline, a notebook, or a test) can select a source without importing
implementation modules:

    ``get_adapter("synthetic:demo")``  -> ``SyntheticAdapter(SyntheticProfile.DEMO)``
    ``get_adapter("csv_file")``        -> ``CsvFileAdapter(<default path>)``

Registering a new source is deliberately a one-line change here; everything else
in the platform consumes canonical rows and never learns which adapter produced
them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterator

from .base import CanonicalRow, FetchRequest, SourceAdapter, SourcePayload
from .csv_source import (
    OPTIONAL_CSV_COLUMNS,
    REQUIRED_CSV_COLUMNS,
    CsvFileAdapter,
    CsvSource,
    parse_csv_rows,
)
from .synthetic import (
    AVERAGE_DEAL_SIZE_SHARES,
    MISSING_SESSION,
    NO_TRADE_SESSIONS,
    ORIGINAL_INSTRUMENT_ID,
    PRE_START_SESSIONS,
    PRICE_DECLINE_TARGET_KOBO,
    PRICE_FADE_END_KOBO,
    PRICE_NO_TRADE_KOBO,
    PRICE_SPIKE_KOBO,
    REPLAY_SESSIONS,
    SPIKE_SESSION,
    SPLIT_ADJUSTMENT_FACTOR,
    SPLIT_EFFECTIVE_SESSION,
    SYNTHETIC_FIRST_SESSION_DATE,
    SYNTHETIC_INSTRUMENT_ID,
    SYNTHETIC_SEED,
    SYNTHETIC_SIGMA,
    SyntheticAdapter,
    SyntheticProfile,
    SyntheticWindow,
    generate_rows,
    price_central_kobo,
    replay_session_of,
    rows_from_csv_bytes,
    rows_to_csv_bytes,
    session_stage,
    synthetic_session_dates,
    synthetic_window,
    volume_central_shares,
)

DEFAULT_CSV_PATH = Path("data/raw/reference_market_extract.csv")

ADAPTERS: dict[str, SourceAdapter] = {
    f"synthetic:{SyntheticProfile.DEMO.value.lower()}": SyntheticAdapter(SyntheticProfile.DEMO),
    f"synthetic:{SyntheticProfile.SPLIT_ADJUSTED.value.lower()}": SyntheticAdapter(
        SyntheticProfile.SPLIT_ADJUSTED
    ),
    f"synthetic:{SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY.value.lower()}": SyntheticAdapter(
        SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY
    ),
    f"synthetic:{SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_VALUE_STALE.value.lower()}": SyntheticAdapter(
        SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_VALUE_STALE
    ),
    "csv_file": CsvFileAdapter(DEFAULT_CSV_PATH),
}


def adapter_ids() -> tuple[str, ...]:
    return tuple(sorted(ADAPTERS))


def get_adapter(adapter_id: str) -> SourceAdapter:
    """Look up a registered adapter by id. Fails loudly on an unknown source."""
    try:
        return ADAPTERS[adapter_id]
    except KeyError:
        raise KeyError(
            f"unknown adapter id {adapter_id!r}; registered ids: {', '.join(adapter_ids())}"
        ) from None


def register_adapter(adapter_id: str, adapter: SourceAdapter) -> None:
    """Add or replace a registered adapter (one line, no engine changes)."""
    if not adapter_id:
        raise ValueError("adapter id must not be empty")
    ADAPTERS[adapter_id] = adapter


__all__ = [
    "ADAPTERS",
    "AVERAGE_DEAL_SIZE_SHARES",
    "CanonicalRow",
    "CsvFileAdapter",
    "CsvSource",
    "DEFAULT_CSV_PATH",
    "FetchRequest",
    "MISSING_SESSION",
    "NO_TRADE_SESSIONS",
    "OPTIONAL_CSV_COLUMNS",
    "ORIGINAL_INSTRUMENT_ID",
    "PRE_START_SESSIONS",
    "PRICE_DECLINE_TARGET_KOBO",
    "PRICE_FADE_END_KOBO",
    "PRICE_NO_TRADE_KOBO",
    "PRICE_SPIKE_KOBO",
    "REPLAY_SESSIONS",
    "REQUIRED_CSV_COLUMNS",
    "SourceAdapter",
    "SourcePayload",
    "SPIKE_SESSION",
    "SPLIT_ADJUSTMENT_FACTOR",
    "SPLIT_EFFECTIVE_SESSION",
    "SYNTHETIC_FIRST_SESSION_DATE",
    "SYNTHETIC_INSTRUMENT_ID",
    "SYNTHETIC_SEED",
    "SYNTHETIC_SIGMA",
    "SyntheticAdapter",
    "SyntheticProfile",
    "SyntheticWindow",
    "adapter_ids",
    "generate_rows",
    "get_adapter",
    "parse_csv_rows",
    "price_central_kobo",
    "register_adapter",
    "replay_session_of",
    "rows_from_csv_bytes",
    "rows_to_csv_bytes",
    "session_stage",
    "synthetic_session_dates",
    "synthetic_window",
    "volume_central_shares",
]