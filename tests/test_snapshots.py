"""Tests for snapshots and adapters (docs/blueprint-phase2.md test gates 1-2).

Covered here:

* content addressing (``sha256_bytes`` / ``sha256_file``) and the derived
  ``snapshot_id``;
* write-once enforcement: identical bytes are idempotent, different bytes under
  an existing digest raise;
* tamper detection through ``verify()``;
* the canonical manifest layout ``<root>/<sha[:2]>/<sha>.manifest.json``;
* ``ingest`` end-to-end for both a synthetic and a market-agnostic CSV source.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from liquidity.adapters import SyntheticAdapter, SyntheticProfile, get_adapter
from liquidity.adapters.csv_source import CsvFileAdapter
from liquidity.adapters.base import FetchRequest
from liquidity.snapshots import (
    DEFAULT_SNAPSHOT_ROOT,
    Snapshot,
    SnapshotIntegrityError,
    SnapshotNotFoundError,
    SnapshotStore,
    SnapshotWriteOnceError,
    ingest,
    sha256_bytes,
    sha256_file,
    utc_now_iso,
)
from liquidity.snapshots.models import canonical_json

FIXED_RETRIEVED_AT = "2026-01-05T09:30:00.000Z"


@pytest.fixture
def store(tmp_path: Path) -> SnapshotStore:
    return SnapshotStore(tmp_path / "snapshots")


def full_request(adapter: SyntheticAdapter) -> FetchRequest:
    return adapter.default_request()


# --------------------------------------------------------------------- hashing
class TestHashing:
    def test_sha256_bytes_known_value(self):
        assert sha256_bytes(b"") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        assert sha256_bytes(b"abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"

    def test_sha256_bytes_rejects_text(self):
        with pytest.raises(TypeError):
            sha256_bytes("not bytes")  # type: ignore[arg-type]

    def test_sha256_file_matches_bytes(self, tmp_path: Path):
        payload = b"session_date,close_kobo\n2026-01-05,1200\n"
        path = tmp_path / "extract.csv"
        path.write_bytes(payload)
        assert sha256_file(path) == sha256_bytes(payload)

    def test_digest_changes_with_one_byte(self):
        assert sha256_bytes(b"a") != sha256_bytes(b"b")


# -------------------------------------------------------------------- snapshot
class TestSnapshot:
    def test_snapshot_id_is_derived_from_content(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        payload = adapter.fetch(full_request(adapter))
        snapshot = Snapshot.from_payload(
            payload, licensing_mode="demonstration_permitted", retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        assert snapshot.snapshot_id == f"snap:{sha256_bytes(payload.raw_bytes)}"
        assert snapshot.sha256 == sha256_bytes(payload.raw_bytes)
        assert snapshot.byte_length == len(payload.raw_bytes)
        assert snapshot.provider == "liquidity_research_synthetic"
        assert snapshot.raw_media_type == "text/csv"

    def test_manifest_records_every_required_field(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        snapshot, _ = ingest(
            adapter, full_request(adapter), store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        manifest = store.manifest(snapshot.snapshot_id)
        # docs/contracts.md section 3
        assert set(manifest) == {
            "provider",
            "underlying_source",
            "retrieved_at_utc",
            "sha256",
            "byte_length",
            "encoding",
            "uri",
            "license_tier",
            "licensing_mode",
            "raw_media_type",
            "snapshot_id",
        }
        assert manifest["retrieved_at_utc"] == FIXED_RETRIEVED_AT

    def test_licensing_mode_must_be_known(self):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        payload = adapter.fetch(full_request(adapter))
        with pytest.raises(ValueError):
            Snapshot.from_payload(payload, licensing_mode="do_whatever")

    def test_snapshot_id_must_match_content(self):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        payload = adapter.fetch(full_request(adapter))
        digest = sha256_bytes(payload.raw_bytes)
        with pytest.raises(ValueError):
            Snapshot(
                snapshot_id=f"snap:{'0' * 64}",
                provider="p",
                underlying_source="u",
                retrieved_at_utc=FIXED_RETRIEVED_AT,
                sha256=digest,  # id and digest disagree
                byte_length=len(payload.raw_bytes),
                encoding="utf-8",
                uri="x",
                license_tier="y",
                licensing_mode="demonstration_permitted",
                raw_media_type="text/csv",
            )


# ------------------------------------------------------------------------ store
class TestSnapshotStore:
    def test_layout_matches_spec(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        snapshot, _ = ingest(
            adapter, full_request(adapter), store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        digest = snapshot.sha256
        assert (store.root / digest[:2] / f"{digest}.manifest.json").exists()
        assert (store.root / digest[:2] / f"{digest}.payload").exists()

    def test_default_root_is_repo_data_snapshots(self):
        assert DEFAULT_SNAPSHOT_ROOT == "data/snapshots"
        assert SnapshotStore().root == Path("data/snapshots")

    def test_write_is_idempotent_for_identical_bytes(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        request = full_request(adapter)
        payload = adapter.fetch(request)
        snapshot = Snapshot.from_payload(
            payload, licensing_mode="demonstration_permitted", retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        assert store.write(snapshot, payload.raw_bytes) is snapshot
        assert store.write(snapshot, payload.raw_bytes) is snapshot  # no raise, no rewrite

    def test_write_once_rejects_different_bytes_under_same_digest(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        payload = adapter.fetch(full_request(adapter))
        snapshot = Snapshot.from_payload(
            payload, licensing_mode="demonstration_permitted", retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        store.write(snapshot, payload.raw_bytes)
        tampered = payload.raw_bytes.replace(b"SYN-NGX-DEMO-001", b"SYN-NGX-DEMO-002")
        with pytest.raises(SnapshotWriteOnceError):
            store.write(snapshot, tampered)

    def test_write_rejects_bytes_that_do_not_match_the_manifest(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        payload = adapter.fetch(full_request(adapter))
        snapshot = Snapshot.from_payload(
            payload, licensing_mode="demonstration_permitted", retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        with pytest.raises(SnapshotWriteOnceError):
            store.write(snapshot, b"different bytes entirely")

    def test_read_roundtrips_exact_bytes(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        payload = adapter.fetch(full_request(adapter))
        snapshot, _ = ingest(
            adapter, full_request(adapter), store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        assert store.read(snapshot.snapshot_id) == payload.raw_bytes

    def test_read_missing_snapshot_raises(self, store):
        with pytest.raises(SnapshotNotFoundError):
            store.read(f"snap:{'0' * 64}")

    def test_verify_passes_for_intact_snapshot(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        snapshot, _ = ingest(
            adapter, full_request(adapter), store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        assert store.verify(snapshot.snapshot_id) is True
        store.verify_or_raise(snapshot.snapshot_id)  # no raise

    def test_verify_detects_tampering(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        snapshot, _ = ingest(
            adapter, full_request(adapter), store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        payload_file = store.payload_path(snapshot.sha256)
        tampered = bytearray(payload_file.read_bytes())
        tampered[10] = (tampered[10] + 1) % 256
        payload_file.write_bytes(bytes(tampered))
        assert store.verify(snapshot.snapshot_id) is False
        with pytest.raises(SnapshotIntegrityError):
            store.verify_or_raise(snapshot.snapshot_id)

    def test_verify_missing_snapshot_raises(self, store):
        with pytest.raises(SnapshotNotFoundError):
            store.verify(f"snap:{'0' * 64}")

    def test_manifest_is_canonical_json(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        snapshot, _ = ingest(
            adapter, full_request(adapter), store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        raw = (store.root / snapshot.sha256[:2] / f"{snapshot.sha256}.manifest.json").read_bytes()
        assert raw == canonical_json(json.loads(raw.decode("ascii")))
        assert b", " not in raw and b": " not in raw  # no whitespace, sorted keys

    def test_snapshot_value_object_roundtrips_through_the_store(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        snapshot, _ = ingest(
            adapter, full_request(adapter), store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        assert store.snapshot(snapshot.snapshot_id) == snapshot

    def test_snapshot_id_must_be_prefixed(self, store):
        with pytest.raises(ValueError):
            store.exists("not-a-snapshot-id")


# ----------------------------------------------------------------------- ingest
class TestIngest:
    def test_returns_snapshot_and_rows(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        snapshot, rows = ingest(
            adapter, full_request(adapter), store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        assert len(rows) == 52  # 12 pre-start + 40 replay
        assert snapshot.byte_length == len(store.read(snapshot.snapshot_id))

    def test_rows_carry_the_snapshot_id_and_source_ref(self, store):
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        snapshot, rows = ingest(
            adapter, full_request(adapter), store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        first, last = rows[0], rows[-1]
        assert first.snapshot_id == snapshot.snapshot_id
        assert last.snapshot_id == snapshot.snapshot_id
        assert first.source_ref == f"synthetic://DEMO/{first.session_date.isoformat()}"

    def test_ingest_is_repeatable(self, store):
        """Determinism: the same adapter + request reuses the same snapshot."""
        adapter = SyntheticAdapter(SyntheticProfile.DEMO)
        request = full_request(adapter)
        first_snapshot, first_rows = ingest(adapter, request, store, retrieved_at_utc=FIXED_RETRIEVED_AT)
        second_snapshot, second_rows = ingest(
            adapter, request, store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        assert first_snapshot.snapshot_id == second_snapshot.snapshot_id
        assert first_rows == second_rows

    def test_different_profiles_are_different_snapshots(self, store):
        demo = SyntheticAdapter(SyntheticProfile.DEMO)
        split = SyntheticAdapter(SyntheticProfile.SPLIT_ADJUSTED)
        demo_snapshot, demo_rows = ingest(
            demo, full_request(demo), store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        split_snapshot, split_rows = ingest(
            split, full_request(split), store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        assert demo_snapshot.snapshot_id != split_snapshot.snapshot_id
        assert demo_rows[0].adjustment_factor == 1
        assert split_rows[-1].adjustment_factor == 1 / 2

    def test_registry_serves_the_same_adapters(self, store):
        adapter = get_adapter("synthetic:demo")
        snapshot, rows = ingest(
            adapter, full_request(adapter), store, retrieved_at_utc=FIXED_RETRIEVED_AT
        )
        assert len(rows) == 52
        assert snapshot.licensing_mode == "demonstration_permitted"

    def test_csv_source_ingests_market_agnostic_rows(self, store, tmp_path: Path):
        csv_path = tmp_path / "extract.csv"
        csv_path.write_text(
            "instrument_id,session_date,close_kobo,volume_shares,deals_count,traded_value_kobo\n"
            "XT-1,2026-01-05,1200,1000,5,1200000\n"
            "XT-1,2026-01-06,1210,,,\n"
            "XT-2,2026-01-05,900,500,3,450000\n",
            encoding="utf-8",
        )
        adapter = CsvFileAdapter(csv_path, provider="reference_csv", underlying_source="test-extract")
        request = FetchRequest(
            provider="reference_csv",
            instrument_ids=("XT-1",),
            start=date(2026, 1, 1),
            end=date(2026, 1, 31),
        )
        snapshot, rows = ingest(adapter, request, store, retrieved_at_utc=FIXED_RETRIEVED_AT)
        assert [r.session_date for r in rows] == [date(2026, 1, 5), date(2026, 1, 6)]
        assert rows[1].volume_shares is None  # empty is "not supplied", never zero
        assert rows[1].close_kobo == 1210
        assert rows[1].source_ref.startswith("csv://extract.csv#")
        assert snapshot.provider == "reference_csv"
        assert snapshot.licensing_mode == "internal_research_only"
        assert store.verify(snapshot.snapshot_id) is True