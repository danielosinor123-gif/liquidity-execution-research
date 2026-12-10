"""Canonical (float-free, JSON-safe) rendering of the result graph.

Every hashable statement this platform makes — a dataset id, a request id, a
result id, a report bundle — is derived from :func:`canonical_bytes`, which is a
deterministic function of the *values* involved and of nothing else (no
wall-clock, no iterator order, no float repr).

Two guarantees are enforced here rather than by convention:

1. **No float survives.** The walker in :func:`to_canonical_dict` inspects every
   node and raises :class:`CanonicalFloatError` the moment it sees a ``float``
   (this also catches ``numpy.float64``, because it subclasses ``float``). Money
   is integer kobo, quantities are whole shares, ratios are ``Fraction`` and are
   emitted as ``{"num": n, "den": d}``.
2. **Determinism.** Mapping keys are sorted at serialisation time, sets are
   ordered by a value-derived key, and ``Fraction`` is always reduced, so two
   structurally equal objects produce byte-identical output no matter how they
   were constructed (see tests/test_report_canonical.py).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import fields, is_dataclass
from datetime import date, datetime, time, timedelta
from fractions import Fraction
from typing import Any, Iterable, Mapping


class CanonicalFloatError(ValueError):
    """Raised when a float — or any value that is not JSON-safe and exact —
    reaches the canonical layer.

    A float in the result graph means money, shares, or a ratio has silently
    left the exact-arithmetic domain. The only allowed repair is upstream: fix
    the value at its source, never coerce it here.
    """


_FRACTION_KEYS = ("num", "den")


def _sorted_iterable(items: Iterable[Any], path: str) -> list[Any]:
    """Order a set/frozenset by a value-derived key so canonical bytes are stable."""
    converted = [_convert(item, f"{path}[]") for item in items]
    return sorted(converted, key=lambda v: (type(v).__name__, repr(v)))


def _convert_mapping(value: Mapping[Any, Any], path: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, item in value.items():
        converted_key = _convert(key, f"{path}.key")
        if not isinstance(converted_key, str):
            raise CanonicalFloatError(
                f"{path}: canonical objects accept only string keys, got "
                f"{type(converted_key).__name__}"
            )
        out[converted_key] = _convert(item, f"{path}.{converted_key}")
    return out


def _convert_dataclass(value: Any, path: str) -> dict[str, Any]:
    # Some frozen contracts ship their own canonical_dict() (SessionRecord,
    # DatasetManifest, Exclusion). Prefer it — then still walk the result, so a
    # float or a non-reduced Fraction can never slip through the vendor hook.
    hook = getattr(value, "canonical_dict", None)
    if callable(hook):
        try:
            payload = hook()
        except TypeError as exc:
            # A vendor canonical_dict refusing its own payload (e.g. the engine
            # rejecting a float participation) is a canonical failure.
            raise CanonicalFloatError(f"{path}: canonical_dict() refused: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise CanonicalFloatError(
                f"{path}: canonical_dict() must return a Mapping, got {type(payload).__name__}"
            )
        return _convert_mapping(payload, path)
    out: dict[str, Any] = {}
    for f in fields(value):
        out[f.name] = _convert(getattr(value, f.name), f"{path}.{f.name}")
    return out


def _convert(obj: Any, path: str = "$") -> Any:
    # bool before int: bool is an int subclass and must stay JSON true/false.
    if obj is None or isinstance(obj, (str, bool)):
        return obj
    if isinstance(obj, float):
        raise CanonicalFloatError(
            f"{path}: float {obj!r} reached the canonical layer; money is integer kobo, "
            "shares are whole shares, ratios are fractions.Fraction"
        )
    if isinstance(obj, Fraction):
        if obj.denominator == 0:  # pragma: no cover - Fraction forbids this
            raise CanonicalFloatError(f"{path}: Fraction with zero denominator")
        return {"num": int(obj.numerator), "den": int(obj.denominator)}
    if isinstance(obj, int):  # after Fraction: Fraction is not an int subclass
        return int(obj)
    if hasattr(obj, "__dataclass_fields__"):
        return _convert_dataclass(obj, path)
    if isinstance(obj, Mapping):
        return _convert_mapping(obj, path)
    if isinstance(obj, (set, frozenset)):
        return _sorted_iterable(obj, path)
    if isinstance(obj, (list, tuple)):
        return [_convert(item, f"{path}[{i}]") for i, item in enumerate(obj)]
    # str Enums (BlockCode) render as their value; other Enums as their value too.
    if hasattr(obj, "value") and hasattr(type(obj), "__members__"):
        return _convert(obj.value, f"{path}.value")
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, time):
        return obj.isoformat()
    raise CanonicalFloatError(
        f"{path}: unsupported type {type(obj).__name__} in canonical output; "
        "convert it explicitly to str / int / Fraction / None before rendering"
    )


def to_canonical_dict(obj: Any) -> dict[str, Any] | list[Any]:
    """Recursively convert ``obj`` to a JSON-safe, float-free primitive tree.

    - dataclasses -> ``{field: value}`` (or the contract's own
      ``canonical_dict()`` when it defines one)
    - ``Fraction`` -> ``{"num": n, "den": d}`` (reduced, denominator > 0)
    - ``tuple``/``list`` -> list, ``Mapping`` -> str-keyed dict, ``set`` ->
      value-ordered list, ``Enum`` -> its value, ``date``/``time`` -> ISO text
    - ``float`` -> :class:`CanonicalFloatError`, always
    """
    converted = _convert(obj)
    if not isinstance(converted, (dict, list)):
        raise CanonicalFloatError(
            f"canonical output must be an object or array, got {type(converted).__name__}"
        )
    return converted


def canonical_json_text(obj: Any) -> str:
    """Canonical JSON text: sorted keys, tight separators, ASCII only."""
    return json.dumps(
        to_canonical_dict(obj),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def canonical_bytes(obj: Any) -> bytes:
    """The canonical byte form. Deterministic: same values -> same bytes."""
    return canonical_json_text(obj).encode("ascii")


def canonical_sha256(obj: Any) -> str:
    """Hex sha256 of :func:`canonical_bytes`.

    Returned bare (no prefix) so it can be diffed by hand; callers that need an
    ``id:`` style handle compose their own prefix, as
    ``compute_dataset_id`` does with ``ds:``.
    """
    return hashlib.sha256(canonical_bytes(obj)).hexdigest()


__all__ = [
    "CanonicalFloatError",
    "canonical_bytes",
    "canonical_json_text",
    "canonical_sha256",
    "to_canonical_dict",
]