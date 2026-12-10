"""The replay engine — the as-of correctness core of the platform.

``replay(dataset, request)`` walks the replay window session by session in a
**fixed order** (docs/blueprint-phase2.md "engine/replay.py"), never reordered:

1. ``obs = guard.reveal(t)``                    — the only read of session t;
2. ``block = classify(obs, halts_on_confirmed_no_trade)``  — engine-level;
3. build ``DecisionInput`` (prior = sessions 1..t-1) or ``ExPostInput`` for RV;
4. ``policy.decide`` / ``policy.decide_ex_post``;
5. ``q_t = 0`` when blocked, else ``min(r_t, decision.allocated_shares)``;
6. ``exceeds_alpha(q_t, V_t, alpha)`` -> advisory ``participation_breach``
   (+ ``q_t = 0`` and ``blocked:breach`` when ``hard_block_on_breach``);
7. ``participation = participation_ratio(q_t, V_t)`` only when the row is
   usable and ``V_t > 0`` — otherwise strictly ``None``, never 0;
8. ``q_t > 0`` with a missing reference price -> ``ValuationGapError``;
9. ``r_{t+1} = r_t - q_t``; ``proceeds += q_t * P_t``;
10. post-loop aggregates; residual and residual notional are always populated.

Pre-start work (all strictly before the replay window, so outside the guard):
EW builds its equal-share schedule, HC computes
``floor(kappa * median(non-null pre-start volumes))`` or raises
``InsufficientPreStartData`` — never a silent fallback — and AT uses only
``decision.prior`` (the pre-start buffer is invisible to AT).

Residual notional booking basis (documented choice): the unfilled residual is
valued at the **reference price of the last replay row** — the most recent
observable reference price under the request's convention. If the last row's
reference price is withheld (``None``), the arrival benchmark price is used as
the booking basis; the arrival benchmark is always resolvable by then (an
unresolvable one raised ``ArrivalPriceUnavailable`` before this point).
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from fractions import Fraction

from liquidity import ENGINE_VERSION
from liquidity.dataset.models import AnalyticalDataset, SessionRecord, compute_dataset_id
from liquidity.exact import exceeds_alpha, floor_div, median_fraction, participation_ratio
from liquidity.policies import (
    POLICY_REGISTRY,
    AllocationPolicy,
    BlockCode,
    DecisionInput,
    ExPostInput,
    PolicyParams,
    SessionObservation,
    build_equal_share_schedule,
)

from .asof import AsOfGuard, AsOfViolation, LeakTripwire, read_position
from .models import (
    ArrivalBasis,
    ArrivalPriceUnavailable,
    InsufficientPreStartData,
    PriceConvention,
    ReplayRequest,
    ReplayResult,
    ReplayRow,
    ValuationGapError,
)
from .pricing import (
    arrival_benchmark_proceeds,
    reference_price,
    resolve_arrival_benchmark,
    residual_notional_kobo,
    simulated_proceeds,
    slippage_kobo,
    transaction_cost_kobo,
)

#: Flags that make a session suspended. An affirmative exchange state, so it
#: outranks "missing volume", which outranks "confirmed no-trade".
_SUSPENDED_FLAGS = ("suspended_session",)
_MISSING_FLAGS = ("missing_row", "volume_suppressed")

#: Advisories are engine-level text; theOnly one the engine itself emits is the
#: participation breach advisory (contract §4, "Blocked states").
_PARTICIPATION_BREACH = "participation_breach"

__all__ = [
    "AsOfViolation",
    "ArrivalPriceUnavailable",
    "InsufficientPreStartData",
    "ValuationGapError",
    "classify_block",
    "pre_start_capacity",
    "replay",
    "replay_all",
]


# ---------------------------------------------------------------------------
# Blocked-state classification (engine-level, docs/contracts.md section 4)
# ---------------------------------------------------------------------------


def classify_block(
    observation: SessionObservation, halts_on_confirmed_no_trade: bool
) -> BlockCode | None:
    """Engine-level blocked states; the policy's posture only enters via ``halts``.

    * ``suspended_session`` -> ``blocked:suspended`` for every policy;
    * ``missing_row`` / ``volume_suppressed`` / ``volume_shares is None``
      -> ``blocked:missing`` for every policy (a missing row never becomes a
        no-trade day, and absence of data is never an allocation basis);
    * ``volume_shares == 0`` -> ``blocked:no_trade`` for policies that halt
      (every policy except EW, whose ``halts_on_confirmed_no_trade`` is False).

    Precedence when several apply: suspended > missing > no-trade. The check is
    driven by the volume *value* (None vs 0 vs positive), not by flags alone:
    a "zero_volume" flag on a positive-volume row is a data-quality
    inconsistency that validation owns, not the engine.
    """
    flags = set(observation.quality_flags)
    for flag in _SUSPENDED_FLAGS:
        if flag in flags:
            return BlockCode.SUSPENDED
    for flag in _MISSING_FLAGS:
        if flag in flags:
            return BlockCode.MISSING_VOLUME
    if observation.volume_shares is None:
        return BlockCode.MISSING_VOLUME
    if observation.volume_shares == 0 and halts_on_confirmed_no_trade:
        return BlockCode.CONFIRMED_NO_TRADE
    return None


# ---------------------------------------------------------------------------
# Pre-start estimates
# ---------------------------------------------------------------------------


def pre_start_capacity(pre_start_records: Sequence[SessionRecord], kappa: Fraction) -> int | None:
    """``C = floor(kappa * median(non-null pre-start volumes))`` or None.

    The population drops null (missing) volumes and keeps confirmed zeros, so a
    pre-start buffer that is entirely missing returns None and an
    all-zero buffer returns capacity 0 — a different fact from "no data".
    """
    volumes = [
        r.volume_shares for r in pre_start_records if r.volume_shares is not None
    ]
    if not volumes:
        return None
    median = median_fraction(volumes)
    assert median is not None
    scaled = Fraction(kappa) * median
    return floor_div(scaled.numerator, scaled.denominator)


def _instantiate(params: PolicyParams) -> AllocationPolicy:
    factory = POLICY_REGISTRY.get(params.policy_id)
    if factory is None:  # pragma: no cover - PolicyParams already validates
        raise ValueError(f"unknown policy_id: {params.policy_id!r}")
    return factory(params)


# ---------------------------------------------------------------------------
# The replay loop
# ---------------------------------------------------------------------------


def replay(dataset: AnalyticalDataset, request: ReplayRequest) -> ReplayResult:
    """Replay one request over one dataset and return the auditable result."""
    policy = _instantiate(request.policy)

    if dataset.instrument_id != request.instrument_id:
        raise ValueError(
            f"request instrument_id {request.instrument_id!r} does not match dataset "
            f"instrument_id {dataset.instrument_id!r}"
        )

    # Every dataset read goes through a tripwire; the guard tightens it after
    # each reveal, so the as-of discipline is enforced at runtime, not by hope.
    tripwire = dataset if isinstance(dataset, LeakTripwire) else LeakTripwire(dataset)

    start_index = tripwire.index_of(request.start_session_date)
    if start_index is None:
        raise ValueError(
            f"start_session_date {request.start_session_date.isoformat()} is not a session "
            f"of dataset {dataset.instrument_id!r}"
        )

    total = tripwire.session_count
    # The window is sessions[start : start+horizon]; a dataset that runs short
    # of the requested horizon is truncated (documented: the order may then be
    # incomplete, and the residual says so). No window record is read here:
    # every one is read by guard.reveal(t), exactly when it becomes legal.
    count = min(request.horizon_sessions, total - start_index)

    # Pre-start work: EW schedule (order shares + S) and HC capacity. The
    # schedule needs order_shares, which is why it is built here and not in
    # _plan_pre_start. A policy that cannot form its own estimate raises here
    # (InsufficientPreStartData) — before any benchmark resolution, so a
    # capability failure is never masked by an anchor failure.
    if policy.policy_id == "EW":
        schedule = build_equal_share_schedule(request.order_shares, policy.params.sessions)
    else:
        schedule = None
    if policy.policy_id == "HC":
        capacity = pre_start_capacity(
            tripwire.sessions_before(start_index + 1), policy.params.kappa
        )
        if capacity is None:
            raise InsufficientPreStartData(
                "HC needs a strictly pre-start volume estimate, but the pre-start window "
                f"(sessions before position {start_index + 1}) has no non-null volume; "
                "no silent fallback exists"
            )
    else:
        capacity = None

    guard = AsOfGuard(tripwire, start=start_index, count=count)

    rows: list[ReplayRow] = []
    remaining = request.order_shares
    proceeds = 0
    breach_count = 0
    blocked_count = 0
    completion_index: int | None = None
    alpha = request.policy.alpha
    convention = request.price_convention

    for t in range(1, count + 1):
        # (1) the only read of session t (the guard caches the record it just read)
        obs = guard.reveal(t)
        record = guard.record(t)
        # (2) engine-level classification
        block = classify_block(obs, halts_on_confirmed_no_trade=policy.halts_on_confirmed_no_trade)
        # (3)+(4) strictly pre-session decision input / ex-post input
        if policy.ex_post:
            decision = policy.decide_ex_post(
                ExPostInput(
                    t=t,
                    remaining=remaining,
                    final_volume=obs.volume_shares,
                    quality_flags=obs.quality_flags,
                )
            )
        else:
            decision = policy.decide(
                DecisionInput(
                    t=t,
                    remaining=remaining,
                    prior=guard.prefix(t - 1),
                    pre_start_capacity=capacity,
                    schedule=schedule,
                )
            )
        # (5) effective block and the clamped allocation
        effective = block if block is not None else decision.block
        if effective is None:
            q_t = min(remaining, decision.allocated_shares)
        else:
            q_t = 0
        # (6) participation breach advisory (counted even when hard-blocked)
        advisories = tuple(decision.advisories)
        if exceeds_alpha(q_t, obs.volume_shares, alpha):
            advisories = advisories + (_PARTICIPATION_BREACH,)
            breach_count += 1
            if request.policy.hard_block_on_breach:
                q_t = 0
                effective = BlockCode.PARTICIPATION_BREACH
        # (7) participation: None (never 0) when the session is blocked or its
        # volume is unusable. A blocked session made no allocation claim at
        # all, so "0% participation" would assert a deliberate non-participation
        # that did not happen; only an unblocked row can report a ratio.
        if (
            effective is None
            and obs.usable
            and obs.volume_shares is not None
            and obs.volume_shares > 0
        ):
            participation = participation_ratio(q_t, obs.volume_shares)
        else:
            participation = None
        # (8) an allocation cannot be valued without a reference price
        price = reference_price(record, convention)
        if q_t > 0 and price is None:
            raise ValuationGapError(
                f"session {t} ({obs.session_date.isoformat()}) allocated {q_t} shares but its "
                f"reference price ({convention.value}) is missing; an allocation with no "
                "reference price cannot be valued"
            )
        # (9) residual roll-forward and proceeds accumulation
        remaining_after = remaining - q_t
        if q_t > 0:
            proceeds += simulated_proceeds(q_t, price)
        if remaining_after == 0 and completion_index is None:
            completion_index = t
        rows.append(
            ReplayRow(
                session_index=t,
                session_date=obs.session_date,
                volume_shares=obs.volume_shares,
                reference_price_kobo=price,
                allocated_shares=q_t,
                remaining_before=remaining,
                remaining_after=remaining_after,
                block_code=effective,
                advisories=advisories,
                participation=participation,
                capacity_used=decision.capacity_used,
                quality_flags=obs.quality_flags,
                scenario_tag=request.scenario_tag,
            )
        )
        if effective is not None:
            blocked_count += 1
        remaining = remaining_after

    # (10) post-loop aggregates
    residual = remaining
    allocated_total = request.order_shares - residual
    complete = residual == 0
    completion_index = completion_index if complete else None
    completion_date = (
        rows[completion_index - 1].session_date if completion_index is not None else None
    )

    arrival = resolve_arrival_benchmark(
        rows=tuple(rows),
        dataset=tripwire,
        start_index=start_index,
        basis=request.arrival_basis,
        convention=convention,
    )
    benchmark = arrival_benchmark_proceeds(allocated_total, arrival.price_kobo)
    slippage = slippage_kobo(proceeds, benchmark)
    cost = transaction_cost_kobo(proceeds, request.transaction_cost_bps)
    # Residual notional booking basis: the last replay row's reference price,
    # falling back to the arrival benchmark price when that price is withheld.
    last_price = rows[-1].reference_price_kobo if rows else None
    booking_price = last_price if last_price is not None else arrival.price_kobo
    residual_notional = residual_notional_kobo(residual, booking_price)

    dataset_id = dataset.manifest.dataset_id or compute_dataset_id(
        dataset.sessions, dataset.calendar_version
    )

    return ReplayResult.build(
        request_id=request.request_id,
        instrument_id=dataset.instrument_id,
        policy_id=policy.policy_id,
        policy_version=policy.version,
        ex_post=policy.ex_post,
        order_shares=request.order_shares,
        horizon_sessions=request.horizon_sessions,
        start_session_date=request.start_session_date,
        arrival=arrival,
        rows=tuple(rows),
        allocated_total=allocated_total,
        residual_shares=residual,
        completion_session_index=completion_index,
        completion_session_date=completion_date,
        complete=complete,
        simulated_proceeds_kobo=proceeds,
        arrival_benchmark_proceeds_kobo=benchmark,
        slippage_kobo=slippage,
        transaction_cost_kobo=cost,
        residual_notional_kobo=residual_notional,
        breach_session_count=breach_count,
        blocked_session_count=blocked_count,
        scenario_tag=request.scenario_tag,
        dataset_id=dataset_id,
        engine_version=ENGINE_VERSION,
        calendar_version=dataset.calendar_version,
    )


def replay_all(dataset: AnalyticalDataset, requests: Iterable[ReplayRequest]) -> tuple[ReplayResult, ...]:
    """Replay every request against the dataset, preserving order."""
    return tuple(replay(dataset, request) for request in requests)