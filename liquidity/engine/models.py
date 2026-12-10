"""Engine value objects for the replay engine (docs/blueprint-phase2.md "engine/models.py").

The frozen signatures are implemented verbatim. Every value object carries a
``canonical_dict()`` producing JSON-safe primitives (Fractions as
``{"num": .., "den": ..}``), and every deterministic id is a sha256 over
``canonical_bytes()`` of that payload -- never over wall-clock state
(docs/blueprint-phase2.md section 1, "Deterministic ids").

The engine's error types also live here: this module imports nothing from
``pricing``/``replay``, so both of those can raise the errors without an
import cycle.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from enum import Enum
from fractions import Fraction
from typing import Any, Sequence

from liquidity import ENGINE_VERSION
from liquidity.dataset.models import SessionRecord  # noqa: F401  (documented type link)
from liquidity.policies import BlockCode, PolicyParams

# ---------------------------------------------------------------------------
# Canonical encoding
# ---------------------------------------------------------------------------


def _json_safe(value: Any) -> Any:
    """Walk a value into JSON-safe primitives; floats are rejected outright."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, Fraction):
        return {"num": value.numerator, "den": value.denominator}
    if isinstance(value, int):
        return value
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Enum):
        return _json_safe(value.value)
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    raise TypeError(
        f"canonical_bytes: non-canonical value of type {type(value).__name__}: {value!r}"
    )


def _enum_text(value: Any) -> str:
    """Enum members canonicalise to their value; plain strings pass through.

    A ``BlockCode`` may legitimately reach this point as its text (a stored or
    round-tripped value), so ``getattr(..., "value", ...)`` keeps both forms
    canonical without ever inventing a third spelling.
    """
    return str(getattr(value, "value", value))


def canonical_bytes(obj: Any) -> bytes:
    """Deterministic JSON bytes: sorted keys, no whitespace, ASCII, no floats.

    Used for the deterministic ids (``request_id`` / ``result_id``) and by the
    as-of leakage test, which compares these bytes byte-for-byte.
    """
    return json.dumps(
        _json_safe(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")


def canonical_sha256(obj: Any) -> str:
    return hashlib.sha256(canonical_bytes(obj)).hexdigest()


def fraction_json(value: Fraction) -> dict[str, int]:
    """Canonical wire form of an exact ratio: {"num": .., "den": ..}.

    A float is rejected outright: ``Fraction(0.25)`` would silently exactify
    the float instead of refusing it, and floats must never enter canonical
    output (docs/contracts.md section 1).
    """
    if isinstance(value, bool) or not isinstance(value, Fraction):
        raise TypeError(
            f"canonical output accepts only exact Fractions, got {type(value).__name__}: "
            f"{value!r}"
        )
    return {"num": value.numerator, "den": value.denominator}


# ---------------------------------------------------------------------------
# Enums and engine error types
# ---------------------------------------------------------------------------


class PriceConvention(str, Enum):
    """Reference-price convention (docs/contracts.md section 4 — a modelling
    choice, never an observed fill price)."""

    CLOSE = "close"
    RAW_CLOSE = "raw_close"


class ArrivalBasis(str, Enum):
    """Which session anchors the arrival benchmark (ADR-2: always explicit)."""

    PRECEDING_FIRST_ALLOCATION = "preceding_first_allocation"
    FIRST_REPLAY_SESSION = "first_replay_session"
    LAST_PRE_START_SESSION = "last_pre_start_session"


class InsufficientPreStartData(RuntimeError):
    """A policy needing a strictly pre-start estimate has none.

    Raised by the engine for HC when the pre-start window carries no non-null
    volume: never a silent fallback (docs/blueprint-phase2.md "engine/replay.py").
    """


class ArrivalPriceUnavailable(RuntimeError):
    """The session anchoring the arrival benchmark has no reference price.

    Either the anchoring session does not exist (e.g. LAST_PRE_START_SESSION
    requested for a replay window that begins at the first dataset session) or
    its reference price is withheld under the chosen convention.
    """


class ValuationGapError(RuntimeError):
    """``q_t > 0`` while the session's reference price is missing.

    An allocation with no reference price cannot be valued; the engine fails
    loudly rather than imputing a price.
    """


# ---------------------------------------------------------------------------
# Replay request
# ---------------------------------------------------------------------------


def _coerce_enum(enum_cls: type[Enum], value: Any, field: str) -> Enum:
    """Accept an enum member, its value, or its member NAME.

    The documented facade API spells bases by member name (``LAST_PRE_START_SESSION``)
    while canonical output uses values (``last_pre_start_session``); both resolve to
    the same member so a caller cannot construct a request that fails to canonicalise.
    """
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, str):
        try:
            return enum_cls(value)
        except ValueError:
            try:
                return enum_cls[value]
            except KeyError as exc:
                raise ValueError(
                    f"unknown {field} {value!r}; expected one of "
                    f"{[m.name for m in enum_cls]} (or its value)"
                ) from exc
    raise TypeError(f"{field} must be a {enum_cls.__name__} or str, got {type(value).__name__}")


@dataclass(frozen=True)
class ReplayRequest:
    """One replay experiment. ``request_id`` is a sha256 over its canonical bytes."""

    instrument_id: str
    order_shares: int
    horizon_sessions: int
    start_session_date: date
    policy: PolicyParams
    price_convention: PriceConvention = PriceConvention.CLOSE
    arrival_basis: ArrivalBasis = ArrivalBasis.PRECEDING_FIRST_ALLOCATION
    transaction_cost_bps: Fraction | None = None
    scenario_tag: str = "observed"
    scenario_id: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "price_convention", _coerce_enum(PriceConvention, self.price_convention, "price_convention")
        )
        object.__setattr__(
            self, "arrival_basis", _coerce_enum(ArrivalBasis, self.arrival_basis, "arrival_basis")
        )
        bps = self.transaction_cost_bps
        if bps is not None:
            if isinstance(bps, bool) or not isinstance(bps, (int, Fraction)):
                raise TypeError(
                    "transaction_cost_bps must be an int/Fraction of basis points or None, "
                    f"got {type(bps).__name__}"
                )
            bps = Fraction(bps)
            if bps < 0:
                raise ValueError("transaction_cost_bps must be non-negative")
            object.__setattr__(self, "transaction_cost_bps", bps)
        if self.order_shares < 0:
            raise ValueError("order_shares must be >= 0")
        if self.horizon_sessions < 1:
            raise ValueError("horizon_sessions must be >= 1")

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "instrument_id": self.instrument_id,
            "order_shares": self.order_shares,
            "horizon_sessions": self.horizon_sessions,
            "start_session_date": self.start_session_date.isoformat(),
            "policy": {
                "policy_id": self.policy.policy_id,
                "alpha": fraction_json(self.policy.alpha),
                "kappa": fraction_json(self.policy.kappa),
                "window": self.policy.window,
                "min_prior": self.policy.min_prior,
                "sessions": self.policy.sessions,
                "hard_block_on_breach": self.policy.hard_block_on_breach,
                "version": self.policy.version,
            },
            "price_convention": _enum_text(self.price_convention),
            "arrival_basis": _enum_text(self.arrival_basis),
            "transaction_cost_bps": (
                None if self.transaction_cost_bps is None else fraction_json(self.transaction_cost_bps)
            ),
            "scenario_tag": self.scenario_tag,
            "scenario_id": self.scenario_id,
        }

    @property
    def request_id(self) -> str:
        return f"req:{canonical_sha256(self.canonical_dict())}"


# ---------------------------------------------------------------------------
# Replay rows / arrival benchmark / result
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReplayRow:
    """One session of a replay. ``participation`` is None, never 0, when the
    session volume is missing or non-positive (docs/contracts.md section 4)."""

    session_index: int
    session_date: date
    volume_shares: int | None
    reference_price_kobo: int | None
    allocated_shares: int
    remaining_before: int
    remaining_after: int
    block_code: BlockCode | None
    advisories: tuple[str, ...]
    participation: Fraction | None
    capacity_used: int | None
    quality_flags: tuple[str, ...]
    scenario_tag: str

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "session_index": self.session_index,
            "session_date": self.session_date.isoformat(),
            "volume_shares": self.volume_shares,
            "reference_price_kobo": self.reference_price_kobo,
            "allocated_shares": self.allocated_shares,
            "remaining_before": self.remaining_before,
            "remaining_after": self.remaining_after,
            "block_code": None if self.block_code is None else _enum_text(self.block_code),
            "advisories": list(self.advisories),
            "participation": None if self.participation is None else fraction_json(self.participation),
            "capacity_used": self.capacity_used,
            "quality_flags": sorted(self.quality_flags),
            "scenario_tag": self.scenario_tag,
        }


@dataclass(frozen=True)
class ArrivalBenchmark:
    """The pricing anchor: basis, its session, and its reference price (kobo)."""

    basis: ArrivalBasis
    session_date: date
    price_kobo: int

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "basis": _enum_text(self.basis),
            "session_date": self.session_date.isoformat(),
            "price_kobo": self.price_kobo,
        }


@dataclass(frozen=True)
class ReplayResult:
    """One completed (or incomplete) replay. ``result_id`` hashes the canonical
    payload without itself, so identical inputs give identical ids."""

    result_id: str
    request_id: str
    instrument_id: str
    policy_id: str
    policy_version: str
    ex_post: bool
    order_shares: int
    horizon_sessions: int
    start_session_date: date
    arrival: ArrivalBenchmark
    rows: tuple[ReplayRow, ...]
    allocated_total: int
    residual_shares: int
    completion_session_index: int | None
    completion_session_date: date | None
    complete: bool
    simulated_proceeds_kobo: int
    arrival_benchmark_proceeds_kobo: int
    slippage_kobo: int
    transaction_cost_kobo: int
    residual_notional_kobo: int
    breach_session_count: int
    blocked_session_count: int
    scenario_tag: str
    dataset_id: str
    engine_version: str
    calendar_version: str

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "result_id": self.result_id,
            "request_id": self.request_id,
            "instrument_id": self.instrument_id,
            "policy_id": self.policy_id,
            "policy_version": self.policy_version,
            "ex_post": self.ex_post,
            "order_shares": self.order_shares,
            "horizon_sessions": self.horizon_sessions,
            "start_session_date": self.start_session_date.isoformat(),
            "arrival": self.arrival.canonical_dict(),
            "rows": [r.canonical_dict() for r in self.rows],
            "allocated_total": self.allocated_total,
            "residual_shares": self.residual_shares,
            "completion_session_index": self.completion_session_index,
            "completion_session_date": (
                None if self.completion_session_date is None else self.completion_session_date.isoformat()
            ),
            "complete": self.complete,
            "simulated_proceeds_kobo": self.simulated_proceeds_kobo,
            "arrival_benchmark_proceeds_kobo": self.arrival_benchmark_proceeds_kobo,
            "slippage_kobo": self.slippage_kobo,
            "transaction_cost_kobo": self.transaction_cost_kobo,
            "residual_notional_kobo": self.residual_notional_kobo,
            "breach_session_count": self.breach_session_count,
            "blocked_session_count": self.blocked_session_count,
            "scenario_tag": self.scenario_tag,
            "dataset_id": self.dataset_id,
            "engine_version": self.engine_version,
            "calendar_version": self.calendar_version,
        }

    @staticmethod
    def build(**fields: Any) -> "ReplayResult":
        """Construct with a content-addressed result_id (no wall-clock input)."""
        fields.setdefault("result_id", "")
        provisional = ReplayResult(**fields)
        payload = provisional.canonical_dict()
        payload.pop("result_id")
        result_id = f"res:{canonical_sha256(payload)}"
        return ReplayResult(**{**fields, "result_id": result_id})


def allocation_vector(rows: Sequence[ReplayRow]) -> tuple[int, ...]:
    """The q_1..q_t vector: the allocation series a replay produced."""
    return tuple(r.allocated_shares for r in rows)


__all__ = [
    "ArrivalBasis",
    "ArrivalBenchmark",
    "ArrivalPriceUnavailable",
    "ENGINE_VERSION",
    "InsufficientPreStartData",
    "PriceConvention",
    "ReplayRequest",
    "ReplayResult",
    "ReplayRow",
    "SessionRecord",
    "ValuationGapError",
    "allocation_vector",
    "canonical_bytes",
    "canonical_sha256",
    "fraction_json",
]
