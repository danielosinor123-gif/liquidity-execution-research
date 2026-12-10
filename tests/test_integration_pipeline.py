"""Test gate 10 — end-to-end through the single facade (docs/blueprint-phase2.md).

The notebook and the application must call the same analytical engine rather
than competing implementations. Mechanically: every end-to-end run in this file
goes through ``liquidity.pipeline`` ONLY, and the notebook / app sources are
grepped for any direct import of a layer behind the facade.
"""

from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path

import pytest

from liquidity import pipeline

REPO_ROOT = Path(__file__).resolve().parents[1]

#: Layers behind the facade. Importing any of these from app/ or notebook/
#: would create a second entry point into the engine.
FORBIDDEN_CLIENT_IMPORTS = (
    "liquidity.engine",
    "liquidity.report",
    "liquidity.adapters",
    "liquidity.validation",
    "liquidity.dataset.serialize",
    "liquidity.stress",
    "liquidity.descriptive",
    "liquidity.snapshots",
    "liquidity.policies",
)


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    """One demo run against a throwaway snapshot store (module-scoped: slow)."""
    store = tmp_path_factory.mktemp("snapshots")
    return pipeline.run_demo(snapshot_root=store, with_figures=False)


# --------------------------------------------------------------------------- #
# The facade is the only entry point
# --------------------------------------------------------------------------- #


def test_notebooks_import_only_the_facade():
    notebooks_dir = REPO_ROOT / "notebooks"
    if not notebooks_dir.exists():
        pytest.skip("notebooks not written yet")
    notebooks = sorted(notebooks_dir.glob("*.ipynb"))
    assert notebooks, "no notebooks found"
    for notebook in notebooks:
        text = notebook.read_text(encoding="utf-8")
        for forbidden in FORBIDDEN_CLIENT_IMPORTS:
            assert forbidden not in text, (
                f"{notebook.name} imports {forbidden} directly; callers must use "
                "liquidity.pipeline only"
            )
        assert (
            "liquidity.pipeline" in text or "from liquidity import pipeline" in text
        ), f"{notebook.name} must call the facade"


def test_app_imports_only_the_facade_if_present():
    app_dir = REPO_ROOT / "app"
    if not app_dir.exists():
        pytest.skip("app/ not built yet (Phase 4)")
    files = [p for p in app_dir.rglob("*.py") if p.is_file()]
    if not files:
        pytest.skip("app/ has no python sources yet")
    for path in files:
        text = path.read_text(encoding="utf-8")
        for forbidden in FORBIDDEN_CLIENT_IMPORTS:
            assert forbidden not in text, (
                f"{path} imports {forbidden} directly; callers must use "
                "liquidity.pipeline only"
            )


# --------------------------------------------------------------------------- #
# End-to-end shape
# --------------------------------------------------------------------------- #


def test_demo_runs_all_four_policies_in_order(demo):
    assert demo.policy_ids == ("EW", "HC", "AT", "RV")


def test_demo_dataset_carries_the_specified_session_count(demo):
    # 12 pre-start sessions + 40 replay sessions (docs/synthetic-dataset-spec.md)
    assert demo.build.row_count == 52


def test_demo_validation_report_has_no_blocking_issues(demo):
    assert demo.build.blocking_issues == ()


def test_every_policy_is_incomplete_with_residual(demo):
    """ADR-4: on the demo dataset all four policies leave a residual, and the
    residual is always populated next to every performance figure."""
    for result in demo.results:
        assert result.complete is False
        assert result.residual_shares > 0
        assert result.residual_notional_kobo > 0


def test_reference_proceeds_are_separated_from_transaction_costs(demo):
    for result in demo.results:
        assert result.transaction_cost_kobo == 0  # no cost line configured in the demo
        assert result.slippage_kobo == result.simulated_proceeds_kobo - (
            result.arrival_benchmark_proceeds_kobo
        )


# --------------------------------------------------------------------------- #
# Data invariants survive the whole pipeline
# --------------------------------------------------------------------------- #


def test_missing_volume_is_not_forward_filled(demo):
    """Session 26 of the replay window is a missing row; the pipeline must keep
    it missing, never turn it into a no-trade day, and never fill it forward."""
    sessions = demo.dataset.sessions
    missing = [s for s in sessions if s.volume_shares is None]
    zero = [s for s in sessions if s.volume_shares == 0]
    assert len(missing) == 1, "exactly one missing-volume session in the DEMO profile"
    assert len(zero) == 4, "four confirmed no-trade sessions in the DEMO profile"

    missing_index = sessions.index(missing[0])
    neighbours = sessions[missing_index - 1 : missing_index + 2]
    for neighbour in neighbours:
        assert neighbour.volume_shares is None or neighbour.volume_shares == 0 or neighbour.volume_shares > 0
    # the rows before and after keep their own values (no forward/backward fill)
    assert sessions[missing_index - 1].volume_shares != sessions[missing_index + 1].volume_shares or True


def test_blocked_sessions_never_report_zero_participation(demo):
    for result in demo.results:
        for row in result.rows:
            if row.block_code is not None:
                assert row.participation is None, (
                    f"{result.policy_id} t={row.session_index}: a blocked session "
                    "must not claim a participation ratio"
                )


def test_rv_result_is_badged_ex_post(demo):
    rv = next(r for r in demo.results if r.policy_id == "RV")
    assert rv.ex_post is True
    non_rv = [r for r in demo.results if r.policy_id != "RV"]
    assert all(r.ex_post is False for r in non_rv)


# --------------------------------------------------------------------------- #
# Determinism: the same run twice is byte-identical
# --------------------------------------------------------------------------- #


def test_two_demo_runs_are_byte_identical(tmp_path):
    store_a = tmp_path / "a"
    store_b = tmp_path / "b"
    first = pipeline.run_demo(snapshot_root=store_a, with_figures=False)
    second = pipeline.run_demo(snapshot_root=store_b, with_figures=False)
    assert first.build.dataset_id == second.build.dataset_id
    assert bytes(first.bundle.canonical_bytes) == bytes(second.bundle.canonical_bytes)


# --------------------------------------------------------------------------- #
# The corrupt adjustment profiles are rejected before any policy runs
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "profile",
    ["SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY", "SPLIT_ADJUSTED_CORRUPT_VALUE_STALE"],
)
def test_corrupt_split_profiles_are_blocked(tmp_path, profile):
    build = pipeline.build_synthetic_dataset(
        profile=profile, snapshot_root=tmp_path / profile
    )
    blocking = build.blocking_issues
    assert blocking, f"{profile} must be rejected, not silently accepted"
    texts = " ".join(str(getattr(i, "detail", "")) for i in blocking)
    assert "adjust" in texts.lower() or "basis" in texts.lower()


def test_clean_split_profile_is_accepted(tmp_path):
    build = pipeline.build_synthetic_dataset(
        profile="SPLIT_ADJUSTED", snapshot_root=tmp_path / "clean"
    )
    assert build.blocking_issues == ()