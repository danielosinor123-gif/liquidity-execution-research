"""Write-once snapshot store (docs/blueprint-phase2.md, section "snapshots/").

Layout (root defaults to ``data/snapshots``; the local directory is git-ignored
because snapshots are content-addressed, not source-controlled):

    <root>/<sha256[:2]>/<sha256>.payload        the exact bytes retrieved
    <root>/<sha256[:2]>/<sha256>.manifest.json  canonical JSON manifest

Write-once is enforced by content, not by convention: the path is derived from
the sha256 of the bytes, so re-storing identical bytes is idempotent, while any
attempt to store *different* bytes under a digest that already exists raises
:class:`SnapshotWriteOnceError`. A corrupted snapshot is therefore a detectable
event, never a silent overwrite — corrections are new snapshots.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .hashing import sha256_bytes
from .models import Snapshot, canonical_json

DEFAULT_SNAPSHOT_ROOT = "data/snapshots"


class SnapshotError(Exception):
    """Base class for snapshot store failures."""


class SnapshotNotFoundError(SnapshotError):
    """The requested snapshot is absent from the store."""


class SnapshotWriteOnceError(SnapshotError):
    """A write would change bytes that are already stored under this digest."""


class SnapshotIntegrityError(SnapshotError):
    """Stored bytes do not re-hash to the digest that addresses them."""


class SnapshotStore:
    """Content-addressed, write-once store of raw payloads + manifests."""

    def __init__(self, root: str | Path = DEFAULT_SNAPSHOT_ROOT) -> None:
        self.root = Path(root)

    # ------------------------------------------------------------------ paths
    def bucket_dir(self, sha256: str) -> Path:
        return self.root / sha256[:2]

    def payload_path(self, sha256: str) -> Path:
        return self.bucket_dir(sha256) / f"{sha256}.payload"

    def manifest_path(self, sha256: str) -> Path:
        return self.bucket_dir(sha256) / f"{sha256}.manifest.json"

    # ------------------------------------------------------------------ write
    def write(self, snapshot: Snapshot, payload: bytes) -> Snapshot:
        """Store ``payload`` under its own sha256. Write-once.

        Identical bytes -> idempotent (the existing snapshot is returned).
        Different bytes for an existing digest -> SnapshotWriteOnceError.
        """
        digest = sha256_bytes(payload)
        if digest != snapshot.sha256:
            raise SnapshotWriteOnceError(
                "refusing to store bytes whose sha256 does not match the manifest: "
                f"manifest={snapshot.sha256} bytes={digest}"
            )
        payload_file = self.payload_path(digest)
        if payload_file.exists():
            stored = payload_file.read_bytes()
            if stored != payload:
                raise SnapshotWriteOnceError(
                    "write-once violation: different bytes already stored under "
                    f"sha256 {digest} at {payload_file}"
                )
            # Identical bytes are idempotent. A re-fetch of the same content must never
            # clash with the stored manifest, so only the retrieval timestamp is
            # allowed to differ: then the FIRST capture's manifest wins (its
            # timestamp is the provenance of that capture), otherwise the stored
            # manifest is byte-for-byte the one being written.
            existing = self._snapshot_from_manifest(digest)
            existing_dict = existing.canonical_dict()
            desired_dict = snapshot.canonical_dict()
            differing = {
                key
                for key in existing_dict.keys() | desired_dict.keys()
                if existing_dict.get(key) != desired_dict.get(key)
            }
            if differing - {"retrieved_at_utc"}:
                raise SnapshotWriteOnceError(
                    "write-once violation: a different manifest already exists for "
                    f"sha256 {digest} at {self.manifest_path(digest)}"
                )
            if differing:
                return existing
            self._write_manifest_once(snapshot)
            return snapshot

        self.bucket_dir(digest).mkdir(parents=True, exist_ok=True)
        tmp = self.bucket_dir(digest) / f"{digest}.payload.tmp"
        tmp.write_bytes(payload)
        os.replace(tmp, payload_file)  # atomic: never a half-written snapshot
        self._write_manifest_once(snapshot)
        return snapshot

    def _snapshot_from_manifest(self, digest: str) -> Snapshot:
        """Rebuild the stored snapshot from its canonical manifest (first capture)."""
        data = self.manifest(f"snap:{digest}")
        fields = {
            "snapshot_id": data["snapshot_id"],
            "provider": data["provider"],
            "underlying_source": data["underlying_source"],
            "retrieved_at_utc": data["retrieved_at_utc"],
            "sha256": data["sha256"],
            "byte_length": data["byte_length"],
            "encoding": data["encoding"],
            "uri": data["uri"],
            "license_tier": data["license_tier"],
            "licensing_mode": data["licensing_mode"],
            "raw_media_type": data["raw_media_type"],
        }
        return Snapshot(**fields)

    def _write_manifest_once(self, snapshot: Snapshot) -> None:
        manifest_file = self.manifest_path(snapshot.sha256)
        desired = snapshot.canonical_bytes()
        if manifest_file.exists():
            existing = manifest_file.read_bytes()
            if existing != desired:
                raise SnapshotWriteOnceError(
                    "write-once violation: a different manifest already exists for "
                    f"sha256 {snapshot.sha256} at {manifest_file}"
                )
            return
        tmp = manifest_file.parent / f"{snapshot.sha256}.manifest.json.tmp"
        tmp.write_bytes(desired)
        os.replace(tmp, manifest_file)

    # ------------------------------------------------------------------- read
    def exists(self, snapshot_id: str) -> bool:
        sha256 = self._sha_of(snapshot_id)
        return self.payload_path(sha256).exists()

    def read(self, snapshot_id: str) -> bytes:
        """Return the stored bytes. Raises when the snapshot is absent."""
        sha256 = self._sha_of(snapshot_id)
        payload_file = self.payload_path(sha256)
        if not payload_file.exists():
            raise SnapshotNotFoundError(f"no snapshot bytes stored at {payload_file}")
        return payload_file.read_bytes()

    def manifest(self, snapshot_id: str) -> dict:
        """Return the stored manifest as parsed canonical JSON."""
        sha256 = self._sha_of(snapshot_id)
        manifest_file = self.manifest_path(sha256)
        if not manifest_file.exists():
            raise SnapshotNotFoundError(f"no snapshot manifest stored at {manifest_file}")
        return json.loads(manifest_file.read_bytes().decode("ascii"))

    def snapshot(self, snapshot_id: str) -> Snapshot:
        """Rebuild the Snapshot value object from its stored manifest."""
        data = self.manifest(snapshot_id)
        return Snapshot(
            snapshot_id=data["snapshot_id"],
            provider=data["provider"],
            underlying_source=data["underlying_source"],
            retrieved_at_utc=data["retrieved_at_utc"],
            sha256=data["sha256"],
            byte_length=data["byte_length"],
            encoding=data["encoding"],
            uri=data["uri"],
            license_tier=data["license_tier"],
            licensing_mode=data["licensing_mode"],
            raw_media_type=data["raw_media_type"],
        )

    # ----------------------------------------------------------------- verify
    def verify(self, snapshot_id: str) -> bool:
        """Re-hash the stored bytes and compare with the digest that names them.

        Tampering with a payload (or a digest/payload mismatch) is reported, not
        repaired: a correction is a new snapshot.
        """
        sha256 = self._sha_of(snapshot_id)
        if not self.payload_path(sha256).exists():
            raise SnapshotNotFoundError(f"no snapshot bytes stored at {self.payload_path(sha256)}")
        return sha256_bytes(self.payload_path(sha256).read_bytes()) == sha256

    def verify_or_raise(self, snapshot_id: str) -> None:
        if not self.verify(snapshot_id):
            raise SnapshotIntegrityError(
                f"stored bytes for {snapshot_id} do not re-hash to the addressing digest"
            )

    # ----------------------------------------------------------------- helpers
    @staticmethod
    def _sha_of(snapshot_id: str) -> str:
        if not snapshot_id.startswith("snap:"):
            raise ValueError(f"snapshot id must look like 'snap:<sha256hex>', got {snapshot_id!r}")
        return snapshot_id[len("snap:") :]

    def manifest_bytes(self, snapshot_id: str) -> bytes:
        """The stored manifest as canonical JSON bytes (sorted keys, no spaces)."""
        return canonical_json(self.manifest(snapshot_id))