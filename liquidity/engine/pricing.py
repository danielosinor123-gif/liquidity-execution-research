"""Reference pricing, arrival benchmarks and the separated cost lines.

Uniform across policies: pricing is engine-level (docs/blueprint-phase2.md
section 1, "Pricing is engine-level, uniform across policies"). Nothing here
is a fill price — every number is a *reference convention* applied to a
versioned session record (docs/contracts.md section 4, "Pricing (modelling
choice, not a fill)").

Money stays in integer kobo; ratios stay ``Fraction``. Two hard rules from the
contract are implemented literally:

* ``slippage_kobo = simulated_proceeds_kobo - arrival_benchmark_proceeds_kobo``;
* transaction cost is a separate bps line item applied to proceeds and is
  **never** folded into slippage.
"""

from __future__ import annotations

from typing import Any, Sequence

from fractions import Fraction

from liquidity.exact import round_half_up
from liquidity.policies import BlockCode

from .asof import read_position
from .models import (
    ArrivalBasis,
    ArrivalBenchmark,
    ArrivalPriceUnavailable,
    PriceConvention,
    ReplayRow,
)


# ---------------------------------------------------------------------------
# Reference price selection
# ---------------------------------------------------------------------------


def reference_price(record: Any, convention: PriceConvention) -> int | None:
    """Reference price of one session under the chosen convention (kobo).

    ``None`` means "the source withheld this price" — it is never imputed and
    never replaced by a zero. Only int/None are accepted: no float money.
    """
    convention = PriceConvention(convention)
    if convention is PriceConvention.CLOSE:
        price = record.close_kobo
    elif convention is PriceConvention.RAW_CLOSE:
        price = record.raw_close_kobo
    else:  # pragma: no cover - enum is closed
        raise ValueError(f"unknown price convention: {convention!r}")
    if price is not None and (isinstance(price, bool) or not isinstance(price, int)):
        raise TypeError(f"reference price must be integer kobo or None, got {type(price).__name__}")
    return price


# ---------------------------------------------------------------------------
# Proceeds, slippage, costs
# ---------------------------------------------------------------------------


def simulated_proceeds(allocated_shares: int, price_kobo: int) -> int:
    """One session's contribution to ``sum(q_t * P_t)`` (contract §4)."""
    return allocated_shares * price_kobo


def arrival_benchmark_proceeds(allocated_total: int, arrival_price_kobo: int) -> int:
    """Counterfactual proceeds at the arrival reference price: ``sum(q_t) * P_arrival``."""
    return allocated_total * arrival_price_kobo


def slippage_kobo(simulated_proceeds_kobo: int, arrival_benchmark_proceeds_kobo: int) -> int:
    """``slippage = simulated_proceeds - sum(q_t * P_arrival)`` — costs never land here."""
    return simulated_proceeds_kobo - arrival_benchmark_proceeds_kobo


def transaction_cost_kobo(simulated_proceeds_kobo: int, transaction_cost_bps: Any) -> int:
    """Separate cost line: bps of proceeds, rounded half-up to whole kobo.

    Documented rounding choice: the exact rational amount is
    ``proceeds * bps / 10000``; it is reported in whole kobo with
    ``round_half_up`` (ties away from zero) via the frozen ``exact`` helpers.
    ``None`` bps means "no cost line configured" and reports 0.
    """
    if transaction_cost_bps is None:
        return 0
    if isinstance(transaction_cost_bps, bool) or not isinstance(transaction_cost_bps, (int, Fraction)):
        raise TypeError(
            "transaction_cost_bps must be an int/Fraction of basis points or None, "
            f"got {type(transaction_cost_bps).__name__}"
        )
    amount = Fraction(simulated_proceeds_kobo) * Fraction(transaction_cost_bps) / 10_000
    return round_half_up(amount)


def residual_notional_kobo(residual_shares: int, price_kobo: int) -> int:
    """Value of the unfilled residual at the booking reference price (kobo)."""
    return residual_shares * price_kobo


# ---------------------------------------------------------------------------
# Arrival benchmark resolution (ADR-2)
# ---------------------------------------------------------------------------


def _first_allocated_session(rows: Sequence[ReplayRow]) -> int | None:
    """1-based replay index of the first session with q_t > 0, if any."""
    for row in rows:
        if row.allocated_shares > 0:
            return row.session_index
    return None


def resolve_arrival_benchmark(
    *,
    rows: Sequence[ReplayRow],
    dataset: Any,
    start_index: int,
    basis: ArrivalBasis | str,
    convention: PriceConvention,
) -> ArrivalBenchmark:
    """Resolve the arrival benchmark for a completed replay path.

    Semantics (ADR-2), all three bases implemented literally:

    * ``FIRST_REPLAY_SESSION`` — the first session of the replay window;
    * ``LAST_PRE_START_SESSION`` — the session immediately before the window;
    * ``PRECEDING_FIRST_ALLOCATION`` (contract literal, and the enum default) —
      the reference price of the session immediately preceding the **first
      session at which an allocation actually happened** (``q_t > 0``). If the
      first allocation is the very first replay session, the preceding session
      is the last pre-start session. Documented edge case: if the order never
      allocated anything, there is no "first allocation" to precede, so the
      benchmark falls back to the session preceding the replay window (the
      same session ``LAST_PRE_START_SESSION`` would use).

    ``ArrivalPriceUnavailable`` is raised — never silently defaulted — when the
    anchoring session does not exist, or when its reference price is withheld
    under the chosen convention.
    """
    basis = ArrivalBasis(basis)
    convention = PriceConvention(convention)

    if basis is ArrivalBasis.FIRST_REPLAY_SESSION:
        position = start_index
    elif basis is ArrivalBasis.LAST_PRE_START_SESSION:
        position = start_index - 1
    else:  # PRECEDING_FIRST_ALLOCATION
        first_t = _first_allocated_session(rows)
        if first_t is None:
            position = start_index - 1
        else:
            position = start_index + first_t - 2

    if position < 0:
        raise ArrivalPriceUnavailable(
            f"arrival basis {basis.value} needs a session before the replay window, "
            "but the replay starts at the first dataset session"
        )
    record = read_position(dataset, position)
    price = reference_price(record, convention)
    if price is None:
        raise ArrivalPriceUnavailable(
            f"arrival basis {basis.value} resolves to session "
            f"{record.session_date.isoformat()} whose reference price "
            f"({convention.value}) is missing"
        )
    return ArrivalBenchmark(basis=basis, session_date=record.session_date, price_kobo=price)


def blocked_counter(rows: Sequence[ReplayRow]) -> dict[str, int]:
    """Count blocked sessions by BlockCode text (reporting convenience).

    A blocked session is one whose engine-level ``block_code`` is not None.
    """
    counts: dict[str, int] = {}
    for row in rows:
        if row.block_code is None:
            continue
        key = BlockCode(row.block_code).value
        counts[key] = counts.get(key, 0) + 1
    return counts


__all__ = [
    "arrival_benchmark_proceeds",
    "blocked_counter",
    "reference_price",
    "resolve_arrival_benchmark",
    "residual_notional_kobo",
    "simulated_proceeds",
    "slippage_kobo",
    "transaction_cost_kobo",
]