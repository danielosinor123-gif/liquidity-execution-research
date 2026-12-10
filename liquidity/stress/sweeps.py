"""Layer C parameter sweeps.

Each sweep takes a base ``ReplayRequest`` (imported from
``liquidity.engine.models`` by the caller; this module never imports the engine,
it only builds requests with ``dataclasses.replace``) and returns a list of
requests that differ in exactly one parameter. Every returned request is:

- tagged ``scenario_tag="stress"`` (docs/contracts.md section 6: every result
  row is tagged ``observed`` or ``stress``);
- given a deterministic ``scenario_id`` naming the transform and the swept
  value, so ids are stable across rebuilds;
- unique by content, hence unique by ``request_id`` (the engine hashes the
  canonical request bytes).

A sweep changes a parameter; it never changes the data. Data transforms live in
``liquidity.stress.volume``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from fractions import Fraction
from typing import Any, Iterable

from ..exact import fraction_to_str
from .models import SCENARIO_TAG_STRESS, scenario_id_for
from .volume import as_fraction


def _validate_base(base: Any) -> None:
    for field_name in (
        "instrument_id",
        "order_shares",
        "horizon_sessions",
        "start_session_date",
        "policy",
        "price_convention",
        "arrival_basis",
        "transaction_cost_bps",
    ):
        if not hasattr(base, field_name):
            raise TypeError(f"base request is not a ReplayRequest (missing {field_name})")


def _stress_request(base: Any, scenario_id: str, **overrides: Any) -> Any:
    """Copy ``base`` with the swept parameter and the stress tag applied."""
    _validate_base(base)
    return replace(base, scenario_tag=SCENARIO_TAG_STRESS, scenario_id=scenario_id, **overrides)


def participation_grid(base: Any, alphas: Iterable[Any]) -> list[Any]:
    """Sweep the participation cap ``alpha`` (``PolicyParams.alpha``)."""
    _validate_base(base)
    requests: list[Any] = []
    for alpha in alphas:
        value = as_fraction(alpha)
        if value <= 0:
            raise ValueError("alpha must be positive")
        scenario_id = scenario_id_for("participation_grid", alpha=value)
        requests.append(
            _stress_request(
                base,
                scenario_id,
                policy=replace(base.policy, alpha=value),
            )
        )
    return requests


def trailing_window_grid(base: Any, windows: Iterable[Any], min_priors: Iterable[Any]) -> list[Any]:
    """Sweep the AT trailing window ``W`` and the minimum prior sessions ``m``.

    The cartesian product is emitted in a deterministic order: ``windows`` outer,
    ``min_priors`` inner.
    """
    _validate_base(base)
    window_values = _positive_ints(windows, "windows")
    prior_values = _positive_ints(min_priors, "min_priors")
    requests: list[Any] = []
    for window in window_values:
        for min_prior in prior_values:
            scenario_id = scenario_id_for(
                "trailing_window_grid", window=window, min_prior=min_prior
            )
            requests.append(
                _stress_request(
                    base,
                    scenario_id,
                    policy=replace(base.policy, window=window, min_prior=min_prior),
                )
            )
    return requests


def max_horizon_cap(base: Any, horizons: Iterable[Any]) -> list[Any]:
    """Sweep the horizon ``T`` (``horizon_sessions``)."""
    _validate_base(base)
    horizon_values = _positive_ints(horizons, "horizons")
    requests: list[Any] = []
    for horizon in horizon_values:
        scenario_id = scenario_id_for("max_horizon_cap", horizon_sessions=horizon)
        requests.append(_stress_request(base, scenario_id, horizon_sessions=horizon))
    return requests


def alternate_start_dates(base: Any, start_session_dates: Iterable[date]) -> list[Any]:
    """Sweep the replay start date (``start_session_date``)."""
    _validate_base(base)
    requests: list[Any] = []
    for start_date in start_session_dates:
        if not isinstance(start_date, date):
            raise TypeError(f"start_session_dates must be dates, got {type(start_date).__name__}")
        scenario_id = scenario_id_for("alternate_start_dates", start_session_date=start_date)
        requests.append(_stress_request(base, scenario_id, start_session_date=start_date))
    return requests


def _positive_ints(values: Iterable[Any], name: str) -> list[int]:
    result: list[int] = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{name} entries must be ints, got {type(value).__name__}")
        if value < 1:
            raise ValueError(f"{name} entries must be >= 1, got {value}")
        result.append(value)
    return result


def order_size_grid(base: Any, order_shares: Iterable[Any]) -> list[Any]:
    """Sweep the order size ``N`` (``order_shares``).

    ADR-4 uses this to show that smaller orders do complete under some policies,
    which is the honest counterweight to "no policy completes at 8,000,000".
    """
    _validate_base(base)
    requests: list[Any] = []
    for shares in order_shares:
        if isinstance(shares, bool) or not isinstance(shares, int):
            raise TypeError(f"order_shares entries must be ints, got {type(shares).__name__}")
        if shares < 1:
            raise ValueError(f"order_shares entries must be >= 1, got {shares}")
        scenario_id = scenario_id_for("order_size_grid", order_shares=shares)
        requests.append(_stress_request(base, scenario_id, order_shares=shares))
    return requests


def describe_alpha(value: Fraction) -> str:
    """Exact text for an alpha, for report labels (never a float)."""
    return fraction_to_str(value)


def available_sweeps() -> tuple[str, ...]:
    """The named sweeps, matching docs/contracts.md section 6."""
    return (
        "participation_grid",
        "trailing_window_grid",
        "max_horizon_cap",
        "alternate_start_dates",
        "order_size_grid",
    )