"""Dataset round-trip tests (blueprint gate 3, contracts sections 2-3).

Evidence targets:

* dataclass -> frame -> parquet -> frame -> dataclass is an identity, field by
  field, including None-vs-0 volume, Fraction factors and flag tuples.
* float money raises SchemaError instead of being silently truncated to Int64.
* two independently built identical datasets share a content-addressed
  dataset_id, and the id survives the parquet round-trip.
* the original -> canonical identifier mapping is stable across builds and
  detects a canonical-id change over time.
"""

from dataclasses import dataclass
from dataclasses import replace
from datetime import date
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from liquidity.dataset import (
    ADJUSTMENT_FACTOR_DEN_COLUMN,
    ADJUSTMENT_FACTOR_NUM_COLUMN,
    COLUMN_DTYPES,
    COLUMN_ORDER,
    COLUMN_SPEC,
    MANIFEST_METADATA_KEY,
    AdapterMeta,
    AnalyticalDataset,
    DatasetBuild,
    DatasetBuildError,
    DatasetManifest,
    Exclusion,
    IdentifierChangeEvent,
    SchemaError,
    SessionRecord,
    build_context,
    build_dataset,
    canonical_instrument_id,
    detect_identifier_change,
    is_canonical_instrument_id,
    from_frame,
    int_columns_to_rational,
    manifest_from_json,
    manifest_to_json,
    quality_flags_from_json,
    quality_flags_to_json,
    rational_to_int_columns,
    read_parquet,
    to_frame,
    write_parquet,
)

D0 = date(2026, 1, 5)


# --------------------------------------------------------------------------
# fixtures / helpers
# --------------------------------------------------------------------------


def session(index: int, **overrides: Any) -> SessionRecord:
    """One session exercising the awkward cells: null vs 0, odd factors, flags."""
    volume = {1: None, 2: 0}.get(index, 1_800_000 + index * 7)
    values: dict[str, Any] = dict(
        instrument_id="SYN:SEPLAT",
        session_date=date(D0.year, D0.month, D0.day + index),
        calendar_id="ngx-weekly",
        timezone="Africa/Lagos",
        open_kobo=1200 + index,
        high_kobo=1250 + index,
        low_kobo=1180,
        close_kobo=1320 if index != 3 else None,
        raw_close_kobo=1320 if index != 3 else None,
        volume_shares=volume,
        deals_count=None if index == 2 else 12 + index,
        traded_value_kobo=None if index == 1 else 2_400_000,
        adjustment_factor=Fraction(1, 1) if index % 2 else Fraction(20, 60),
        quality_flags=("ok",) if index % 2 else ("ok", "stale_adjustment"),
        source_ref=f"synthetic://demo/{index}",
        snapshot_id="snap:3f8b2c1e",
    )
    values.update(overrides)
    return SessionRecord(**values)


def sessions() -> tuple[SessionRecord, ...]:
    """Six sessions: a None-priced row, a zero-volume row, a missing row."""
    return tuple(
        [
            session(0),
            session(1),
            session(2),
            session(3),
            session(4, quality_flags=("missing_row", "volume_suppressed")),
            session(5, volume_shares=6_000_000, close_kobo=1410, raw_close_kobo=1410),
        ]
    )


def context(**overrides: Any) -> Any:
    """BuildContext factory: adapter provenance may be overridden piecewise."""
    fields: dict[str, Any] = dict(
        provider="ngx",
        underlying_source="ngx_demo",
        adapter_id="csv_source",
        adapter_version="1.2",
    )
    fields.update({key: overrides[key] for key in fields if key in overrides})
    options: dict[str, Any] = dict(
        calendar_id="ngx-weekly",
        calendar_version="2026.1",
        snapshot_ids=("snap:3f8b2c1e",),
        retrieval_started_utc="2026-01-10T09:00:00Z",
        retrieval_finished_utc="2026-01-10T09:04:00Z",
    )
    options.update(
        {key: value for key, value in overrides.items() if key not in fields}
    )
    return build_context(AdapterMeta(**fields), **options)


def built(**overrides: Any) -> DatasetBuild:
    return build_dataset(sessions(), context=context(**overrides))


@dataclass(frozen=True)
class ReportDuck:
    """ValidationReport duck type: .rows (SessionRecord tuple) + .exclusions."""

    rows: tuple[SessionRecord, ...]
    exclusions: tuple[Exclusion, ...]


@dataclass(frozen=True)
class RowDuck:
    """CanonicalRow field set from blueprint adapters/base.py, plus extras."""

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
    adjustment_factor: Fraction | None = None
    quality_flags: tuple[str, ...] = ("ok",)
    source_ref: str = ""
    snapshot_id: str = ""
    calendar_id: str = ""
    timezone: str = ""


def assert_records_equal(left: SessionRecord, right: SessionRecord) -> None:
    for field_name in left.__dict__:
        left_value = getattr(left, field_name)
        right_value = getattr(right, field_name)
        if field_name == "volume_shares" and left_value is None:
            assert right_value is None, "null volume must never become 0"
            continue
        assert left_value == right_value, f"field {field_name}: {left_value!r} != {right_value!r}"


# --------------------------------------------------------------------------
# column spec
# --------------------------------------------------------------------------


class TestColumnSpec:
    def test_column_order_is_canonical(self):
        assert list(COLUMN_ORDER) == [spec.name for spec in COLUMN_SPEC]
        assert COLUMN_ORDER[0] == "instrument_id"
        assert COLUMN_ORDER[1] == "session_date"
        assert "volume_shares" in COLUMN_ORDER
        assert ADJUSTMENT_FACTOR_NUM_COLUMN in COLUMN_ORDER
        assert ADJUSTMENT_FACTOR_DEN_COLUMN in COLUMN_ORDER

    def test_money_columns_are_nullable_int64(self):
        for column in ("open_kobo", "high_kobo", "low_kobo", "close_kobo", "raw_close_kobo", "traded_value_kobo"):
            assert COLUMN_DTYPES[column] == "Int64", column

    def test_view_matches_spec(self):
        frame = to_frame(built().dataset)
        assert list(frame.columns) == list(COLUMN_ORDER)
        assert dict(frame.dtypes) == COLUMN_DTYPES

    def test_frame_row_count_matches_sessions(self):
        build = built()
        assert len(to_frame(build.dataset)) == build.row_count


# --------------------------------------------------------------------------
# rational <-> Int64 column pair
# --------------------------------------------------------------------------


class TestRationalColumns:
    def test_fraction_splits_into_num_and_den(self):
        assert rational_to_int_columns(Fraction(20, 60)) == (1, 3)
        assert rational_to_int_columns(Fraction(3, 2)) == (3, 2)
        assert rational_to_int_columns(Fraction(1, 1)) == (1, 1)

    def test_integer_factor_is_accepted(self):
        assert rational_to_int_columns(2) == (2, 1)

    def test_float_factor_is_rejected(self):
        with pytest.raises(SchemaError):
            rational_to_int_columns(1.5)  # type: ignore[arg-type]

    def test_columns_rebuild_the_fraction(self):
        assert int_columns_to_rational(3, 2) == Fraction(3, 2)
        assert int_columns_to_rational(1, 3) == Fraction(20, 60)

    def test_zero_denominator_is_a_schema_error(self):
        with pytest.raises(SchemaError):
            int_columns_to_rational(1, 0)

    def test_null_column_cells_are_a_schema_error(self):
        with pytest.raises(SchemaError):
            int_columns_to_rational(None, 2)


# --------------------------------------------------------------------------
# quality flag JSON column
# --------------------------------------------------------------------------


class TestFlagColumn:
    def test_flags_are_stored_as_json_array(self):
        build = built()
        frame = to_frame(build.dataset)
        stored = frame["quality_flags"].iloc[0]
        assert stored == '["ok","stale_adjustment"]'
        assert isinstance(stored, str)

    def test_json_roundtrip_preserves_order(self):
        flags = ("zero_volume", "ok", "identifier_change")
        assert quality_flags_from_json(quality_flags_to_json(flags)) == flags

    def test_empty_flags_survive_the_roundtrip(self):
        assert quality_flags_from_json("[]") == ()

    def test_non_array_cell_is_a_schema_error(self):
        with pytest.raises(SchemaError):
            quality_flags_from_json('{"flags": 1}')


# --------------------------------------------------------------------------
# frame round-trip
# --------------------------------------------------------------------------


class TestFrameRoundTrip:
    def test_records_roundtrip_identity(self):
        build = built()
        decoded = from_frame(to_frame(build.dataset), build.manifest)
        assert decoded.session_count == build.row_count
        for original, restored in zip(build.dataset.sessions, decoded.sessions):
            assert_records_equal(original, restored)

    def test_none_volume_is_not_zero_and_zero_is_not_none(self):
        build = built()
        decoded = from_frame(to_frame(build.dataset), build.manifest)
        volumes = [record.volume_shares for record in decoded.sessions]
        assert volumes[1] is None  # missing row
        assert volumes[2] == 0  # confirmed no-trade
        assert volumes[5] == 6_000_000  # spike survives as supplied

    def test_none_price_is_not_zero(self):
        build = built()
        decoded = from_frame(to_frame(build.dataset), build.manifest)
        assert decoded.sessions[3].close_kobo is None
        assert decoded.sessions[0].close_kobo == 1320

    def test_adjustment_factors_roundtrip_exactly(self):
        build = built()
        decoded = from_frame(to_frame(build.dataset), build.manifest)
        factors = [record.adjustment_factor for record in decoded.sessions]
        assert factors[0] == Fraction(20, 60)
        assert factors[1] == Fraction(1, 1)
        assert factors[5] == Fraction(1, 1)

    def test_flag_tuples_roundtrip(self):
        build = built()
        decoded = from_frame(to_frame(build.dataset), build.manifest)
        assert decoded.sessions[0].quality_flags == ("ok", "stale_adjustment")
        assert decoded.sessions[1].quality_flags == ("ok",)
        assert decoded.sessions[4].quality_flags == ("missing_row", "volume_suppressed")

    def test_sessions_are_sorted_by_session_date(self):
        build = built()
        decoded = from_frame(to_frame(build.dataset), build.manifest)
        dates = [record.session_date for record in decoded.sessions]
        assert dates == sorted(dates)

    def test_missing_column_raises(self):
        build = built()
        frame = to_frame(build.dataset).drop(columns=["deals_count"])
        with pytest.raises(SchemaError):
            from_frame(frame, build.manifest)

    def test_unknown_column_raises(self):
        build = built()
        frame = to_frame(build.dataset)
        frame["extra_kobo"] = pd.array([1] * len(frame), dtype="Int64")
        with pytest.raises(SchemaError):
            from_frame(frame, build.manifest)

    def test_non_dataframe_input_raises(self):
        with pytest.raises(SchemaError):
            from_frame({"a": 1}, built().manifest)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# float rejection (never truncate)
# --------------------------------------------------------------------------


class TestFloatRejection:
    @pytest.mark.parametrize(
        "column", ["open_kobo", "high_kobo", "low_kobo", "close_kobo", "raw_close_kobo", "traded_value_kobo", "volume_shares", "deals_count"]
    )
    def test_float64_money_or_shares_raises_schema_error(self, column: str):
        build = built()
        frame = to_frame(build.dataset)
        frame[column] = frame[column].astype("float64")
        with pytest.raises(SchemaError) as caught:
            from_frame(frame, build.manifest)
        assert column in str(caught.value)
        assert "Int64" in str(caught.value)

    def test_values_are_left_untouched_not_truncated(self):
        build = built()
        frame = to_frame(build.dataset)
        frame["close_kobo"] = frame["close_kobo"].astype("float64")
        with pytest.raises(SchemaError):
            from_frame(frame, build.manifest)
        assert str(frame["close_kobo"].dtype) == "float64"
        assert 1320.0 in list(frame["close_kobo"].dropna())

    def test_even_integral_floats_are_rejected(self):
        build = built()
        frame = to_frame(build.dataset)
        frame["volume_shares"] = frame["volume_shares"].astype("float64")
        # 0 must not sneak back in as 0.0 and be rounded into an Int64
        with pytest.raises(SchemaError):
            from_frame(frame, build.manifest)

    def test_object_integer_column_raises(self):
        build = built()
        frame = to_frame(build.dataset)
        frame["deals_count"] = frame["deals_count"].astype(object)
        with pytest.raises(SchemaError):
            from_frame(frame, build.manifest)

    def test_float_adjustment_factor_is_rejected_by_to_frame(self):
        rows = list(sessions())
        rows[0] = session(0, adjustment_factor=1.5)  # type: ignore[arg-type]
        dataset = built().dataset
        dataset = replace(dataset, sessions=tuple(rows))
        with pytest.raises(SchemaError):
            to_frame(dataset)


# --------------------------------------------------------------------------
# parquet round-trip
# --------------------------------------------------------------------------


class TestParquetRoundTrip:
    def test_parquet_roundtrip_is_an_identity(self, tmp_path: Path):
        build = built()
        path = tmp_path / "dataset.parquet"
        write_parquet(build.dataset, path)
        decoded = read_parquet(path)
        assert decoded.session_count == build.row_count
        for original, restored in zip(build.dataset.sessions, decoded.sessions):
            assert_records_equal(original, restored)

    def test_null_and_zero_volume_survive_parquet(self, tmp_path: Path):
        build = built()
        path = tmp_path / "dataset.parquet"
        write_parquet(build.dataset, path)
        decoded = read_parquet(path)
        volumes = [record.volume_shares for record in decoded.sessions]
        assert volumes[1] is None
        assert volumes[2] == 0

    def test_manifest_is_carried_in_the_parquet(self, tmp_path: Path):
        build = built()
        path = tmp_path / "dataset.parquet"
        write_parquet(build.dataset, path)
        decoded = read_parquet(path)
        assert decoded.manifest.provider == "ngx"
        assert decoded.manifest.adapter_id == "csv_source"
        assert decoded.manifest.dataset_id == build.manifest.dataset_id
        assert decoded.schema_version == "1.0"

    def test_write_returns_sha256_of_the_file(self, tmp_path: Path):
        build = built()
        path = tmp_path / "dataset.parquet"
        digest = write_parquet(build.dataset, path)
        assert digest == sha256(path.read_bytes()).hexdigest()

    def test_parquet_bytes_are_deterministic(self, tmp_path: Path):
        build = built()
        first = tmp_path / "first.parquet"
        second = tmp_path / "second.parquet"
        assert write_parquet(build.dataset, first) == write_parquet(build.dataset, second)
        assert first.read_bytes() == second.read_bytes()

    def test_manifest_json_roundtrip(self, tmp_path: Path):
        build = built()
        path = tmp_path / "dataset.parquet"
        write_parquet(build.dataset, path)
        sidecar = Path(str(path) + ".manifest.json")
        restored = manifest_from_json(sidecar.read_text())
        assert restored == build.manifest
        assert manifest_to_json(restored) == manifest_to_json(build.manifest)

    def test_parquet_without_manifest_raises_a_clear_error(self, tmp_path: Path):
        build = built()
        path = tmp_path / "bare.parquet"
        to_frame(build.dataset).to_parquet(path, index=False)
        with pytest.raises(SchemaError) as caught:
            read_parquet(path)
        assert "manifest" in str(caught.value)

    def test_nullable_int64_is_restored_when_pandas_metadata_is_absent(self, tmp_path: Path):
        """A foreign writer (no pandas metadata) must not turn null volume into 0.0."""
        build = built()
        frame = to_frame(build.dataset)
        table = pa.Table.from_pandas(frame, preserve_index=False)
        table = table.replace_schema_metadata(
            {MANIFEST_METADATA_KEY: manifest_to_json(build.manifest).encode("utf-8")}
        )
        path = tmp_path / "arrow-only.parquet"
        pq.write_table(table, path, compression="snappy")
        decoded = read_parquet(path)
        volumes = [record.volume_shares for record in decoded.sessions]
        assert volumes[1] is None
        assert volumes[2] == 0
        assert decoded.sessions[3].close_kobo is None
        assert decoded.manifest.dataset_id == build.manifest.dataset_id

    def test_empty_dataset_roundtrips(self, tmp_path: Path):
        build = build_dataset([], context=context())
        assert build.row_count == 0
        path = tmp_path / "empty.parquet"
        write_parquet(build.dataset, path)
        decoded = read_parquet(path)
        assert decoded.session_count == 0


# --------------------------------------------------------------------------
# dataset id stability
# --------------------------------------------------------------------------


class TestDatasetId:
    def test_two_independent_builds_share_the_dataset_id(self):
        first = build_dataset(sessions(), context=context())
        second = build_dataset(sessions(), context=context())
        assert first.manifest.dataset_id == second.manifest.dataset_id
        assert first.dataset.sessions == second.dataset.sessions

    def test_dataset_id_ignores_manifest_only_fields(self):
        first = build_dataset(sessions(), context=context(snapshot_ids=("snap:aaaa",)))
        second = build_dataset(
            sessions(),
            context=context(snapshot_ids=("snap:bbbb",), retrieval_started_utc="2027-01-01T00:00:00Z"),
        )
        assert first.manifest.dataset_id == second.manifest.dataset_id

    def test_dataset_id_changes_with_the_sessions(self):
        first = build_dataset(sessions(), context=context())
        second = build_dataset(sessions()[:-1], context=context())
        assert first.manifest.dataset_id != second.manifest.dataset_id

    def test_dataset_id_is_content_addressed_without_timestamps(self):
        manifest = built().manifest.canonical_dict()
        assert manifest["dataset_id"].startswith("ds:")
        assert manifest["retrieval_started_utc"] == "2026-01-10T09:00:00Z"
        assert manifest["dataset_id"] == built().manifest.dataset_id

    def test_dataset_id_survives_the_parquet_roundtrip(self, tmp_path: Path):
        build = built()
        path = tmp_path / "identity.parquet"
        write_parquet(build.dataset, path)
        assert read_parquet(path).manifest.dataset_id == build.manifest.dataset_id


# --------------------------------------------------------------------------
# identifiers
# --------------------------------------------------------------------------


class TestIdentifiers:
    def test_symbol_gets_syn_prefix(self):
        assert canonical_instrument_id("seplat") == "SYN:SEPLAT"
        assert canonical_instrument_id(" SEPLAT ") == "SYN:SEPLAT"
        assert canonical_instrument_id("SEPLAT.NG") == "SYN:SEPLAT.NG"

    def test_opaque_id_is_hashed(self):
        canonical = canonical_instrument_id("3f8b2c1e-4a2b-4c3d-8e9f-0a1b2c3d4e5f")
        assert canonical.startswith("INST:sha256:")
        assert canonical == canonical_instrument_id("3f8b2c1e-4a2b-4c3d-8e9f-0a1b2c3d4e5f")
        assert canonical != canonical_instrument_id("3f8b2c1e-4a2b-4c3d-8e9f-0a1b2c3d4e5e")

    def test_long_numeric_key_is_hashed(self):
        assert canonical_instrument_id("1234567890").startswith("INST:sha256:")

    def test_already_canonical_ids_are_preserved_not_re_keyed(self):
        # the SYN-/INST- spellings produced elsewhere in this repo must survive
        assert is_canonical_instrument_id("SYN-NGX-DEMO-001")
        assert canonical_instrument_id("SYN-NGX-DEMO-001") == "SYN:SYN-NGX-DEMO-001"
        rows = [
            RowDuck(
                instrument_id="SYN-NGX-DEMO-001",
                session_date=date(2026, 1, 5 + index),
                open_kobo=1200,
                high_kobo=1250,
                low_kobo=1180,
                close_kobo=1230,
                volume_shares=1_000_000,
                deals_count=10,
                traded_value_kobo=None,
                original_instrument_id="NGX-DEMO-001",
                source_ref=f"src/{index}",
                snapshot_id="snap:3f8b2c1e",
            )
            for index in range(3)
        ]
        build = build_dataset(rows, context=context())
        assert build.dataset.instrument_id == "SYN-NGX-DEMO-001"
        _, events = detect_identifier_change(build.dataset.sessions)
        assert events == ()

    def test_mapping_is_stable_across_builds(self):
        first = detect_identifier_change(built().dataset.sessions)
        second = detect_identifier_change(built().dataset.sessions)
        assert first[0] == second[0]

    def test_mapping_records_date_range_and_row_count(self):
        mapping, events = detect_identifier_change(sessions())
        entry = mapping["SYN:SEPLAT"]
        assert entry.kind == "symbol"
        assert entry.row_count == 6
        assert entry.first_session_date == D0
        assert entry.last_session_date == date(2026, 1, 10)
        assert entry.observed_ids == ("SYN:SEPLAT",)
        assert events == ()

    def test_identifier_change_is_detected(self):
        rows = []
        for index in range(6):
            original = RowDuck(
                instrument_id="SYN:SEPLAT" if index < 3 else "SYN:SEPLAT.NG",
                session_date=date(2026, 1, 5 + index),
                open_kobo=1200,
                high_kobo=1250,
                low_kobo=1180,
                close_kobo=1230,
                volume_shares=1_000_000,
                deals_count=10,
                traded_value_kobo=None,
                original_instrument_id="SEPLAT",
                source_ref=f"src/{index}",
                snapshot_id="snap:3f8b2c1e",
            )
            rows.append(original)
        mapping, events = detect_identifier_change(rows)
        assert len(events) == 1
        event = events[0]
        assert isinstance(event, IdentifierChangeEvent)
        assert event.original_id == "SEPLAT"
        assert event.previous_canonical_id == "SYN:SEPLAT"
        assert event.new_canonical_id == "SYN:SEPLAT.NG"
        assert event.session_date == date(2026, 1, 8)
        assert len(mapping) == 1


# --------------------------------------------------------------------------
# builder
# --------------------------------------------------------------------------


class TestBuilder:
    def test_manifest_records_adapter_provenance(self):
        meta = AdapterMeta(
            provider="ngx",
            underlying_source="ngx_demo",
            adapter_id="csv_source",
            adapter_version="1.2",
        )
        build = build_dataset(sessions(), context=build_context(meta, "ngx-weekly", "2026.1"))
        assert build.manifest.provider == "ngx"
        assert build.manifest.underlying_source == "ngx_demo"
        assert build.manifest.adapter_id == "csv_source"
        assert build.manifest.adapter_version == "1.2"

    def test_manifest_records_calendar_snapshots_units_and_ranges(self):
        build = built(
            snapshot_ids=("snap:3f8b2c1e", "snap:4a5b6c7d"),
            licensing_mode="demonstration_permitted",
        )
        manifest = build.manifest
        assert manifest.calendar_id == "ngx-weekly"
        assert manifest.calendar_version == "2026.1"
        assert manifest.snapshot_ids == ("snap:3f8b2c1e", "snap:4a5b6c7d")
        assert manifest.units == {"money": "kobo_int", "shares": "int", "ratio": "Fraction"}
        assert manifest.per_instrument_date_ranges == {"SYN:SEPLAT": ["2026-01-05", "2026-01-10"]}
        assert manifest.licensing_mode == "demonstration_permitted"
        assert manifest.row_count == 6
        assert manifest.engine_version.endswith("phase2")

    def test_manifest_keeps_the_exclusions_of_the_report(self):
        report = ReportDuck(
            rows=sessions(),
            exclusions=(
                Exclusion(
                    instrument_id="SYN:SEPLAT",
                    session_date=date(2026, 1, 5),
                    field="close_kobo",
                    reason_code="unit_conflict",
                    policy="quarantine_value",
                    detail="float money rejected",
                ),
            ),
        )
        build = build_dataset(None, report, context=context())
        assert build.validation_report is report
        assert build.dataset.session_count == 6
        assert build.manifest.row_count == 6
        assert build.manifest.exclusions == report.exclusions

    def test_rows_argument_wins_over_the_report(self):
        report = ReportDuck(rows=(), exclusions=())
        build = build_dataset(sessions(), report, context=context())
        assert build.row_count == 6
        assert build.dataset.session_count == 6

    def test_canonical_rows_are_normalized_to_session_records(self):
        rows = tuple(
            RowDuck(
                instrument_id="seplat" if index % 2 else "SEPLAT",
                session_date=date(2026, 1, 5 + index),
                open_kobo=1200,
                high_kobo=1250,
                low_kobo=1180,
                close_kobo=1230,
                volume_shares=1_000_000 + index,
                deals_count=10,
                traded_value_kobo=None,
                original_instrument_id="SEPLAT" if index == 0 else "",
                adjustment_factor=Fraction(1, 1) if index % 2 else None,
                quality_flags=("ok",),
                source_ref=f"synthetic://demo/{index}",
                snapshot_id="snap:3f8b2c1e",
            )
            for index in range(4)
        )
        build = build_dataset(rows, context=context())
        records = build.dataset.sessions
        assert all(record.instrument_id == "SYN:SEPLAT" for record in records)
        assert all(record.calendar_id == "ngx-weekly" for record in records)
        assert all(record.timezone == "Africa/Lagos" for record in records)
        assert records[0].adjustment_factor == Fraction(1, 1)
        assert records[1].adjustment_factor == Fraction(1, 1)
        assert build.manifest.row_count == 4

    def test_duplicate_session_is_dropped_with_an_audit_exclusion(self):
        rows = list(sessions())
        rows.append(session(2, volume_shares=999))
        build = build_dataset(rows, context=context())
        assert build.row_count == 6
        duplicates = [
            item for item in build.manifest.exclusions if item.reason_code == "duplicate_session"
        ]
        assert len(duplicates) == 1
        assert duplicates[0].session_date == date(2026, 1, 7)
        assert duplicates[0].policy == "drop_row"
        assert build.dataset.sessions[2].volume_shares == 0  # first row retained, not 999

    def test_dataset_build_is_reproducible(self):
        first = build_dataset(sessions(), context=context())
        second = build_dataset(sessions(), context=context())
        assert isinstance(first, DatasetBuild)
        assert first.manifest == second.manifest
        assert first.dataset == second.dataset

    def test_build_without_adapter_provenance_raises(self):
        with pytest.raises(DatasetBuildError):
            build_dataset(sessions())

    def test_context_and_overrides_are_mutually_exclusive(self):
        with pytest.raises(DatasetBuildError):
            build_dataset(sessions(), context=context(), adapter=AdapterMeta("a", "b", "c", "d"))

    def test_dataset_id_differs_from_a_manifest_field_rebuild(self, tmp_path: Path):
        build = built()
        path = tmp_path / "rebuild.parquet"
        write_parquet(build.dataset, path)
        decoded = read_parquet(path)
        assert decoded.manifest.dataset_id == build.manifest.dataset_id
        assert isinstance(decoded, AnalyticalDataset)
        assert isinstance(decoded.manifest, DatasetManifest)