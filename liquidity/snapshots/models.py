"""Immutable snapshot records (docs/contracts.md section 3).

A snapshot manifest records provider, underlying source, retrieval timestamp
(UTC), content sha256, byte length, encoding, endpoint/URI, and license tier.
Content is addressed by sha256; the timestamp lives *only* here (never in a
dataset id) so two retrievals of the same bytes stay the same snapshot.

Layering: snapshots sit *below* adapters in the data flow (adapters ->
snapshots -> validation), so the adapter payload type is imported for typing
only — never at runtime.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from .hashing import sha256_bytes

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..adapters.base import SourcePayload

LICENSING_MODES = ("internal_research_only", "demonstration_permitted")


def utc_now_iso() -> str:
    """Wall-clock retrieval timestamp. Manifests only — never an identity input."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def canonical_json(obj: Any) -> bytes:
    """Canonical JSON bytes: sorted keys, no whitespace, ASCII only."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


@dataclass(frozen=True)
class Snapshot:
    """One immutable raw retrieval. ``snapshot_id`` is derived, never assigned."""

    snapshot_id: str  # "snap:<sha256hex>"
    provider: str
    underlying_source: str
    retrieved_at_utc: str
    sha256: str
    byte_length: int
    encoding: str
    uri: str
    license_tier: str
    licensing_mode: str
    raw_media_type: str

    def __post_init__(self) -> None:
        expected = f"snap:{self.sha256}"
        if self.snapshot_id != expected:
            raise ValueError(
                "snapshot_id must equal 'snap:<sha256>' for the stored bytes: "
                f"got {self.snapshot_id!r}, expected {expected!r}"
            )
        if len(self.sha256) != 64:
            raise ValueError(f"sha256 must be 64 hex characters, got {len(self.sha256)}")
        if self.byte_length < 0:
            raise ValueError("byte_length must not be negative")
        if self.licensing_mode not in LICENSING_MODES:
            raise ValueError(
                f"licensing_mode must be one of {LICENSING_MODES}, got {self.licensing_mode!r}"
            )

    @classmethod
    def from_payload(
        cls,
        payload: "SourcePayload",
        licensing_mode: str,
        retrieved_at_utc: str | None = None,
    ) -> "Snapshot":
        """Address a payload by its content. Deterministic unless a clock is requested."""
        digest = sha256_bytes(payload.raw_bytes)
        return cls(
            snapshot_id=f"snap:{digest}",
            provider=payload.provider,
            underlying_source=payload.underlying_source,
            retrieved_at_utc=retrieved_at_utc or utc_now_iso(),
            sha256=digest,
            byte_length=len(payload.raw_bytes),
            encoding=payload.encoding,
            uri=payload.uri,
            license_tier=payload.license_tier,
            licensing_mode=licensing_mode,
            raw_media_type=payload.media_type,
        )

    def canonical_dict(self) -> dict[str, Any]:
        """Field-for-field dict of the manifest (docs/contracts.md section 3)."""
        return {
            "byte_length": self.byte_length,
            "encoding": self.encoding,
            "license_tier": self.license_tier,
            "licensing_mode": self.licensing_mode,
            "provider": self.provider,
            "raw_media_type": self.raw_media_type,
            "retrieved_at_utc": self.retrieved_at_utc,
            "sha256": self.sha256,
            "snapshot_id": self.snapshot_id,
            "underlying_source": self.underlying_source,
            "uri": self.uri,
        }

    def canonical_bytes(self) -> bytes:
        return canonical_json(self.canonical_dict())