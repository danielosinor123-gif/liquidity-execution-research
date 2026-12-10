"""Test gate 11 — golden values (docs/blueprint-phase2.md step 10).

The frozen outcomes in tests/golden/demo_outcomes.json were hand-reviewed when
they were frozen (see scripts/freeze_golden.py). This test re-derives them from
the same facade and fails loudly on any drift, so a silent change to the engine,
the generator, or a policy cannot move a conclusion without a review.

The EW and HC allocations match an independent re-implementation of the frozen
formulas performed during architecture review (7,733,334 / 266,666 and
7,169,225), which is why those two values were accepted for freezing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from liquidity import pipeline
from liquidity.report.canonical import canonical_sha256

GOLDEN_PATH = Path(__file__).resolve().parent / "golden" / "demo_outcomes.json"


@pytest.fixture(scope="module")
def golden() -> dict:
    if not GOLDEN_PATH.exists():
        pytest.skip("golden file not frozen yet; run scripts/freeze_golden.py first")
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def outcome():
    return pipeline.run_demo(with_figures=False)


def test_dataset_id_matches_the_frozen_run(outcome, golden):
    assert outcome.build.dataset_id == golden["dataset_id"]


def test_each_policy_matches_its_frozen_outcome(outcome, golden):
    frozen = {record["policy_id"]: record for record in golden["policies"]}
    for result in outcome.results:
        record = frozen[result.policy_id]
        assert result.allocated_total == record["allocated_total"], (
            f"{result.policy_id} allocated drifted from the frozen value"
        )
        assert result.residual_shares == record["residual_shares"]
        assert result.complete == record["complete"]
        assert canonical_sha256(result) == record["canonical_sha256"]


def test_no_policy_completes_the_demo_order(outcome, golden):
    """ADR-4: all four policies are incomplete on the demo dataset, and the
    residual is always displayed."""
    assert golden["order_shares"] == pipeline.DEFAULT_ORDER_SHARES
    for result in outcome.results:
        assert result.complete is False
        assert result.residual_shares > 0
        assert result.residual_notional_kobo > 0


def test_reference_proceeds_are_separated_from_transaction_costs(outcome):
    for result in outcome.results:
        assert result.transaction_cost_kobo == 0
        assert result.slippage_kobo == result.simulated_proceeds_kobo - (
            result.arrival_benchmark_proceeds_kobo
        )


def test_blocked_sessions_carry_no_participation_claim(outcome):
    for result in outcome.results:
        for row in result.rows:
            if row.block_code is not None:
                assert row.participation is None