"""Shared fixtures for the engine test suite (phase gates 5 and 6).

The DEMO profile from docs/synthetic-dataset-spec.md is replicated inline as an
``AnalyticalDataset`` built directly from ``SessionRecord`` value objects: 12
pre-start sessions (~1.8M shares/day, multiplicative lognormal noise sigma=0.25)
followed by 40 replay sessions with the six-stage path (2.0M central -> linear
decline to 0.4M -> four confirmed no-trade sessions -> a single 6.0M spike ->
one missing session -> recovery 0.3M -> 0.9M). Prices follow the spec path
(1200 kobo pre-start baseline, rise to 1320 through the decline, held flat and
flagged stale through the no-trade run, 1410 at the spike, withheld on the
missing session, fade to 1260).

Fixture choices (documented, deliberately conservative):

* Volumes use a seeded ``random.Random(20260101)`` stream and prices an
  independent ``random.Random(20260102)`` stream, as the blueprint requires.
  The fixture reproduces the demo *profile*; the exact generator stream belongs
  to ``adapters/synthetic.py``, which another agent owns and the engine never
  imports. Nothing in these tests depends on a specific draw.
* Pre-start closes are flat at 1200 kobo so the LAST_PRE_START_SESSION arrival
  baseline (the ₦12.00 baseline of ADR-2) is exactly reproducible.
* ``raw_close_kobo`` equals ``close_kobo`` (adjustment_factor is 1), so both
  price conventions are exercisable on the same dataset.
* ``deals_count``/``traded_value_kobo`` are supplied (synthetic, derived) so
  later phases can exercise the traded-value-dependent measures.
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from fractions import Fraction

from liquidity.dataset.models import (
    AnalyticalDataset,
    DatasetManifest,
    SessionRecord,
    compute_dataset_id,
)
from liquidity.engine.models import (
    ArrivalBasis,
    PriceConvention,
    ReplayRequest,
)
from liquidity.policies import PolicyParams

try:  # pytest puts tests/ on sys.path (prepend import mode)
    from mutators import dataset_randomizer
except ImportError:  # pragma: no cover - namespace-package import fallback
    from tests.mutators import dataset_randomizer

# ---------------------------------------------------------------------------
# Demo constants
# ---------------------------------------------------------------------------

DEMO_INSTRUMENT_ID = "SYN-NGX-DEMO-001"
DEMO_CALENDAR_ID = "NGX-LIKE-WEEKDAY"
DEMO_CALENDAR_VERSION = "2026.1"
DEMO_TIMEZONE = "Africa/Lagos"
DEMO_SNAPSHOT_ID = "snap:synthetic-demo-001"

DEMO_ORDER_SHARES = 8_000_000
DEMO_HORIZON_SESSIONS = 40
DEMO_PRE_START_SESSIONS = 12
DEMO_TOTAL_SESSIONS = DEMO_PRE_START_SESSIONS + DEMO_HORIZON_SESSIONS

DEMO_FIRST_DATE = date(2025, 11, 10)  # a Monday: the first pre-start session
DEMO_START_DATE = date(2025, 11, 26)  # the first replay session (t=1)

#: Per-policy demo parameters (docs/synthetic-dataset-spec.md, "Default
#: experiment parameters"). ADR-2: the demo config names its arrival basis
#: explicitly instead of relying on the enum default.
DEMO_POLICY_PARAMS: dict[str, dict[str, object]] = {
    "EW": {"sessions": 30},
    "HC": {"kappa": Fraction(1, 10)},
    "AT": {"kappa": Fraction(1, 10), "window": 5, "min_prior": 1},
    "RV": {"alpha": Fraction(1, 10)},
}


# ---------------------------------------------------------------------------
# Low-level builders
# ---------------------------------------------------------------------------


def successive_weekdays(start: date, count: int) -> list[date]:
    """``count`` successive Monday-Friday dates beginning at ``start``."""
    days: list[date] = []
    current = start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


#: Sentinel: distinguishes "caller said nothing about raw_close_kobo" from
#: "caller explicitly withheld it (None)". Withholding a price is a real state
#: the engine must report as missing, never silently imputed.
_UNSET: Any = object()


def make_record(
    *,
    session_date: date,
    volume_shares: int | None = None,
    close_kobo: int | None = None,
    raw_close_kobo: int | None = _UNSET,
    open_kobo: int | None = None,
    high_kobo: int | None = None,
    low_kobo: int | None = None,
    deals_count: int | None = None,
    traded_value_kobo: int | None = None,
    quality_flags: tuple[str, ...] = ("ok",),
    instrument_id: str = DEMO_INSTRUMENT_ID,
    calendar_id: str = DEMO_CALENDAR_ID,
    timezone: str = DEMO_TIMEZONE,
    adjustment_factor: Fraction = Fraction(1, 1),
    source_ref: str | None = None,
    snapshot_id: str = DEMO_SNAPSHOT_ID,
) -> SessionRecord:
    """One SessionRecord with inert defaults for the fields a test does not set."""
    if raw_close_kobo is _UNSET:
        raw_close_kobo = close_kobo  # unspecified -> mirror close (may be None: both withheld is a real state)
    return SessionRecord(
        instrument_id=instrument_id,
        session_date=session_date,
        calendar_id=calendar_id,
        timezone=timezone,
        open_kobo=open_kobo,
        high_kobo=high_kobo,
        low_kobo=low_kobo,
        close_kobo=close_kobo,
        raw_close_kobo=raw_close_kobo,
        volume_shares=volume_shares,
        deals_count=deals_count,
        traded_value_kobo=traded_value_kobo,
        adjustment_factor=adjustment_factor,
        quality_flags=tuple(quality_flags),
        source_ref=source_ref if source_ref is not None else f"fixture://{session_date.isoformat()}",
        snapshot_id=snapshot_id,
    )


def make_dataset(
    records,
    *,
    instrument_id: str = DEMO_INSTRUMENT_ID,
    calendar_id: str = DEMO_CALENDAR_ID,
    calendar_version: str = DEMO_CALENDAR_VERSION,
    licensing_mode: str = "demonstration_permitted",
) -> AnalyticalDataset:
    """Wrap records in a dataset with a content-addressed manifest (no timestamps)."""
    sessions = tuple(records)
    manifest = DatasetManifest(
        manifest_version="1.0",
        dataset_id=compute_dataset_id(sessions, calendar_version),
        provider="fixture",
        underlying_source="fixture://synthetic-demo",
        adapter_id="fixture",
        adapter_version="test",
        snapshot_ids=(DEMO_SNAPSHOT_ID,),
        calendar_id=calendar_id,
        calendar_version=calendar_version,
        adjustment_basis="unadjusted",
        units={"money": "kobo", "quantity": "shares", "ratio": "exact_fraction"},
        per_instrument_date_ranges=(
            {instrument_id: [sessions[0].session_date.isoformat(), sessions[-1].session_date.isoformat()]}
            if sessions
            else {}
        ),
        exclusions=(),
        licensing_mode=licensing_mode,
        row_count=len(sessions),
        derived_from=(),
    )
    return AnalyticalDataset(
        instrument_id=instrument_id,
        calendar_id=calendar_id,
        calendar_version=calendar_version,
        sessions=sessions,
        manifest=manifest,
        schema_version="1.0",
    )


# ---------------------------------------------------------------------------
# The DEMO fixture
# ---------------------------------------------------------------------------


def _demo_central_volume(t: int) -> float | None:
    """Central trend of replay session ``t`` (1..40); None = missing session."""
    if t <= 10:
        return 2_000_000.0
    if t <= 20:
        return 2_000_000.0 - 1_600_000.0 * (t - 10) / 10.0
    if t <= 24:
        return 0.0
    if t == 25:
        return 6_000_000.0
    if t == 26:
        return None
    return 300_000.0 + 600_000.0 * (t - 26) / 14.0


def _demo_central_close(t: int) -> float | None:
    """Central close of replay session ``t`` in kobo; None = price withheld."""
    p10 = 1200.0 * (1.003 ** 9)
    if t <= 10:
        return 1200.0 * (1.003 ** (t - 1))
    if t <= 20:
        return p10 + (1320.0 - p10) * (t - 10) / 10.0
    if t <= 24:
        return 1320.0  # held flat through the no-trade run
    if t == 25:
        return 1410.0  # the spike session
    if t == 26:
        return None  # a missing row carries no price either
    return 1410.0 + (1260.0 - 1410.0) * (t - 26) / 14.0


def demo_dataset() -> AnalyticalDataset:
    """The synthetic DEMO dataset: 12 pre-start sessions + 40 replay sessions."""
    volume_rng = random.Random(20260101)  # volume stream
    price_rng = random.Random(20260102)  # independent price stream
    dates = successive_weekdays(DEMO_FIRST_DATE, DEMO_TOTAL_SESSIONS)

    records: list[SessionRecord] = []

    # Pre-start buffer: ~1.8M shares/day, lognormal sigma 0.25, flat 1200 kobo.
    for i in range(DEMO_PRE_START_SESSIONS):
        volume = max(1, round(1_800_000.0 * math.exp(volume_rng.gauss(0.0, 0.25))))
        records.append(
            make_record(
                session_date=dates[i],
                volume_shares=volume,
                close_kobo=1200,
                raw_close_kobo=1200,
                deals_count=max(1, volume // 1000),
                traded_value_kobo=1200 * volume,
                source_ref=f"fixture://synthetic-demo/pre-start/{i + 1}",
            )
        )

    # Replay window t = 1..40.
    for t in range(1, DEMO_HORIZON_SESSIONS + 1):
        index = DEMO_PRE_START_SESSIONS + t - 1
        central_v = _demo_central_volume(t)
        central_p = _demo_central_close(t)

        if central_v is None:
            volume = None
        elif central_v == 0.0:
            volume = 0
        elif t == 25:
            volume = 6_000_000  # the spike is exact, not noisy
        else:
            volume = max(1, round(central_v * math.exp(volume_rng.gauss(0.0, 0.25))))

        if central_p is None:
            close = None
        elif t in (21, 22, 23, 24):
            close = 1320
        elif t == 25:
            close = 1410
        else:
            close = max(1, round(central_p * math.exp(price_rng.gauss(0.0, 0.02))))

        if central_v is None:
            flags = ("missing_row",)
        elif volume == 0:
            flags = ("ok", "zero_volume", "stale_adjustment")
        else:
            flags = ("ok",)

        records.append(
            make_record(
                session_date=dates[index],
                volume_shares=volume,
                close_kobo=close,
                raw_close_kobo=close,
                deals_count=None if volume in (None, 0) else max(1, volume // 1000),
                traded_value_kobo=None if (volume in (None, 0) or close is None) else close * volume,
                quality_flags=flags,
                source_ref=f"fixture://synthetic-demo/replay/{t}",
            )
        )

    return make_dataset(records)


def demo_policy_params(policy_id: str, **overrides) -> PolicyParams:
    """PolicyParams with the demo defaults for ``policy_id``."""
    params: dict[str, object] = {"policy_id": policy_id}
    params.update(DEMO_POLICY_PARAMS[policy_id])
    params.update(overrides)
    return PolicyParams(**params)


def demo_request(
    policy_id: str,
    *,
    order_shares: int = DEMO_ORDER_SHARES,
    horizon_sessions: int = DEMO_HORIZON_SESSIONS,
    start_session_date: date = DEMO_START_DATE,
    price_convention: PriceConvention = PriceConvention.CLOSE,
    arrival_basis: ArrivalBasis = ArrivalBasis.LAST_PRE_START_SESSION,
    transaction_cost_bps: Fraction | None = None,
    scenario_tag: str = "observed",
    scenario_id: str = "",
    policy_overrides: dict[str, object] | None = None,
) -> ReplayRequest:
    """A demo ReplayRequest for ``policy_id`` (arrival basis named explicitly, ADR-2)."""
    return ReplayRequest(
        instrument_id=DEMO_INSTRUMENT_ID,
        order_shares=order_shares,
        horizon_sessions=horizon_sessions,
        start_session_date=start_session_date,
        policy=demo_policy_params(policy_id, **(policy_overrides or {})),
        price_convention=price_convention,
        arrival_basis=arrival_basis,
        transaction_cost_bps=transaction_cost_bps,
        scenario_tag=scenario_tag,
        scenario_id=scenario_id,
    )


def controlled_dataset(
    pre_start: list[tuple[int | None, int | None]],
    replay: list[tuple[int | None, int | None]],
    flags: dict[int, tuple[str, ...]] | None = None,
    first_replay_date: date = date(2026, 1, 8),
) -> tuple[AnalyticalDataset, list[date], list[date]]:
    """A hand-checkable dataset: pre-start rows, then replay rows.

    Each row is ``(volume_shares, close_kobo)``; ``None`` volume = missing,
    ``0`` = confirmed no-trade, ``None`` close = withheld price. Returns the
    dataset plus the replay and pre-start session dates (weekday sequences).
    """
    flags = flags or {}
    pre_dates = successive_weekdays(date(2026, 1, 5), len(pre_start))
    replay_dates = successive_weekdays(first_replay_date, len(replay))
    records: list[SessionRecord] = []
    for i, (volume, close) in enumerate(pre_start):
        records.append(
            make_record(
                session_date=pre_dates[i],
                volume_shares=volume,
                close_kobo=close,
                raw_close_kobo=close,
                quality_flags=flags.get(i, ("ok",)),
            )
        )
    offset = len(pre_start)
    for i, (volume, close) in enumerate(replay):
        records.append(
            make_record(
                session_date=replay_dates[i],
                volume_shares=volume,
                close_kobo=close,
                raw_close_kobo=close,
                quality_flags=flags.get(offset + i, ("ok",)),
            )
        )
    return make_dataset(records), replay_dates, pre_dates


def demo_start_index(dataset: AnalyticalDataset | None = None) -> int:
    dataset = dataset if dataset is not None else demo_dataset()
    index = dataset.index_of(DEMO_START_DATE)
    assert index is not None
    return index


def replay_position(dataset: AnalyticalDataset, replay_t: int) -> int:
    """0-based dataset position of replay session ``t`` (1-based)."""
    return demo_start_index(dataset) + replay_t - 1


__all__ = [
    "DEMO_CALENDAR_ID",
    "DEMO_CALENDAR_VERSION",
    "DEMO_FIRST_DATE",
    "DEMO_HORIZON_SESSIONS",
    "DEMO_INSTRUMENT_ID",
    "DEMO_ORDER_SHARES",
    "DEMO_PRE_START_SESSIONS",
    "DEMO_START_DATE",
    "DEMO_TOTAL_SESSIONS",
    "controlled_dataset",
    "dataset_randomizer",
    "demo_dataset",
    "demo_policy_params",
    "demo_request",
    "demo_start_index",
    "make_dataset",
    "make_record",
    "replay_position",
    "successive_weekdays",
]