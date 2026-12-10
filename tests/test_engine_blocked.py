"""Engine blocked-state tests (phase gate 5, docs/contracts.md section 4).

The 3x3 matrix {missing_row, zero_volume, suspended_session} x {HC, AT, RV}
must always give ``q_t = 0``, the correct ``BlockCode``, ``participation is
None`` (never 0), and no silent fallback. EW is the only policy that keeps
proposing into a confirmed-zero session, and its unsupported proposals must be
breach-flagged. ADR-1: a blocked session's allocation is forfeited, never
rolled forward.
"""

from __future__ import annotations

import pytest

try:  # pytest puts tests/ on sys.path (prepend import mode)
    from conftest import (
        DEMO_HORIZON_SESSIONS,
        DEMO_ORDER_SHARES,
        DEMO_START_DATE,
        controlled_dataset,
        demo_dataset,
        demo_request,
    )
except ImportError:  # pragma: no cover - namespace-package import fallback
    from tests.conftest import (
        DEMO_HORIZON_SESSIONS,
        DEMO_ORDER_SHARES,
        DEMO_START_DATE,
        controlled_dataset,
        demo_dataset,
        demo_request,
    )

from liquidity.engine.models import ArrivalBasis, PriceConvention, ReplayRequest
from liquidity.engine.replay import replay
from liquidity.policies import BlockCode, PolicyParams

#: Replay rows t=1..5; the defect lands on t=3 (position 2 in the window).
PRE_START = [(1_000_000, 1200), (2_000_000, 1200), (2_000_000, 1200)]
REPLAY_5 = [(2_000_000, 1200), (2_000_000, 1210), (2_000_000, 1220), (2_000_000, 1230), (2_000_000, 1240)]

MISSING_ROW: dict[int, tuple[str, ...]] = {5: ("missing_row",)}
ZERO_VOLUME: dict[int, tuple[str, ...]] = {5: ("ok", "zero_volume")}
SUSPENDED: dict[int, tuple[str, ...]] = {5: ("ok", "suspended_session")}


def defect_dataset(defect: str) -> tuple:
    pre_start = list(PRE_START)
    replay_rows = list(REPLAY_5)
    flags: dict[int, tuple[str, ...]] = {}
    if defect == "missing_row":
        flags = {5: ("missing_row",)}
        replay_rows[2] = (None, None)
    elif defect == "zero_volume":
        flags = {5: ("ok", "zero_volume")}
        replay_rows[2] = (0, 1220)
    elif defect == "suspended_session":
        flags = {5: ("ok", "suspended_session")}
    else:  # pragma: no cover - the matrix is closed
        raise ValueError(defect)
    dataset, replay_dates, _ = controlled_dataset(pre_start, replay_rows, flags=flags)
    return dataset, replay_dates


def request_for(policy_id: str, *, horizon: int = 5, start=None, policy_overrides: dict | None = None) -> ReplayRequest:
    return ReplayRequest(
        instrument_id="SYN-NGX-DEMO-001",
        order_shares=DEMO_ORDER_SHARES,
        horizon_sessions=horizon,
        start_session_date=start or DEMO_START_DATE,
        policy=PolicyParams(policy_id=policy_id, **(policy_overrides or {})),
        price_convention=PriceConvention.CLOSE,
        arrival_basis=ArrivalBasis.LAST_PRE_START_SESSION,
    )


def defect_row(result) -> object:
    return result.rows[2]  # replay session t=3


# ---------------------------------------------------------------------------
# The 3x3 matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("policy_id", ["HC", "AT", "RV"])
@pytest.mark.parametrize(
    ("defect", "expected_block"),
    [
        ("missing_row", BlockCode.MISSING_VOLUME),
        ("zero_volume", BlockCode.CONFIRMED_NO_TRADE),
        ("suspended_session", BlockCode.SUSPENDED),
    ],
)
def test_blocked_matrix(policy_id: str, defect: str, expected_block: BlockCode) -> None:
    dataset, replay_dates = defect_dataset(defect)
    result = replay(dataset, request_for(policy_id, start=replay_dates[0]))
    row = defect_row(result)

    assert row.block_code is expected_block
    assert row.allocated_shares == 0  # no silent fallback to a proposal
    assert row.participation is None  # absence of support is never 0 participation
    assert result.blocked_session_count >= 1
    # Every row still satisfies the universal 0 <= q_t <= r_t rule.
    for r in result.rows:
        assert 0 <= r.allocated_shares <= r.remaining_before
        assert r.remaining_after == r.remaining_before - r.allocated_shares
    # A blocked session never contributes proceeds.
    assert result.simulated_proceeds_kobo == sum(
        r.allocated_shares * r.reference_price_kobo for r in result.rows if r.reference_price_kobo is not None
    )


def test_missing_row_is_not_a_no_trade_day() -> None:
    """A missing row is a different fact from a confirmed no-trade session."""
    dataset, replay_dates = defect_dataset("missing_row")
    missing = replay(dataset, request_for("HC", start=replay_dates[0]))
    zero = replay(dataset, request_for("HC", start=replay_dates[0]))
    assert defect_row(missing).block_code is BlockCode.MISSING_VOLUME
    assert defect_row(zero).block_code is BlockCode.MISSING_VOLUME

    dataset, replay_dates = defect_dataset("zero_volume")
    result = replay(dataset, request_for("HC", start=replay_dates[0]))
    assert defect_row(result).block_code is BlockCode.CONFIRMED_NO_TRADE
    assert defect_row(result).volume_shares == 0


def test_no_silent_fallback_capacity_is_visible_but_unused() -> None:
    dataset, replay_dates = defect_dataset("zero_volume")
    result = replay(dataset, request_for("HC", start=replay_dates[0]))
    row = defect_row(result)
    # HC still reports the capacity it would have used; it simply does not use it.
    assert row.capacity_used == 200_000
    assert row.allocated_shares == 0


def test_at_insufficient_history_blocks_without_falling_back() -> None:
    dataset, replay_dates = defect_dataset("suspended_session")
    result = replay(
        dataset,
        request_for("AT", start=replay_dates[0], policy_overrides={"min_prior": 4}),
    )
    # AT sees only replay-window history (the pre-start buffer is invisible to
    # it), so t=1..4 have fewer than 4 prior data sessions: no allocation, no
    # fallback. The suspended_session defect lands on replay t=3, where the
    # engine-level fact (blocked:suspended) outranks the policy's
    # insufficient-history reason -- both block, both allocate nothing.
    for row in (result.rows[0], result.rows[1], result.rows[3]):
        assert row.block_code is BlockCode.INSUFFICIENT_HISTORY
        assert row.allocated_shares == 0
        assert row.participation is None
    suspended_row = result.rows[2]
    assert suspended_row.block_code is BlockCode.SUSPENDED
    assert suspended_row.allocated_shares == 0
    assert suspended_row.participation is None


# ---------------------------------------------------------------------------
# EW: the only policy proposing into a confirmed-zero session
# ---------------------------------------------------------------------------


def test_ew_keeps_proposing_into_zero_volume_and_is_breach_flagged() -> None:
    dataset, replay_dates = defect_dataset("zero_volume")
    result = replay(dataset, request_for("EW", start=replay_dates[0]))
    row = defect_row(result)

    assert row.block_code is None  # EW does not halt on confirmed no-trade
    assert row.allocated_shares > 0  # it keeps proposing
    assert "participation_breach" in row.advisories  # and it is flagged
    assert row.participation is None  # V_t == 0 -> participation is None, never 0
    assert result.breach_session_count >= 1


def test_ew_is_blocked_on_missing_volume_like_everyone_else() -> None:
    dataset, replay_dates = defect_dataset("missing_row")
    result = replay(dataset, request_for("EW", start=replay_dates[0]))
    row = defect_row(result)
    assert row.block_code is BlockCode.MISSING_VOLUME
    assert row.allocated_shares == 0
    assert row.participation is None


def test_ew_is_blocked_on_suspended_sessions() -> None:
    dataset, replay_dates = defect_dataset("suspended_session")
    result = replay(dataset, request_for("EW", start=replay_dates[0]))
    row = defect_row(result)
    assert row.block_code is BlockCode.SUSPENDED
    assert row.allocated_shares == 0
    assert row.participation is None


def test_hard_block_on_breach_zeroes_the_proposal() -> None:
    dataset, replay_dates = defect_dataset("zero_volume")
    result = replay(
        dataset,
        request_for(
            "EW", start=replay_dates[0], policy_overrides={"hard_block_on_breach": True}
        ),
    )
    row = defect_row(result)
    assert row.block_code is BlockCode.PARTICIPATION_BREACH
    assert row.allocated_shares == 0
    assert "participation_breach" in row.advisories
    assert result.breach_session_count >= 1
    assert row.participation is None


# ---------------------------------------------------------------------------
# ADR-1: forfeiture is literal, never rolled forward
# ---------------------------------------------------------------------------


def test_ew_forfeits_the_blocked_allocation_and_is_incomplete() -> None:
    """ADR-1 verified effect on the demo dataset: 7,733,334 of 8,000,000."""
    result = replay(demo_dataset(), demo_request("EW"))
    assert result.allocated_total == 7_733_334
    assert result.residual_shares == 266_666
    assert result.complete is False
    assert result.completion_session_index is None
    # The forfeited session is the missing session t=26 (all policies block).
    missing_row = result.rows[25]
    assert missing_row.volume_shares is None
    assert missing_row.block_code is BlockCode.MISSING_VOLUME
    assert missing_row.allocated_shares == 0
    # EW still proposed through the confirmed no-trade run (t=21..24), breach-flagged.
    for row in result.rows[20:24]:
        assert row.volume_shares == 0
        assert row.block_code is None
        assert row.allocated_shares > 0
        assert "participation_breach" in row.advisories
    # One forfeited schedule session exactly explains the residual.
    from liquidity.policies import build_equal_share_schedule

    schedule = build_equal_share_schedule(DEMO_ORDER_SHARES, 30)
    assert result.residual_shares == schedule[25]


def test_adr3_spike_is_invisible_to_at() -> None:
    """AT's W=5 median collapses to 0 as the no-trade run enters the window."""
    result = replay(demo_dataset(), demo_request("AT"))
    after_run = result.rows[26:28]  # t=27, t=28: window contains the zeros + spike
    assert after_run[0].capacity_used == 0  # the 6.0M spike changes nothing
    assert after_run[0].block_code is None  # capacity 0 is not a block
    assert after_run[0].allocated_shares == 0


def test_hc_holds_flat_through_the_no_trade_run() -> None:
    """ADR-7 beat 4: HC allocates a fixed capacity and is blocked on zeros."""
    result = replay(demo_dataset(), demo_request("HC"))
    for row in result.rows[20:24]:  # t=21..24
        assert row.block_code is BlockCode.CONFIRMED_NO_TRADE
        assert row.allocated_shares == 0
        assert row.capacity_used > 0


def test_rv_never_breaches_its_own_participation_cap() -> None:
    result = replay(demo_dataset(), demo_request("RV"))
    assert result.breach_session_count == 0
    for row in result.rows:
        if row.participation is not None:
            assert row.participation <= 1 / 10


def test_all_demo_rows_carry_the_request_scenario_tag() -> None:
    result = replay(demo_dataset(), demo_request("HC", scenario_tag="stress"))
    assert result.scenario_tag == "stress"
    assert all(row.scenario_tag == "stress" for row in result.rows)
    assert len(result.rows) == DEMO_HORIZON_SESSIONS