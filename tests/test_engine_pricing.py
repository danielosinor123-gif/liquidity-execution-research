"""Engine pricing tests (phase gate 5, docs/contracts.md section 4).

Covers: reference-price conventions, all three arrival bases (ADR-2), slippage
vs the separately-reported transaction cost line (never folded),
ArrivalPriceUnavailable, ValuationGapError, and the rule that an incomplete
order always carries a non-null residual and residual notional.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction

import pytest

try:  # pytest puts tests/ on sys.path (prepend import mode)
    from conftest import (
        DEMO_INSTRUMENT_ID,
        controlled_dataset,
        demo_dataset,
        demo_request,
        make_dataset,
        make_record,
    )
except ImportError:  # pragma: no cover - namespace-package import fallback
    from tests.conftest import (
        DEMO_INSTRUMENT_ID,
        controlled_dataset,
        demo_dataset,
        demo_request,
        make_dataset,
        make_record,
    )

from liquidity.engine.models import (
    ArrivalBasis,
    PriceConvention,
    ReplayRequest,
    canonical_bytes,
    fraction_json,
)
from liquidity.engine.pricing import reference_price
from liquidity.engine.replay import replay
from liquidity.exact import round_half_up
from liquidity.policies import BlockCode, PolicyParams

# A hand-checkable dataset: three pre-start rows then a five-session replay
# window whose t=1 and t=2 are confirmed no-trade (HC halts there).
BASE_PRE_START = [(1_000_000, 1000), (2_000_000, 1010), (3_000_000, 1020)]
BASE_REPLAY = [(0, 1100), (0, 1200), (1_000_000, 1300), (1_000_000, 1400), (1_000_000, 1500)]
FIRST_REPLAY_DATE = date(2026, 1, 8)  # first weekday after the three pre-start rows
LAST_PRE_START_DATE = date(2026, 1, 7)

HC_DEFAULT_PARAMS = {"policy_id": "HC"}


def build_request(
    *,
    policy_id: str = "HC",
    order_shares: int = 8_000_000,
    horizon_sessions: int = 5,
    arrival_basis: ArrivalBasis = ArrivalBasis.LAST_PRE_START_SESSION,
    price_convention: PriceConvention = PriceConvention.CLOSE,
    transaction_cost_bps: Fraction | None = None,
    start_session_date: date = FIRST_REPLAY_DATE,
    policy_overrides: dict | None = None,
) -> ReplayRequest:
    params: dict[str, object] = {"policy_id": policy_id}
    params.update(policy_overrides or {})
    return ReplayRequest(
        instrument_id=DEMO_INSTRUMENT_ID,
        order_shares=order_shares,
        horizon_sessions=horizon_sessions,
        start_session_date=start_session_date,
        policy=PolicyParams(**params),
        price_convention=price_convention,
        arrival_basis=arrival_basis,
        transaction_cost_bps=transaction_cost_bps,
    )


# ---------------------------------------------------------------------------
# Reference price conventions
# ---------------------------------------------------------------------------


class TestReferencePrice:
    def test_close_convention_reads_close(self):
        record = make_record(session_date=date(2026, 1, 5), volume_shares=100, close_kobo=1200)
        assert reference_price(record, PriceConvention.CLOSE) == 1200

    def test_raw_close_convention_reads_raw_close(self):
        record = make_record(
            session_date=date(2026, 1, 5), volume_shares=100, close_kobo=1200, raw_close_kobo=999
        )
        assert reference_price(record, PriceConvention.RAW_CLOSE) == 999

    def test_missing_price_is_none_never_zero(self):
        record = make_record(session_date=date(2026, 1, 5), volume_shares=None, close_kobo=None)
        assert reference_price(record, PriceConvention.CLOSE) is None
        assert reference_price(record, PriceConvention.RAW_CLOSE) is None


# ---------------------------------------------------------------------------
# Arrival bases (ADR-2)
# ---------------------------------------------------------------------------


class TestArrivalBases:
    def test_last_pre_start_session(self):
        dataset, replay_dates, _ = controlled_dataset(BASE_PRE_START, BASE_REPLAY)
        result = replay(
            dataset,
            build_request(arrival_basis=ArrivalBasis.LAST_PRE_START_SESSION),
        )
        assert result.arrival.basis is ArrivalBasis.LAST_PRE_START_SESSION
        assert result.arrival.price_kobo == 1020
        assert result.arrival.session_date == LAST_PRE_START_DATE

    def test_first_replay_session(self):
        dataset, replay_dates, _ = controlled_dataset(BASE_PRE_START, BASE_REPLAY)
        result = replay(
            dataset,
            build_request(arrival_basis=ArrivalBasis.FIRST_REPLAY_SESSION),
        )
        assert result.arrival.basis is ArrivalBasis.FIRST_REPLAY_SESSION
        assert result.arrival.price_kobo == 1100  # P_1 of the replay window
        assert result.arrival.session_date == replay_dates[0]

    def test_preceding_first_allocation_follows_the_first_allocation(self):
        # HC halts at t=1 and t=2 (confirmed no-trade), so the first allocation
        # is t=3 and the contract-literal benchmark is P_{t-1} = P_2 = 1200.
        dataset, replay_dates, _ = controlled_dataset(BASE_PRE_START, BASE_REPLAY)
        result = replay(
            dataset,
            build_request(arrival_basis=ArrivalBasis.PRECEDING_FIRST_ALLOCATION),
        )
        assert result.arrival.basis is ArrivalBasis.PRECEDING_FIRST_ALLOCATION
        assert [r.allocated_shares for r in result.rows] == [0, 0, 200_000, 200_000, 200_000]
        assert result.allocated_total == 600_000
        assert result.arrival.price_kobo == 1200
        assert result.arrival.session_date == replay_dates[1]

    def test_preceding_first_allocation_at_first_session_uses_last_pre_start(self):
        # A window whose first replay session already allocates: the session
        # preceding the first allocation is the last pre-start session.
        dataset, _, _ = controlled_dataset(
            BASE_PRE_START, [(1_000_000, 1100), (1_000_000, 1200)]
        )
        request = build_request(
            order_shares=8_000_000,
            horizon_sessions=2,
            arrival_basis=ArrivalBasis.PRECEDING_FIRST_ALLOCATION,
        )
        result = replay(dataset, request)
        assert result.rows[0].allocated_shares == 200_000  # first allocation at t=1
        assert result.arrival.price_kobo == 1020
        assert result.arrival.session_date == LAST_PRE_START_DATE

    def test_first_replay_and_preceding_bases_disagree_when_first_allocation_is_late(self):
        dataset, _, _ = controlled_dataset(BASE_PRE_START, BASE_REPLAY)
        late = replay(
            dataset, build_request(arrival_basis=ArrivalBasis.PRECEDING_FIRST_ALLOCATION)
        )
        early = replay(dataset, build_request(arrival_basis=ArrivalBasis.FIRST_REPLAY_SESSION))
        assert late.arrival.price_kobo != early.arrival.price_kobo

    def test_enum_default_is_preceding_first_allocation(self):
        assert ArrivalBasis.PRECEDING_FIRST_ALLOCATION.value == "preceding_first_allocation"
        assert ReplayRequest.__dataclass_fields__["arrival_basis"].default is (
            ArrivalBasis.PRECEDING_FIRST_ALLOCATION
        )


# ---------------------------------------------------------------------------
# Slippage and costs stay separate
# ---------------------------------------------------------------------------


class TestSlippageAndCostsAreSeparate:
    def test_slippage_formula_and_separate_cost_line(self):
        dataset, _, _ = controlled_dataset(BASE_PRE_START, BASE_REPLAY)
        plain = replay(
            dataset,
            build_request(arrival_basis=ArrivalBasis.LAST_PRE_START_SESSION),
        )
        costed = replay(
            dataset,
            build_request(
                arrival_basis=ArrivalBasis.LAST_PRE_START_SESSION,
                transaction_cost_bps=Fraction(25, 1),
            ),
        )

        expected_proceeds = 200_000 * (1300 + 1400 + 1500)
        expected_benchmark = 600_000 * 1020
        assert plain.simulated_proceeds_kobo == expected_proceeds
        assert plain.arrival_benchmark_proceeds_kobo == expected_benchmark
        assert plain.slippage_kobo == expected_proceeds - expected_benchmark
        assert plain.transaction_cost_kobo == 0

        # The cost line is a separate field: it never moves slippage.
        assert costed.slippage_kobo == plain.slippage_kobo
        assert costed.transaction_cost_kobo == round_half_up(
            Fraction(expected_proceeds * 25, 10_000)
        )
        assert costed.transaction_cost_kobo > 0
        assert costed.slippage_kobo != costed.transaction_cost_kobo

    def test_demo_result_slippage_equals_proceeds_minus_benchmark(self):
        result = replay(demo_dataset(), demo_request("HC"))
        assert result.transaction_cost_kobo == 0  # no cost line configured
        assert result.slippage_kobo == (
            result.simulated_proceeds_kobo - result.arrival_benchmark_proceeds_kobo
        )
        # The two lines are distinct fields; neither contains the other.
        canonical = result.canonical_dict()
        assert canonical["transaction_cost_kobo"] != canonical["slippage_kobo"]

    def test_cost_line_does_not_move_simulated_proceeds(self):
        plain = replay(demo_dataset(), demo_request("AT"))
        costed = replay(
            demo_dataset(),
            demo_request("AT", transaction_cost_bps=Fraction(15, 1)),
        )
        assert plain.simulated_proceeds_kobo == costed.simulated_proceeds_kobo
        assert plain.allocated_total == costed.allocated_total
        assert costed.transaction_cost_kobo > 0
        assert costed.slippage_kobo == plain.slippage_kobo

    def test_canonical_bytes_are_deterministic_and_json_safe(self):
        result = replay(demo_dataset(), demo_request("AT"))
        assert canonical_bytes(result.canonical_dict()) == canonical_bytes(result.canonical_dict())
        assert result.result_id.startswith("res:")
        for row in result.rows:
            assert row.participation is None or "num" in fraction_json(row.participation)


# ---------------------------------------------------------------------------
# Hard failures
# ---------------------------------------------------------------------------


class TestHardFailures:
    def test_missing_arrival_price_raises(self):
        # LAST_PRE_START_SESSION requested for a window that starts at the very
        # first dataset session: there is no session to anchor to. EW is used
        # because its setup needs no pre-start data, so this scenario isolates
        # the anchor failure from any policy-capability failure.
        dataset, replay_dates, _ = controlled_dataset([], [(1_000_000, 1100), (1_000_000, 1200)])
        request = build_request(
            policy_id="EW",
            order_shares=1_000_000,
            horizon_sessions=2,
            arrival_basis=ArrivalBasis.LAST_PRE_START_SESSION,
            start_session_date=replay_dates[0],
        )
        with pytest.raises(Exception) as excinfo:
            replay(dataset, request)
        assert excinfo.type.__name__ == "ArrivalPriceUnavailable"

    def test_withheld_arrival_price_raises(self):
        # The first replay session is a confirmed no-trade with a withheld
        # price: nothing allocates there, but the FIRST_REPLAY_SESSION
        # benchmark is still missing that price.
        dataset, replay_dates, _ = controlled_dataset(
            BASE_PRE_START, [(0, None), (1_000_000, 1200), (1_000_000, 1300)]
        )
        request = build_request(
            order_shares=8_000_000,
            horizon_sessions=3,
            arrival_basis=ArrivalBasis.FIRST_REPLAY_SESSION,
            start_session_date=replay_dates[0],
        )
        with pytest.raises(Exception) as excinfo:
            replay(dataset, request)
        assert excinfo.type.__name__ == "ArrivalPriceUnavailable"

    def test_missing_row_before_first_allocation_raises(self):
        # t=1 is a missing row (no price either); the first allocation happens
        # at t=2, so PRECEDING_FIRST_ALLOCATION resolves to a withheld price.
        dataset, replay_dates, _ = controlled_dataset(
            BASE_PRE_START, [(None, None), (1_000_000, 1200), (1_000_000, 1300)]
        )
        request = build_request(
            order_shares=8_000_000,
            horizon_sessions=3,
            arrival_basis=ArrivalBasis.PRECEDING_FIRST_ALLOCATION,
            start_session_date=replay_dates[0],
        )
        with pytest.raises(Exception) as excinfo:
            replay(dataset, request)
        assert excinfo.type.__name__ == "ArrivalPriceUnavailable"

    def test_positive_allocation_without_price_raises_valuation_gap(self):
        # Volume is positive and the row is not flagged missing, but the
        # reference price is withheld: the allocation cannot be valued.
        dataset, replay_dates, _ = controlled_dataset(
            BASE_PRE_START, [(1_000_000, None), (1_000_000, 1300)]
        )
        request = build_request(
            order_shares=8_000_000,
            horizon_sessions=2,
            arrival_basis=ArrivalBasis.LAST_PRE_START_SESSION,
            start_session_date=replay_dates[0],
        )
        with pytest.raises(Exception) as excinfo:
            replay(dataset, request)
        assert excinfo.type.__name__ == "ValuationGapError"

    def test_raw_close_convention_raises_when_raw_price_withheld(self):
        dataset, replay_dates, _ = controlled_dataset(BASE_PRE_START, [(1_000_000, 1300)])
        last = dataset.sessions[-1]
        repaired = list(dataset.sessions)
        repaired[-1] = make_record(
            session_date=last.session_date,
            volume_shares=1_000_000,
            close_kobo=1300,
            raw_close_kobo=None,
        )
        dataset = make_dataset(repaired)
        request = build_request(
            order_shares=8_000_000,
            horizon_sessions=1,
            arrival_basis=ArrivalBasis.LAST_PRE_START_SESSION,
            price_convention=PriceConvention.RAW_CLOSE,
            start_session_date=replay_dates[0],
        )
        with pytest.raises(Exception) as excinfo:
            replay(dataset, request)
        assert excinfo.type.__name__ == "ValuationGapError"


# ---------------------------------------------------------------------------
# Residual discipline
# ---------------------------------------------------------------------------


class TestResidualAlwaysPopulated:
    def test_incomplete_order_carries_residual_and_notional(self):
        result = replay(demo_dataset(), demo_request("HC"))
        assert result.complete is False
        assert result.residual_shares > 0
        assert result.residual_notional_kobo > 0
        assert (
            result.residual_notional_kobo
            == result.residual_shares * result.rows[-1].reference_price_kobo
        )
        assert result.completion_session_index is None
        assert result.completion_session_date is None

    def test_complete_order_has_zero_residual(self):
        dataset, replay_dates, _ = controlled_dataset(
            [(2_000_000, 1200)], [(2_000_000, 1300), (2_000_000, 1400)]
        )
        request = build_request(
            order_shares=100_000,
            horizon_sessions=2,
            arrival_basis=ArrivalBasis.LAST_PRE_START_SESSION,
            start_session_date=replay_dates[0],
        )
        result = replay(dataset, request)
        assert result.complete is True
        assert result.residual_shares == 0
        assert result.residual_notional_kobo == 0
        assert result.completion_session_index == 1
        assert result.completion_session_date == replay_dates[0]

    def test_all_four_demo_policies_are_incomplete(self):
        # ADR-4: no policy completes in the demo, and every result carries the
        # residual alongside any performance figure.
        for policy_id in ("EW", "HC", "AT", "RV"):
            result = replay(demo_dataset(), demo_request(policy_id))
            assert result.complete is False, policy_id
            assert result.residual_shares > 0, policy_id
            assert result.residual_notional_kobo > 0, policy_id
            assert result.allocated_total + result.residual_shares == result.order_shares

    def test_blocked_rows_never_value_a_residual_at_zero(self):
        result = replay(demo_dataset(), demo_request("HC"))
        zero_rows = [r for r in result.rows if r.block_code == BlockCode.CONFIRMED_NO_TRADE]
        assert zero_rows, "the demo has a confirmed no-trade run"
        for row in zero_rows:
            assert row.allocated_shares == 0
            assert row.participation is None