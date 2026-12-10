"""The replay engine.

One entry point for consumers (``liquidity/pipeline.py``, ``notebook/``,
``app/``): ``replay(dataset, request)`` / ``replay_all(dataset, requests)``.
Everything else here exists to make those two functions as-of correct:

* ``asof`` — the guard, the tripwire, the violation;
* ``pricing`` — reference prices, arrival benchmarks, slippage and the
  separately-reported transaction cost line;
* ``models`` — the frozen value objects and their canonical serialization.
"""

from __future__ import annotations

from .asof import (
    AsOfGuard,
    AsOfViolation,
    BLOCKING_QUALITY_FLAGS,
    LeakTripwire,
    observation_from_record,
    read_position,
)
from .models import (
    ArrivalBasis,
    ArrivalBenchmark,
    ArrivalPriceUnavailable,
    InsufficientPreStartData,
    PriceConvention,
    ReplayRequest,
    ReplayResult,
    ReplayRow,
    ValuationGapError,
    canonical_bytes,
    canonical_sha256,
    fraction_json,
)
from .pricing import (
    arrival_benchmark_proceeds,
    blocked_counter,
    reference_price,
    resolve_arrival_benchmark,
    residual_notional_kobo,
    simulated_proceeds,
    slippage_kobo,
    transaction_cost_kobo,
)
from .replay import classify_block, pre_start_capacity, replay, replay_all

__all__ = [
    "ArrivalBasis",
    "ArrivalBenchmark",
    "ArrivalPriceUnavailable",
    "AsOfGuard",
    "AsOfViolation",
    "BLOCKING_QUALITY_FLAGS",
    "InsufficientPreStartData",
    "LeakTripwire",
    "PriceConvention",
    "ReplayRequest",
    "ReplayResult",
    "ReplayRow",
    "ValuationGapError",
    "arrival_benchmark_proceeds",
    "blocked_counter",
    "canonical_bytes",
    "canonical_sha256",
    "classify_block",
    "fraction_json",
    "observation_from_record",
    "pre_start_capacity",
    "read_position",
    "reference_price",
    "replay",
    "replay_all",
    "resolve_arrival_benchmark",
    "residual_notional_kobo",
    "simulated_proceeds",
    "slippage_kobo",
    "transaction_cost_kobo",
]