"""Adapter -> snapshot -> canonical rows (docs/blueprint-phase2.md, "snapshots/").

``ingest`` is the single path from a source to canonical rows, and it is the only
place where a raw retrieval becomes analysable:

1. ``adapter.fetch(request)`` — one immutable payload.
2. hash + write it into the store (write-once, content-addressed).
3. ``adapter.parse(payload)`` — rows, each stamped with the snapshot id.

The snapshot is written *before* parsing, so a row can always be traced back to
exact bytes; and the timestamp is recorded once, in the manifest, rather than
leaking into any row or id.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from ..adapters.base import CanonicalRow, FetchRequest, SourceAdapter
from .models import Snapshot, utc_now_iso
from .store import SnapshotStore

if TYPE_CHECKING:  # pragma: no cover - typing only
    pass

__all__ = ["ingest"]


def ingest(
    adapter: SourceAdapter,
    request: FetchRequest,
    store: SnapshotStore,
    retrieved_at_utc: str | None = None,
) -> tuple[Snapshot, tuple[CanonicalRow, ...]]:
    """Fetch, snapshot, and parse. Returns (snapshot, rows-with-snapshot-id)."""
    payload = adapter.fetch(request)
    snapshot = store.write(
        Snapshot.from_payload(
            payload,
            licensing_mode=adapter.licensing_mode(),
            retrieved_at_utc=retrieved_at_utc or utc_now_iso(),
        ),
        payload.raw_bytes,
    )
    rows = tuple(
        replace(row, snapshot_id=snapshot.snapshot_id) for row in adapter.parse(payload)
    )
    return snapshot, rows