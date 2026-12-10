"""Immutable source snapshots: hash, store, verify, ingest.

Nothing downstream may mutate a snapshot; corrections are new snapshots, and
``verify()`` re-hashes stored bytes against the digest that names them.
"""

from __future__ import annotations

from .hashing import sha256_bytes, sha256_file
from .ingest import ingest
from .models import (
    LICENSING_MODES,
    Snapshot,
    canonical_json,
    utc_now_iso,
)
from .store import (
    DEFAULT_SNAPSHOT_ROOT,
    SnapshotError,
    SnapshotIntegrityError,
    SnapshotNotFoundError,
    SnapshotStore,
    SnapshotWriteOnceError,
)

__all__ = [
    "DEFAULT_SNAPSHOT_ROOT",
    "LICENSING_MODES",
    "Snapshot",
    "SnapshotError",
    "SnapshotIntegrityError",
    "SnapshotNotFoundError",
    "SnapshotStore",
    "SnapshotWriteOnceError",
    "canonical_json",
    "ingest",
    "sha256_bytes",
    "sha256_file",
    "utc_now_iso",
]