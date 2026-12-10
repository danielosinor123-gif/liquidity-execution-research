"""Parquet/DataFrame codec for analytical datasets.

Every pandas and pyarrow call in this package lives here by construction
(blueprint section 1): ``dataset/models.py`` stays pandas-free so the frozen
dataclasses remain the single source of truth, and this module is the only
place where a SessionRecord becomes a row.

Wire format (contracts section 2 + 3):

* money, share counts and ratios ride as nullable pandas ``Int64``. A ``None``
  volume is null in parquet and ``None`` again in Python; it never becomes 0,
  because null means MISSING while 0 means confirmed no-trade.
* ``adjustment_factor`` rides as two ``Int64`` columns,
  ``adjustment_factor_num`` / ``adjustment_factor_den`` (rational_to_int_columns).
* ``quality_flags`` ride as one canonical JSON string column in row order.
* the dataset manifest is embedded in the parquet schema metadata under
  ``MANIFEST_METADATA_KEY`` (and mirrored to a ``<path>.manifest.json`` sidecar)
  so a single artifact carries its own provenance.

Hard rules enforced here:

* a float column is never silently cast to ``Int64``. Casting would truncate
  money, so a float dtype on an integer column raises :class:`SchemaError`.
* a missing required value raises :class:`SchemaError` instead of being
  defaulted (no forward-fill, no float inference).
* extra or missing columns are schema violations, not something to reindex away.
"""

from __future__ import annotations

import hashlib
import json
import math
import numbers
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable

from ..exact import fraction_from_str
from .models import AnalyticalDataset, DatasetManifest, Exclusion, SessionRecord

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

#: Version stamped on every AnalyticalDataset produced through this module.
SCHEMA_VERSION = "1.0"

#: Parquet schema-metadata key carrying the dataset manifest JSON.
MANIFEST_METADATA_KEY = "liquidity_dataset_manifest"

_TEXT_KINDS = frozenset({"text", "flags"})


class SchemaError(ValueError):
    """Raised when a frame violates the dataset schema (never repaired silently)."""


@dataclass(frozen=True)
class ColumnSpec:
    """One canonical column: ordered name plus its exact expected dtype."""

    name: str
    dtype: str
    kind: str  # text | date | kobo | shares | ratio | flags


COLUMN_SPEC: tuple[ColumnSpec, ...] = (
    ColumnSpec("instrument_id", "string", "text"),
    ColumnSpec("session_date", "datetime64[ns]", "date"),
    ColumnSpec("calendar_id", "string", "text"),
    ColumnSpec("timezone", "string", "text"),
    ColumnSpec("open_kobo", "Int64", "kobo"),
    ColumnSpec("high_kobo", "Int64", "kobo"),
    ColumnSpec("low_kobo", "Int64", "kobo"),
    ColumnSpec("close_kobo", "Int64", "kobo"),
    ColumnSpec("raw_close_kobo", "Int64", "kobo"),
    ColumnSpec("volume_shares", "Int64", "shares"),
    ColumnSpec("deals_count", "Int64", "shares"),
    ColumnSpec("traded_value_kobo", "Int64", "kobo"),
    ColumnSpec("adjustment_factor_num", "Int64", "ratio"),
    ColumnSpec("adjustment_factor_den", "Int64", "ratio"),
    ColumnSpec("quality_flags", "string", "flags"),
    ColumnSpec("source_ref", "string", "text"),
    ColumnSpec("snapshot_id", "string", "text"),
)

COLUMN_ORDER: tuple[str, ...] = tuple(spec.name for spec in COLUMN_SPEC)
COLUMN_DTYPES: dict[str, str] = {spec.name: spec.dtype for spec in COLUMN_SPEC}
COLUMN_KINDS: dict[str, str] = {spec.name: spec.kind for spec in COLUMN_SPEC}

KOBO_COLUMNS: tuple[str, ...] = tuple(s.name for s in COLUMN_SPEC if s.kind == "kobo")
SHARES_COLUMNS: tuple[str, ...] = tuple(s.name for s in COLUMN_SPEC if s.kind == "shares")
RATIO_COLUMNS: tuple[str, ...] = tuple(s.name for s in COLUMN_SPEC if s.kind == "ratio")
INT_COLUMNS: tuple[str, ...] = tuple(s.name for s in COLUMN_SPEC if s.dtype == "Int64")
TEXT_COLUMNS: tuple[str, ...] = tuple(
    s.name for s in COLUMN_SPEC if s.dtype == "string" and s.kind != "flags"
)
DATETIME_COLUMNS: tuple[str, ...] = tuple(s.name for s in COLUMN_SPEC if s.kind == "date")
FLAGS_COLUMN: str = "quality_flags"

ADJUSTMENT_FACTOR_NUM_COLUMN = "adjustment_factor_num"
ADJUSTMENT_FACTOR_DEN_COLUMN = "adjustment_factor_den"


# --------------------------------------------------------------------------
# rational <-> (num, den) Int64 columns
# --------------------------------------------------------------------------


def rational_to_int_columns(value: Fraction | int) -> tuple[int, int]:
    """Split a Fraction into its (numerator, denominator) Int64 column pair.

    Floats are rejected: a float ratio can never become a stored column without
    silently losing precision.
    """
    if isinstance(value, str):
        fraction = fraction_from_str(value)
    elif isinstance(value, Fraction):
        fraction = Fraction(value.numerator, value.denominator)
    elif isinstance(value, int) and not isinstance(value, bool):
        fraction = Fraction(value)
    else:
        raise SchemaError(
            "adjustment_factor must be a Fraction (or int), never "
            f"{type(value).__name__}: {value!r}"
        )
    if fraction.denominator < 0:
        fraction = Fraction(-fraction.numerator, -fraction.denominator)
    return fraction.numerator, fraction.denominator


def fraction_from_columns(numerator: Any, denominator: Any) -> Fraction:
    """Rebuild a Fraction from an Int64 (num, den) column pair."""
    num = _nullable_int_value(numerator, ADJUSTMENT_FACTOR_NUM_COLUMN)
    den = _nullable_int_value(denominator, ADJUSTMENT_FACTOR_DEN_COLUMN)
    if num is None or den is None:
        raise SchemaError("adjustment_factor columns must not be null")
    if den == 0:
        raise SchemaError(
            f"{ADJUSTMENT_FACTOR_DEN_COLUMN} must not be zero (got {den!r})"
        )
    return Fraction(num, den)


int_columns_to_rational = fraction_from_columns


# --------------------------------------------------------------------------
# quality flags <-> JSON string column
# --------------------------------------------------------------------------


def quality_flags_to_json(flags: Iterable[str]) -> str:
    """Canonical JSON text for a quality_flags cell: a compact array in row order."""
    values = [flag for flag in flags]
    if any(not isinstance(flag, str) for flag in values):
        raise SchemaError("quality_flags must be strings, never numeric or null")
    return json.dumps(values, separators=(",", ":"), ensure_ascii=True)


def quality_flags_from_json(text: Any) -> tuple[str, ...]:
    """Inverse of quality_flags_to_json; raises SchemaError on a non-array cell."""
    if not isinstance(text, str):
        raise SchemaError(
            f"{FLAGS_COLUMN} must hold JSON text, got {type(text).__name__}"
        )
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SchemaError(f"{FLAGS_COLUMN} holds invalid JSON: {text!r}") from exc
    if not isinstance(value, list):
        raise SchemaError(f"{FLAGS_COLUMN} must hold a JSON array: {text!r}")
    if any(not isinstance(flag, str) for flag in value):
        raise SchemaError(f"{FLAGS_COLUMN} must hold strings only: {text!r}")
    return tuple(value)


# --------------------------------------------------------------------------
# cell readers / writers (never cast, never truncate)
# --------------------------------------------------------------------------


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if value is pd.NaT:
        return True
    try:
        if value is pd.NA:
            return True
    except TypeError:  # pragma: no cover - non-identical comparisons
        pass
    if isinstance(value, float) and math.isnan(value):
        return True
    return False


def _nullable_int_value(value: Any, column: str) -> int | None:
    """Read one nullable-Int64 cell. A float cell is a schema error, never a cast."""
    if _is_missing(value):
        return None
    if isinstance(value, bool):
        raise SchemaError(f"column {column!r} holds a bool where an integer belongs")
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, float):
        raise SchemaError(
            f"column {column!r} holds float64 value {value!r}: kobo/shares must stay "
            "integer Int64; refusing to cast (casting would truncate money)"
        )
    raise SchemaError(
        f"column {column!r} holds {type(value).__name__} value {value!r}, expected nullable Int64"
    )


def _required_int_value(value: Any, column: str) -> int:
    number = _nullable_int_value(value, column)
    if number is None:
        raise SchemaError(f"column {column!r} must not be null")
    return number


def _required_text_value(value: Any, column: str) -> str:
    if _is_missing(value):
        raise SchemaError(f"column {column!r} must not be null")
    if not isinstance(value, str):
        raise SchemaError(
            f"column {column!r} must hold text, got {type(value).__name__}"
        )
    return str(value)


def _date_value(value: Any) -> object:
    from datetime import date as _date
    from datetime import datetime as _datetime

    if _is_missing(value):
        raise SchemaError("session_date must not be null")
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, _datetime):
        return value.date()
    if isinstance(value, _date):
        return value
    if isinstance(value, str):
        try:
            return _date.fromisoformat(value)
        except ValueError as exc:
            raise SchemaError(f"session_date is not an ISO date: {value!r}") from exc
    raise SchemaError(f"session_date holds {type(value).__name__}, expected a date")


# --------------------------------------------------------------------------
# DataFrame construction
# --------------------------------------------------------------------------


def _sorted_sessions(dataset: AnalyticalDataset) -> list[SessionRecord]:
    return sorted(dataset.sessions, key=lambda row: row.session_date)


def _int_cell(value: Any, column: str) -> int | None:
    """Validate one SessionRecord integer field before it reaches the frame."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise SchemaError(f"field {column!r} holds a bool where an integer belongs")
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, float):
        raise SchemaError(
            f"field {column!r} holds float {value!r}: kobo/shares must stay integer "
            "and are never truncated to Int64"
        )
    raise SchemaError(
        f"field {column!r} holds {type(value).__name__}, expected int or None"
    )


def _text_cell(value: Any, column: str) -> str:
    if value is None:
        raise SchemaError(f"field {column!r} must not be null")
    if not isinstance(value, str):
        raise SchemaError(f"field {column!r} must be str, got {type(value).__name__}")
    return value


def to_frame(dataset: AnalyticalDataset) -> pd.DataFrame:
    """AnalyticalDataset -> canonical DataFrame (exact COLUMN_ORDER and dtypes)."""
    validated: list[dict[str, Any]] = []
    for row in _sorted_sessions(dataset):
        num, den = rational_to_int_columns(row.adjustment_factor)
        validated.append(
            {
                "instrument_id": _text_cell(row.instrument_id, "instrument_id"),
                "session_date": row.session_date,
                "calendar_id": _text_cell(row.calendar_id, "calendar_id"),
                "timezone": _text_cell(row.timezone, "timezone"),
                "open_kobo": _int_cell(row.open_kobo, "open_kobo"),
                "high_kobo": _int_cell(row.high_kobo, "high_kobo"),
                "low_kobo": _int_cell(row.low_kobo, "low_kobo"),
                "close_kobo": _int_cell(row.close_kobo, "close_kobo"),
                "raw_close_kobo": _int_cell(row.raw_close_kobo, "raw_close_kobo"),
                "volume_shares": _int_cell(row.volume_shares, "volume_shares"),
                "deals_count": _int_cell(row.deals_count, "deals_count"),
                "traded_value_kobo": _int_cell(row.traded_value_kobo, "traded_value_kobo"),
                "adjustment_factor_num": num,
                "adjustment_factor_den": den,
                "quality_flags": quality_flags_to_json(row.quality_flags),
                "source_ref": _text_cell(row.source_ref, "source_ref"),
                "snapshot_id": _text_cell(row.snapshot_id, "snapshot_id"),
            }
        )
    # Integer columns are assigned as nullable Int64 from the validated Python
    # values: building the frame from mixed int/None records would let pandas
    # infer float64 and lose the null/0 distinction.
    frame = pd.DataFrame(validated, columns=COLUMN_ORDER)
    for column in INT_COLUMNS:
        frame[column] = pd.array([record[column] for record in validated], dtype="Int64")
    return _conform_dtypes(frame)


def _conform_dtypes(frame: pd.DataFrame) -> pd.DataFrame:
    """Force the exact COLUMN_SPEC dtypes without ever truncating a float."""
    out = frame.copy()
    for column in DATETIME_COLUMNS:
        if len(out) == 0:
            out[column] = pd.Series(dtype="datetime64[ns]")
        else:
            converted = pd.to_datetime(out[column], errors="raise")
            out[column] = converted.astype("datetime64[ns]")
    for column in TEXT_COLUMNS:
        out[column] = out[column].astype("string")
    out[FLAGS_COLUMN] = out[FLAGS_COLUMN].astype("string")
    for column in INT_COLUMNS:
        values: list[int | None] = []
        for value in out[column].tolist():
            values.append(_nullable_int_value(value, column))
        out[column] = pd.array(values, dtype="Int64")
    for spec in COLUMN_SPEC:
        actual = str(out[spec.name].dtype)
        if actual != spec.dtype:
            raise SchemaError(
                f"column {spec.name!r} could not be conformed to {spec.dtype!r} "
                f"(got {actual!r})"
            )
    out.index = pd.RangeIndex(len(out))
    return out


def _assert_dtype(column: pd.Series | Any, column_name: str) -> None:
    spec = COLUMN_DTYPES[column_name]
    kind = COLUMN_KINDS[column_name]
    actual = str(column.dtype)
    if kind in _TEXT_KINDS:
        if actual in {"string", "str", "object"}:
            return
        raise SchemaError(
            f"column {column_name!r} must be string (got {actual!r})"
        )
    if actual != spec:
        if kind in {"kobo", "shares"} and actual.startswith("float"):
            raise SchemaError(
                f"column {column_name!r} holds {kind} as {actual}: kobo/shares must "
                "stay nullable Int64 and a float is never cast (casting would "
                "truncate money)"
            )
        raise SchemaError(
            f"column {column_name!r} must have dtype {spec!r}, got {actual!r}"
        )


def from_frame(frame: Any, manifest: DatasetManifest) -> AnalyticalDataset:
    """DataFrame -> AnalyticalDataset, asserting the dtypes exactly.

    Never casts: a float money column raises SchemaError instead of being
    squeezed into Int64, and a null volume comes back as None, never 0.
    """
    if not isinstance(frame, pd.DataFrame):
        raise SchemaError(
            f"from_frame expects a pandas DataFrame, got {type(frame).__name__}"
        )
    missing = [column for column in COLUMN_ORDER if column not in frame.columns]
    if missing:
        raise SchemaError(f"frame is missing canonical columns: {', '.join(missing)}")
    extra = [column for column in frame.columns if column not in COLUMN_ORDER]
    if extra:
        raise SchemaError(
            f"frame has non-canonical columns: {', '.join(str(c) for c in extra)}"
        )
    for column in COLUMN_ORDER:
        _assert_dtype(frame[column], column)

    if manifest is None:
        raise SchemaError("from_frame requires the dataset manifest")
    if not isinstance(manifest, DatasetManifest):
        raise SchemaError(
            "from_frame expects a DatasetManifest, got "
            f"{type(manifest).__name__}"
        )

    sessions: list[SessionRecord] = []
    instrument_ids: set[str] = set()
    calendar_ids: set[str] = set()
    seen_dates: set[tuple[str, object]] = set()

    for position in range(len(frame)):
        instrument_id = _required_text_value(frame["instrument_id"].iloc[position], "instrument_id")
        session_date = _date_value(frame["session_date"].iloc[position])
        calendar_id = _required_text_value(frame["calendar_id"].iloc[position], "calendar_id")
        pair = (instrument_id, session_date)
        if pair in seen_dates:
            raise SchemaError(
                f"frame holds more than one row for {instrument_id} on {session_date.isoformat()}; "
                "duplicate sessions must be resolved before decoding"
            )
        seen_dates.add(pair)
        instrument_ids.add(instrument_id)
        calendar_ids.add(calendar_id)
        sessions.append(
            SessionRecord(
                instrument_id=instrument_id,
                session_date=session_date,
                calendar_id=calendar_id,
                timezone=_required_text_value(frame["timezone"].iloc[position], "timezone"),
                open_kobo=_nullable_int_value(frame["open_kobo"].iloc[position], "open_kobo"),
                high_kobo=_nullable_int_value(frame["high_kobo"].iloc[position], "high_kobo"),
                low_kobo=_nullable_int_value(frame["low_kobo"].iloc[position], "low_kobo"),
                close_kobo=_nullable_int_value(frame["close_kobo"].iloc[position], "close_kobo"),
                raw_close_kobo=_nullable_int_value(
                    frame["raw_close_kobo"].iloc[position], "raw_close_kobo"
                ),
                volume_shares=_nullable_int_value(frame["volume_shares"].iloc[position], "volume_shares"),
                deals_count=_nullable_int_value(frame["deals_count"].iloc[position], "deals_count"),
                traded_value_kobo=_nullable_int_value(
                    frame["traded_value_kobo"].iloc[position], "traded_value_kobo"
                ),
                adjustment_factor=fraction_from_columns(
                    frame[ADJUSTMENT_FACTOR_NUM_COLUMN].iloc[position],
                    frame[ADJUSTMENT_FACTOR_DEN_COLUMN].iloc[position],
                ),
                quality_flags=quality_flags_from_json(
                    frame[FLAGS_COLUMN].iloc[position]
                ),
                source_ref=_required_text_value(frame["source_ref"].iloc[position], "source_ref"),
                snapshot_id=_required_text_value(frame["snapshot_id"].iloc[position], "snapshot_id"),
            )
        )

    sessions.sort(key=lambda row: row.session_date)
    if len(instrument_ids) > 1:
        raise SchemaError(
            "frame spans multiple instruments "
            f"({', '.join(sorted(instrument_ids))}); an AnalyticalDataset is single-instrument, "
            "build one dataset per instrument"
        )
    if len(calendar_ids) > 1:
        raise SchemaError(
            "frame spans multiple calendars "
            f"({', '.join(sorted(calendar_ids))}); an AnalyticalDataset aligns to one calendar"
        )
    if manifest.row_count and manifest.row_count != len(sessions):
        raise SchemaError(
            f"manifest row_count {manifest.row_count} does not match the frame "
            f"({len(sessions)} rows)"
        )

    return AnalyticalDataset(
        instrument_id=(
            sessions[0].instrument_id
            if sessions
            else next(iter(manifest.per_instrument_date_ranges), "")
        ),
        calendar_id=(
            sessions[0].calendar_id if sessions else manifest.calendar_id
        ),
        calendar_version=manifest.calendar_version,
        sessions=tuple(sessions),
        manifest=manifest,
        schema_version=SCHEMA_VERSION,
    )


# --------------------------------------------------------------------------
# manifest codec
# --------------------------------------------------------------------------


def manifest_to_json(manifest: DatasetManifest) -> str:
    """Canonical JSON text for a dataset manifest."""
    return json.dumps(
        manifest.canonical_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )


def manifest_from_json(text: str) -> DatasetManifest:
    """Inverse of manifest_to_json."""
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SchemaError(f"dataset manifest is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise SchemaError("dataset manifest must be a JSON object")
    exclusions = tuple(
        Exclusion(
            instrument_id=str(item.get("instrument_id", "")),
            session_date=date_from_text(item.get("session_date", "")),
            field=str(item.get("field", "")),
            reason_code=str(item.get("reason_code", "")),
            policy=str(item.get("policy", "")),
            detail=str(item.get("detail", "")),
        )
        for item in payload.get("exclusions", [])
    )
    return DatasetManifest(
        manifest_version=str(payload.get("manifest_version", "1.0")),
        dataset_id=str(payload.get("dataset_id", "")),
        engine_version=str(payload.get("engine_version", "")),
        provider=str(payload.get("provider", "")),
        underlying_source=str(payload.get("underlying_source", "")),
        adapter_id=str(payload.get("adapter_id", "")),
        adapter_version=str(payload.get("adapter_version", "")),
        snapshot_ids=tuple(str(value) for value in payload.get("snapshot_ids", ())),
        retrieval_started_utc=str(payload.get("retrieval_started_utc", "")),
        retrieval_finished_utc=str(payload.get("retrieval_finished_utc", "")),
        calendar_id=str(payload.get("calendar_id", "")),
        calendar_version=str(payload.get("calendar_version", "")),
        adjustment_basis=str(payload.get("adjustment_basis", "")),
        units=dict(payload.get("units", {})),
        per_instrument_date_ranges={
            str(key): list(value) for key, value in payload.get("per_instrument_date_ranges", {}).items()
        },
        exclusions=exclusions,
        licensing_mode=str(payload.get("licensing_mode", "internal_research_only")),
        row_count=int(payload.get("row_count", 0)),
        derived_from=tuple(str(value) for value in payload.get("derived_from", ())),
    )


def date_from_text(value: Any) -> "date":
    from datetime import date as _date

    if isinstance(value, str) and value:
        return _date.fromisoformat(value)
    raise SchemaError(f"exclusion session_date missing or not an ISO date: {value!r}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# parquet
# --------------------------------------------------------------------------


def write_parquet(dataset: AnalyticalDataset, path: str | Path) -> str:
    """Write the dataset as parquet and return the file sha256 hex.

    The manifest is embedded in the parquet schema metadata and mirrored to a
    ``<path>.manifest.json`` sidecar, so one artifact self-describes.
    """
    target = Path(path)
    if target.parent and not target.parent.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
    frame = to_frame(dataset)
    table = pa.Table.from_pandas(frame, preserve_index=False)
    metadata = dict(table.schema.metadata or {})
    metadata[MANIFEST_METADATA_KEY] = manifest_to_json(dataset.manifest).encode("utf-8")
    table = table.replace_schema_metadata(metadata)
    pq.write_table(table, target, compression="snappy")
    sidecar = Path(str(target) + ".manifest.json")
    sidecar.write_text(manifest_to_json(dataset.manifest), encoding="utf-8")
    return _sha256_file(target)


def _manifest_for_read(path: Path, metadata: Any) -> DatasetManifest:
    """Embedded manifest first, then the sidecar written next to the parquet."""
    raw = (metadata or {}).get(MANIFEST_METADATA_KEY.encode("utf-8"))
    if raw is not None:
        return manifest_from_json(raw.decode("utf-8"))
    sidecar = Path(str(path) + ".manifest.json")
    if sidecar.exists():
        return manifest_from_json(sidecar.read_text(encoding="utf-8"))
    raise SchemaError(
        f"parquet {str(path)!r} carries no dataset manifest metadata and no sidecar "
        f"{str(sidecar)!r}: write it with write_parquet()"
    )


def _repair_frame_from_arrow(table: Any, frame: pd.DataFrame) -> pd.DataFrame:
    """Restore nullable Int64 / string / datetime dtypes from the Arrow schema.

    This is a decoding repair, never a cast: an integer column is only restored
    when its Arrow type is integral, so a stored float column still reaches
    from_frame and raises SchemaError.
    """
    for column in COLUMN_ORDER:
        if column not in frame.columns:
            raise SchemaError(f"parquet is missing canonical column {column!r}")
        field = table.schema.field(column)
        expected = COLUMN_DTYPES[column]
        actual = str(frame[column].dtype)
        if expected == "string" and actual not in {"string", "str"}:
            if pa.types.is_string(field.type) or pa.types.is_large_string(field.type):
                frame[column] = frame[column].astype("string")
        elif expected == "Int64" and actual != "Int64":
            if pa.types.is_integer(field.type):
                frame[column] = frame[column].astype("Int64")
        elif expected == "datetime64[ns]" and actual != expected:
            if pa.types.is_timestamp(field.type) and field.type.tz is None:
                frame[column] = pd.to_datetime(frame[column]).astype("datetime64[ns]")
    return frame[list(COLUMN_ORDER)]


def read_parquet(path: str | Path) -> AnalyticalDataset:
    """Read a parquet dataset written by write_parquet (or with the same schema)."""
    target = Path(path)
    table = pq.read_table(target)
    manifest = _manifest_for_read(target, table.schema.metadata)
    try:
        frame = table.to_pandas()
    except Exception:  # pragma: no cover - defensive: pandas metadata is optional
        frame = pd.DataFrame(
            {name: table.column(name).to_pandas() for name in table.schema.names}
        )
    frame = _repair_frame_from_arrow(table, frame)
    return from_frame(frame, manifest)


__all__ = [
    "ADJUSTMENT_FACTOR_DEN_COLUMN",
    "ADJUSTMENT_FACTOR_NUM_COLUMN",
    "COLUMN_DTYPES",
    "COLUMN_KINDS",
    "COLUMN_ORDER",
    "COLUMN_SPEC",
    "DATETIME_COLUMNS",
    "FLAGS_COLUMN",
    "INT_COLUMNS",
    "KOBO_COLUMNS",
    "MANIFEST_METADATA_KEY",
    "RATIO_COLUMNS",
    "SCHEMA_VERSION",
    "SHARES_COLUMNS",
    "TEXT_COLUMNS",
    "ColumnSpec",
    "SchemaError",
    "fraction_from_columns",
    "from_frame",
    "int_columns_to_rational",
    "manifest_from_json",
    "manifest_to_json",
    "quality_flags_from_json",
    "quality_flags_to_json",
    "rational_to_int_columns",
    "read_parquet",
    "to_frame",
    "write_parquet",
]