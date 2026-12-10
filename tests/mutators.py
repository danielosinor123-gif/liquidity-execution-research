"""Deterministic randomizers for the as-of leakage property test (phase gate 6).

``dataset_randomizer(dataset, position, rng)`` returns a NEW dataset in which
every mutable field of the session records at 0-based positions ``>= position``
has been rewritten from ``rng``. Sessions before ``position`` — and therefore
every pre-start session and every replay session up to the decision boundary —
are copied through untouched.

Documented guarantees (semantic choices, not accidents):

* Session dates stay **strictly increasing**, so ``index_of`` /
  ``sessions_before`` and the "sessions sorted by session_date" dataset
  invariant keep holding after mutation.
* Prices are randomized in **value** but never withheld. A ``None`` reference
  price on a session whose volume is positive is a legitimate hard error
  (``ValuationGapError``) rather than a leak, and it would make the mutated run
  fail where the baseline run succeeds; withholding prices/oracles is covered
  directly in ``tests/test_engine_pricing.py`` instead.
* The session count never changes, so a replay over the mutated dataset
  produces exactly as many rows as the baseline.
* The manifest is rebuilt with a recomputed ``dataset_id`` (content-addressed,
  no timestamps), so the mutated dataset is an honest, different content.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from fractions import Fraction

from liquidity.dataset.models import (
    AnalyticalDataset,
    DatasetManifest,
    SessionRecord,
    compute_dataset_id,
)

#: The additive flag vocabulary from docs/contracts.md section 2.
FLAG_PALETTE: tuple[str, ...] = (
    "ok",
    "zero_volume",
    "missing_row",
    "volume_suppressed",
    "stale_adjustment",
    "corporate_action_pending",
    "suspended_session",
    "identifier_change",
    "unit_conflict",
    "outlier_rejected",
)

INSTRUMENT_POOL: tuple[str, ...] = (
    "SYN-NGX-DEMO-001",
    "SYN-NGX-DEMO-002",
    "SYN-NGX-MUTATED-001",
)

CALENDAR_POOL: tuple[str, ...] = ("NGX-LIKE-WEEKDAY", "NGX-LIKE-WEEKDAY-V2", "OTHER-CAL")

TIMEZONE_POOL: tuple[str, ...] = ("Africa/Lagos", "UTC")

ADJUSTMENT_POOL: tuple[Fraction, ...] = (
    Fraction(1, 1),
    Fraction(1, 2),
    Fraction(2, 1),
    Fraction(3, 2),
)


def _random_flags(rng: random.Random) -> tuple[str, ...]:
    count = rng.randint(1, 3)
    return tuple(sorted(rng.sample(FLAG_PALETTE, count)))


def _random_volume(rng: random.Random) -> int | None:
    roll = rng.random()
    if roll < 0.15:
        return None  # MISSING — a different fact from a confirmed zero
    if roll < 0.30:
        return 0  # CONFIRMED NO TRADE
    return rng.randint(1, 6_000_000)


def _random_int_or_none(rng: random.Random, low: int, high: int) -> int | None:
    return None if rng.random() < 0.25 else rng.randint(low, high)


def _random_record(rng: random.Random, previous_date: date) -> SessionRecord:
    """Every mutable field of a SessionRecord, drawn from rng."""
    volume = _random_volume(rng)
    price = rng.randint(900, 1_600)  # kobo; never withheld (see module docstring)
    raw_price = price if rng.random() < 0.5 else rng.randint(900, 1_600)
    session_date = previous_date + timedelta(days=rng.randint(1, 5))
    return SessionRecord(
        instrument_id=rng.choice(INSTRUMENT_POOL),
        session_date=session_date,
        calendar_id=rng.choice(CALENDAR_POOL),
        timezone=rng.choice(TIMEZONE_POOL),
        open_kobo=_random_int_or_none(rng, 900, 1_600),
        high_kobo=_random_int_or_none(rng, 900, 1_600),
        low_kobo=_random_int_or_none(rng, 900, 1_600),
        close_kobo=price,
        raw_close_kobo=raw_price,
        volume_shares=volume,
        deals_count=_random_int_or_none(rng, 0, 5_000),
        traded_value_kobo=(
            None if volume is None else rng.randint(0, 10_000_000_000)
        ),
        adjustment_factor=rng.choice(ADJUSTMENT_POOL),
        quality_flags=_random_flags(rng),
        source_ref=f"mutator://session/{rng.randint(0, 10**9)}",
        snapshot_id=f"snap:mutator-{rng.randint(0, 10**9)}",
    )


def dataset_randomizer(
    dataset: AnalyticalDataset, position: int, rng: random.Random
) -> AnalyticalDataset:
    """Return a new dataset with every field of sessions at ``position``.. rewritten."""
    records = list(dataset.sessions)
    if position < 0:
        raise ValueError("position must be >= 0")
    if position > len(records):
        raise ValueError(f"position {position} is beyond the dataset size {len(records)}")

    previous_date: date | None = None
    if position > 0:
        previous_date = records[position - 1].session_date
    else:
        previous_date = date(2020, 1, 1)

    for i in range(position, len(records)):
        records[i] = _random_record(rng, previous_date)
        previous_date = records[i].session_date

    sessions = tuple(records)
    old_manifest = dataset.manifest
    manifest = DatasetManifest(
        manifest_version=old_manifest.manifest_version,
        dataset_id=compute_dataset_id(sessions, dataset.calendar_version),
        engine_version=old_manifest.engine_version,
        provider=old_manifest.provider,
        underlying_source=old_manifest.underlying_source,
        adapter_id=old_manifest.adapter_id,
        adapter_version=old_manifest.adapter_version,
        snapshot_ids=old_manifest.snapshot_ids,
        retrieval_started_utc=old_manifest.retrieval_started_utc,
        retrieval_finished_utc=old_manifest.retrieval_finished_utc,
        calendar_id=dataset.calendar_id,
        calendar_version=old_manifest.calendar_version,
        adjustment_basis=old_manifest.adjustment_basis,
        units=dict(old_manifest.units),
        per_instrument_date_ranges=dict(old_manifest.per_instrument_date_ranges),
        exclusions=old_manifest.exclusions,
        licensing_mode=old_manifest.licensing_mode,
        row_count=len(sessions),
        derived_from=old_manifest.derived_from,
    )
    return AnalyticalDataset(
        instrument_id=dataset.instrument_id,
        calendar_id=dataset.calendar_id,
        calendar_version=dataset.calendar_version,
        sessions=sessions,
        manifest=manifest,
        schema_version=dataset.schema_version,
    )


#: Alias kept for readability at call sites that read as "randomize sessions after".
randomize_sessions_after = dataset_randomizer


def mutate_later_sessions(dataset: AnalyticalDataset, position: int, rng: random.Random) -> AnalyticalDataset:
    """Alias of ``dataset_randomizer`` (kept for call-site readability)."""
    return dataset_randomizer(dataset, position, rng)


__all__ = [
    "ADJUSTMENT_POOL",
    "FLAG_PALETTE",
    "dataset_randomizer",
    "mutate_later_sessions",
    "randomize_sessions_after",
]