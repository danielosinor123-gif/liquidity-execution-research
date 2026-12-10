"""Content addressing for raw source payloads.

Every snapshot is named by the sha256 of its exact bytes, so an id is a claim
about content that ``verify()`` can re-check at any time. Floats never enter a
digest input: the input is the payload as received, byte for byte.
"""

from __future__ import annotations

import hashlib
from pathlib import Path


def sha256_bytes(data: bytes) -> str:
    """Lowercase hex sha256 of ``data``."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(f"sha256_bytes expects bytes, got {type(data).__name__}")
    return hashlib.sha256(bytes(data)).hexdigest()


def sha256_file(path: str | Path, chunk_size: int = 1 << 20) -> str:
    """Streaming sha256 of a file, so large payloads never load into memory."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()