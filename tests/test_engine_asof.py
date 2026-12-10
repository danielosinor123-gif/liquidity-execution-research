"""THE AS-OF LEAKAGE TEST — the phase's definition of done (gate 6, ADR-8).

Property under test (docs/contracts.md section 5): the decision for session
``t`` may inspect only sessions ``1..t-1`` (and, for the engine's own pricing,
session ``t`` itself). Randomizing every field of every session *after* ``t``
must leave the prefix of the replay byte-identical.

Three complementary proofs are run here:

1. ``test_asof_no_leak_<policy>`` — Hypothesis, >= 100 examples, one test per
   policy (EW, HC, AT and RV): after session ``t`` every mutable field of every
   later session (volume incl. None/0, prices, flags, dates, ids) is rewritten
   by ``tests/mutators.py``, and ``canonical_bytes(rows[:t])`` plus the
   allocation vector ``q_1..q_t`` must be byte-identical to the unmodified run.
   RV is ex-post (its decisions may only change from ``t`` onward), and the
   same prefix property holds for it.
2. ``test_asof_guard_reveal_records_exactly_one_through_T`` — the guard records
   exactly ``[1..T]`` with no repeat and no skip.
3. ``test_leak_tripwire`` — a dataset wrapped in ``LeakTripwire`` (which raises
   ``AsOfViolation`` on any access at index >= t) raises nothing.
"""

from __future__ import annotations

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

try:  # pytest puts tests/ on sys.path (prepend import mode)
    from conftest import (
        DEMO_HORIZON_SESSIONS,
        DEMO_START_DATE,
        controlled_dataset,
        dataset_randomizer,
        demo_dataset,
        demo_request,
        demo_start_index,
        make_dataset,
        make_record,
    )
except ImportError:  # pragma: no cover - namespace-package import fallback
    from tests.conftest import (
        DEMO_HORIZON_SESSIONS,
        DEMO_START_DATE,
        controlled_dataset,
        dataset_randomizer,
        demo_dataset,
        demo_request,
        demo_start_index,
        make_dataset,
        make_record,
    )

from liquidity.engine.asof import AsOfGuard, AsOfViolation, LeakTripwire, observation_from_record
from liquidity.engine.models import ArrivalBasis, ReplayRequest, canonical_bytes
from liquidity.engine.replay import replay
from liquidity.policies import PolicyParams
from liquidity.dataset.models import SessionRecord

# Deadline disabled per instructions: pyproject's [tool.hypothesis] is untouched.
COMMON_SETTINGS = settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)

ALL_ARRIVAL_BASES = (
    ArrivalBasis.PRECEDING_FIRST_ALLOCATION,
    ArrivalBasis.FIRST_REPLAY_SESSION,
    ArrivalBasis.LAST_PRE_START_SESSION,
)


def rows_bytes(rows) -> bytes:
    """Canonical bytes of a prefix of replay rows (no floats, sorted keys)."""
    return canonical_bytes([row.canonical_dict() for row in rows])


def assert_prefix_untouched(baseline, mutated, t: int) -> None:
    """rows[:t] and q_1..q_t must be byte-identical between two runs."""
    assert len(mutated.rows) == len(baseline.rows), "the mutation must not change the horizon"
    assert rows_bytes(mutated.rows[:t]) == rows_bytes(baseline.rows[:t]), (
        f"as-of leak: replay rows 1..{t} changed when sessions after {t} were randomized"
    )
    q_baseline = [r.allocated_shares for r in baseline.rows[:t]]
    q_mutated = [r.allocated_shares for r in mutated.rows[:t]]
    assert q_mutated == q_baseline, (
        f"as-of leak: allocation vector q_1..q_{t} changed: {q_baseline} -> {q_mutated}"
    )


def _mutated_dataset(dataset, position: int, rng):
    """The same dataset with every field of sessions at ``position``.. rewritten."""
    return dataset_randomizer(dataset, position, rng)


# ---------------------------------------------------------------------------
# 1. The property, separately per policy
# ---------------------------------------------------------------------------


@given(
    t=st.integers(min_value=1, max_value=DEMO_HORIZON_SESSIONS),
    basis=st.sampled_from(ALL_ARRIVAL_BASES),
    rng=st.randoms(),
)
@COMMON_SETTINGS
def test_asof_no_leak_ew(t: int, basis: ArrivalBasis, rng) -> None:
    """Equal-share: a fixed pre-start schedule; no session may influence the prefix."""
    dataset = demo_dataset()
    request = demo_request("EW", arrival_basis=basis)
    baseline = replay(dataset, request)
    mutated = replay(_mutated_dataset(dataset, demo_start_index(dataset) + t, rng), request)
    assert_prefix_untouched(baseline, mutated, t)


@given(
    t=st.integers(min_value=1, max_value=DEMO_HORIZON_SESSIONS),
    basis=st.sampled_from(ALL_ARRIVAL_BASES),
    rng=st.randoms(),
)
@COMMON_SETTINGS
def test_asof_no_leak_hc(t: int, basis: ArrivalBasis, rng) -> None:
    """Historical capacity: fixed pre-start capacity; blind to the replay window."""
    dataset = demo_dataset()
    request = demo_request("HC", arrival_basis=basis)
    baseline = replay(dataset, request)
    mutated = replay(_mutated_dataset(dataset, demo_start_index(dataset) + t, rng), request)
    assert_prefix_untouched(baseline, mutated, t)


@given(
    t=st.integers(min_value=1, max_value=DEMO_HORIZON_SESSIONS),
    basis=st.sampled_from(ALL_ARRIVAL_BASES),
    rng=st.randoms(),
)
@COMMON_SETTINGS
def test_asof_no_leak_at(t: int, basis: ArrivalBasis, rng) -> None:
    """Adaptive trailing: only sessions t-W..t-1 may ever matter (ADR-3)."""
    dataset = demo_dataset()
    request = demo_request("AT", arrival_basis=basis)
    baseline = replay(dataset, request)
    mutated = replay(_mutated_dataset(dataset, demo_start_index(dataset) + t, rng), request)
    assert_prefix_untouched(baseline, mutated, t)


@given(
    t=st.integers(min_value=1, max_value=DEMO_HORIZON_SESSIONS),
    basis=st.sampled_from(ALL_ARRIVAL_BASES),
    rng=st.randoms(),
)
@COMMON_SETTINGS
def test_asof_no_leak_rv(t: int, basis: ArrivalBasis, rng) -> None:
    """Realized volume is EX-POST: its decision uses the final V_t, so it reads
    session t itself but nothing after it. Its decisions may only change from
    t onward; the prefix property is asserted here as well."""
    dataset = demo_dataset()
    request = demo_request("RV", arrival_basis=basis)
    baseline = replay(dataset, request)
    mutated = replay(_mutated_dataset(dataset, demo_start_index(dataset) + t, rng), request)
    assert_prefix_untouched(baseline, mutated, t)


# ---------------------------------------------------------------------------
# 2. The guard records exactly [1..T]
# ---------------------------------------------------------------------------


def test_asof_guard_reveal_records_exactly_one_through_T() -> None:
    dataset = demo_dataset()
    start = demo_start_index(dataset)
    records = tuple(dataset.sessions[start : start + DEMO_HORIZON_SESSIONS])
    guard = AsOfGuard(records)

    assert guard.total == DEMO_HORIZON_SESSIONS
    assert guard.revealed == ()
    for t in range(1, DEMO_HORIZON_SESSIONS + 1):
        observation = guard.reveal(t)
        assert observation.session_index == t
        assert observation.session_date == records[t - 1].session_date
    assert guard.revealed == tuple(range(1, DEMO_HORIZON_SESSIONS + 1))

    # No repeat, no skip, no out-of-range reveal.
    with pytest.raises(AsOfViolation):
        guard.reveal(1)  # repeat
    with pytest.raises(AsOfViolation):
        guard.reveal(3)  # skip
    with pytest.raises(AsOfViolation):
        guard.reveal(DEMO_HORIZON_SESSIONS + 1)  # beyond T
    with pytest.raises(AsOfViolation):
        guard.reveal(0)  # below the namespace


def test_asof_guard_prefix_is_strictly_pre_session() -> None:
    dataset = demo_dataset()
    start = demo_start_index(dataset)
    guard = AsOfGuard(dataset, start=start, count=DEMO_HORIZON_SESSIONS)

    assert guard.prefix(0) == ()
    guard.reveal(1)
    assert len(guard.prefix(0)) == 0
    assert guard.prefix(1)[0].session_index == 1
    # The prefix hands over replay sessions, never pre-start sessions.
    assert guard.prefix(1)[0].session_date == DEMO_START_DATE

    with pytest.raises(AsOfViolation):
        guard.prefix(2)  # session 2 has not been revealed yet

    guard.reveal(2)
    guard.reveal(3)
    assert [o.session_index for o in guard.prefix(2)] == [1, 2]
    assert [o.session_index for o in guard.prefix(3)] == [1, 2, 3]


def test_guard_reveal_order_is_enforced_from_a_fresh_guard() -> None:
    dataset = demo_dataset()
    start = demo_start_index(dataset)
    guard = AsOfGuard(dataset, start=start, count=5)
    guard.reveal(1)
    with pytest.raises(AsOfViolation):
        guard.reveal(1)
    guard.reveal(2)
    with pytest.raises(AsOfViolation):
        guard.reveal(4)


# ---------------------------------------------------------------------------
# 3. The tripwire
# ---------------------------------------------------------------------------


def test_leak_tripwire_raises_on_forbidden_index() -> None:
    dataset = demo_dataset()
    tripwire = LeakTripwire(dataset, cutoff=7)
    assert tripwire.session_at(6).session_date is not None  # 6 < 7 is fine
    for position in (7, 8, 51):
        with pytest.raises(AsOfViolation):
            tripwire.session_at(position)
    with pytest.raises(AsOfViolation):
        tripwire.sessions  # a bulk dump that reaches the forbidden region


def test_leak_tripwire_mark_advances_one_session_at_a_time() -> None:
    dataset = demo_dataset()
    tripwire = LeakTripwire(dataset)
    assert tripwire.cutoff == dataset.session_count  # nothing forbidden yet
    tripwire.reveal_position(20)
    assert tripwire.cutoff == 21
    assert tripwire.session_at(20) is not None
    with pytest.raises(AsOfViolation):
        tripwire.session_at(21)
    # The mark only ever moves to the immediately-next session, never skips.
    tripwire.reveal_position(21)
    assert tripwire.cutoff == 22
    with pytest.raises(AsOfViolation):
        tripwire.reveal_position(23)  # a skip is a leak
    with pytest.raises(AsOfViolation):
        tripwire.reveal_position(dataset.session_count)  # never crosses the hard limit


@pytest.mark.parametrize("t", [1, 2, 7, 25, 26, 40])
def test_replay_over_tripwrapped_dataset_raises_nothing(t: int) -> None:
    """Wrapping the dataset in a LeakTripwire raises nothing.

    The tripwire is set to forbid every session after replay session ``t`` and
    the replay is limited to exactly ``t`` sessions (``horizon_sessions=t``),
    which is precisely the set of sessions a decision at ``t`` may read.
    """
    dataset = demo_dataset()
    start = demo_start_index(dataset)
    tripwire = LeakTripwire(dataset, cutoff=start + t)
    request = demo_request("AT", horizon_sessions=t)
    result = replay(tripwire, request)

    assert len(result.rows) == t
    assert [row.session_index for row in result.rows] == list(range(1, t + 1))
    # And the prefix agrees with the untripwired run.
    baseline = replay(dataset, demo_request("AT", horizon_sessions=t))
    assert rows_bytes(result.rows) == rows_bytes(baseline.rows)


def test_full_replay_self_tightens_the_tripwire() -> None:
    """A plain dataset is wrapped internally; after the run, positions after T
    are forbidden, and the guard revealed exactly 1..T in order."""
    dataset = demo_dataset()
    start = demo_start_index(dataset)
    result = replay(dataset, demo_request("HC"))
    assert len(result.rows) == DEMO_HORIZON_SESSIONS
    # The engine reads through its own tripwire: replay the same run against an
    # externally-supplied tight tripwire to show the cutoff matches.
    tripwire = LeakTripwire(dataset)
    replay(tripwire, demo_request("HC"))
    assert tripwire.cutoff == start + DEMO_HORIZON_SESSIONS
    with pytest.raises(AsOfViolation):
        tripwire.session_at(start + DEMO_HORIZON_SESSIONS)


def test_guard_over_tripwrapped_source_reveals_in_order() -> None:
    dataset = demo_dataset()
    start = demo_start_index(dataset)
    tripwire = LeakTripwire(dataset, cutoff=start + 3)
    guard = AsOfGuard(tripwire, start=start, count=3)
    for t in (1, 2, 3):
        guard.reveal(t)
    # After revealing T=3 the tripwire forbids position start+3 and beyond.
    with pytest.raises(AsOfViolation):
        tripwire.session_at(start + 3)
    assert guard.revealed == (1, 2, 3)


def test_tripwire_blocks_index_of_a_future_date() -> None:
    """A lookup that needs the forbidden region fails loudly rather than
    silently returning."""
    from datetime import date, timedelta

    dataset = demo_dataset()
    future = DEMO_START_DATE + timedelta(days=400)
    tripwire = LeakTripwire(dataset, cutoff=demo_start_index(dataset) + 1)
    with pytest.raises(AsOfViolation):
        tripwire.index_of(future)
    # A lookup that stays inside the revealed region still works.
    assert tripwire.index_of(DEMO_START_DATE) == demo_start_index(dataset)


def test_observation_projection_marks_missing_and_suspended_unusable() -> None:
    def record(flags: tuple[str, ...], volume) -> SessionRecord:
        return make_record(
            session_date=DEMO_START_DATE, volume_shares=volume, close_kobo=1200, quality_flags=flags
        )

    assert observation_from_record(record(("ok",), 10), index=1).usable is True
    assert observation_from_record(record(("zero_volume",), 0), index=1).usable is True
    assert observation_from_record(record(("missing_row",), None), index=1).usable is False
    assert observation_from_record(record(("suspended_session",), 10), index=1).usable is False
    assert observation_from_record(record(("volume_suppressed",), None), index=1).usable is False


def test_hc_with_empty_pre_start_raises_insufficient_pre_start_data() -> None:
    """HC with an empty pre-start window raises; it never falls back silently."""
    dataset, replay_dates, _ = controlled_dataset(
        [], [(2_000_000, 1200), (2_000_000, 1210)]
    )
    request = demo_request("HC", start_session_date=replay_dates[0], horizon_sessions=2)
    with pytest.raises(Exception) as excinfo:
        replay(dataset, request)
    assert excinfo.type.__name__ == "InsufficientPreStartData"


def test_hc_with_all_null_pre_start_raises() -> None:
    dataset, replay_dates, _ = controlled_dataset(
        [(None, 1200), (None, 1200)], [(2_000_000, 1200)]
    )
    request = demo_request("HC", start_session_date=replay_dates[0], horizon_sessions=1)
    with pytest.raises(Exception) as excinfo:
        replay(dataset, request)
    assert excinfo.type.__name__ == "InsufficientPreStartData"


def test_hc_with_an_all_zero_pre_start_window_yields_zero_capacity_not_an_error() -> None:
    """An all-zero pre-start buffer is a confirmed no-trade buffer, not missing data."""
    dataset, replay_dates, _ = controlled_dataset(
        [(0, 1200), (0, 1200)], [(2_000_000, 1200)]
    )
    result = replay(dataset, demo_request("HC", start_session_date=replay_dates[0], horizon_sessions=1))
    assert result.rows[0].allocated_shares == 0  # capacity is exactly zero
    assert result.rows[0].block_code is None  # ...but it is not a blocked state


def test_request_ids_are_content_addressed() -> None:
    a = demo_request("EW")
    b = demo_request("EW")
    c = demo_request("EW", policy_overrides={"sessions": 31})
    assert a.request_id == b.request_id
    assert a.request_id != c.request_id


def test_result_ids_are_content_addressed() -> None:
    first = replay(demo_dataset(), demo_request("AT"))
    second = replay(demo_dataset(), demo_request("AT"))
    assert first.result_id == second.result_id
    third = replay(demo_dataset(), demo_request("AT", scenario_tag="stress"))
    assert third.result_id != first.result_id


def test_start_date_not_in_dataset_raises() -> None:
    from datetime import date

    dataset = demo_dataset()
    request = demo_request("EW", start_session_date=date(1999, 1, 4))
    with pytest.raises(ValueError):
        replay(dataset, request)


def test_instrument_mismatch_raises() -> None:
    dataset = demo_dataset()
    request = ReplayRequest(
        instrument_id="SOMEONE-ELSE",
        order_shares=1_000,
        horizon_sessions=2,
        start_session_date=DEMO_START_DATE,
        policy=PolicyParams(policy_id="EW", sessions=2),
    )
    with pytest.raises(ValueError):
        replay(dataset, request)