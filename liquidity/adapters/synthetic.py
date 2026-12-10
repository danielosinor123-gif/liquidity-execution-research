"""Deterministic synthetic source adapter (docs/synthetic-dataset-spec.md).

This adapter exists to make the demo dataset reproducible to the byte: the same
seed always produces the same payload, so a researcher can rebuild a result from
an id alone. It is explicitly **synthetic** — it is not market data and it is
never described as such.

## Window layout (52 sessions: 12 pre-start + 40 replay)

| Sessions | Stage | Central volume (shares/day) |
|---|---|---|
| pre-start (12) | buffer | 1,800,000, lognormal noise |
| t=1-10 | 1 — relatively active | 2,000,000 |
| t=11-20 | 2 — decline | 2.0M -> 0.4M, halving every 5 sessions |
| t=21-24 | 3 — confirmed no-trade | exactly 0, flag ``zero_volume`` |
| t=25 | 4 — spike | exactly 6,000,000 |
| t=26 | 5 — missing | ``None``, flag ``missing_row`` (no price either) |
| t=27-40 | 6 — recovery | 0.3M -> 0.9M ramp |

Prices (kobo, reference close basis) follow the spec path: 1200 flat through the
pre-start buffer, mild drift to 1233 by t=10, rising to 1320 at t=20, held at
1320 through the no-trade run (flagged ``stale_reference_price`` because the
price repeats with no trades behind it), 1410 at the spike, withheld on the
missing session, then a fade to 1260 by t=40.

## Determinism

Two *independent* ``random.Random`` streams are seeded with the same seed: one
for volumes, one for prices. Volumes are multiplicative lognormal noise around
the stage central trend with ``sigma = 1/4``; the price stream shapes the
intraday OHLC band around the (exactly specified) close. Everything stored is a
whole number of shares or kobo: the only floats in this module are inputs to
``random.lognormvariate`` / ``math.log`` and the intraday band, and each is
converted to an exact ``Fraction`` and rounded with ``exact.round_half_up``
before it is stored, hashed, or compared.

## Adjustment basis

``DEMO`` carries ``adjustment_factor = 1`` on every row. The other three profiles
add a 2-for-1 split that takes effect at replay session
``SPLIT_EFFECTIVE_SESSION``, propagated consistently:

* ``close_kobo = round_half_up(raw_close_kobo * adjustment_factor)``
* ``volume_shares`` is restated on the post-split share count (doubled for a
  2-for-1 split),
* ``traded_value_kobo`` is split-invariant: the product of the *unadjusted*
  volume and the *unadjusted* close — the same money however the rows are
  expressed.

Across the boundary the ratios a validator sees are therefore price ~2, volume
~2 and traded value ~1. The two corrupt profiles each leave exactly one of those
fields stale, which is the rejection demo from the spec:

* ``SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY`` — close halved, volume left unadjusted.
* ``SPLIT_ADJUSTED_CORRUPT_VALUE_STALE`` — close and volume adjusted, traded
  value left on the pre-split price basis (not updated at the boundary).
"""

from __future__ import annotations

import csv
import math
import random
from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum
from fractions import Fraction
from io import StringIO
from typing import Iterator, Sequence

from ..exact import fraction_from_str, fraction_to_str, round_half_up
from .base import CanonicalRow, FetchRequest, SourceAdapter, SourcePayload

# --------------------------------------------------------------------- spec constants
SYNTHETIC_SEED = 20260101
SYNTHETIC_SIGMA = Fraction(1, 4)
SYNTHETIC_INSTRUMENT_ID = "SYN-NGX-DEMO-001"
ORIGINAL_INSTRUMENT_ID = "NGX-SYNTHETIC-DEMO-001"
SYNTHETIC_TIMEZONE = "Africa/Lagos"

PRE_START_SESSIONS = 12
REPLAY_SESSIONS = 40
SYNTHETIC_SESSION_COUNT = PRE_START_SESSIONS + REPLAY_SESSIONS
#: 52 Mon-Fri sessions from here end on 2026-02-17, inside the pipeline's demo
#: request window (pipeline.DEMO_WINDOW_START/END) so a bound request still
#: receives the whole window (docs/synthetic-dataset-spec.md window layout).
SYNTHETIC_FIRST_SESSION_DATE = date(2025, 12, 8)  # Monday; Mon-Fri placeholder calendar

# volume central trends (shares/day)
VOLUME_PRE_START_SHARES = 1_800_000
VOLUME_STAGE1_SHARES = 2_000_000
VOLUME_STAGE2_END_SHARES = 400_000
VOLUME_STAGE4_SPIKE_SHARES = 6_000_000
VOLUME_STAGE6_START_SHARES = 300_000
VOLUME_STAGE6_END_SHARES = 900_000
NO_TRADE_SESSIONS = (21, 22, 23, 24)
SPIKE_SESSION = 25
MISSING_SESSION = 26

# price path (kobo)
PRICE_PRE_START_KOBO = 1200
PRICE_DRIFT_PER_SESSION = Fraction(3, 1000)  # +0.3%/session, stage 1
PRICE_DECLINE_TARGET_KOBO = 1320  # reached at t=20
PRICE_NO_TRADE_KOBO = 1320  # held flat through the no-trade run
PRICE_SPIKE_KOBO = 1410
PRICE_FADE_START_KOBO = 1400  # t=27, one step below the spike
PRICE_FADE_END_KOBO = 1260  # t=40

# split adjustment basis
SPLIT_EFFECTIVE_SESSION = 15  # 2-for-1 split takes effect at replay session t=15
SPLIT_ADJUSTMENT_FACTOR = Fraction(1, 2)
SPLIT_VOLUME_RATIO = 2  # post-split shares per pre-split share

AVERAGE_DEAL_SIZE_SHARES = 2_500  # deals_count is derived, never a fill estimate

CSV_COLUMNS: tuple[str, ...] = (
    "instrument_id",
    "original_instrument_id",
    "session_date",
    "open_kobo",
    "high_kobo",
    "low_kobo",
    "close_kobo",
    "raw_close_kobo",
    "volume_shares",
    "deals_count",
    "traded_value_kobo",
    "adjustment_factor",
    "quality_flags",
)
REQUIRED_CSV_COLUMNS = (
    "instrument_id",
    "session_date",
    "close_kobo",
    "volume_shares",
)


class SyntheticProfile(str, Enum):
    """Which flavour of the demo instrument to serve."""

    DEMO = "DEMO"
    SPLIT_ADJUSTED = "SPLIT_ADJUSTED"
    SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY = "SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY"
    SPLIT_ADJUSTED_CORRUPT_VALUE_STALE = "SPLIT_ADJUSTED_CORRUPT_VALUE_STALE"


# ------------------------------------------------------------------- calendar helpers
def synthetic_session_dates() -> tuple[date, ...]:
    """The 52 session dates: Mon-Fri, no holidays (deliberate placeholder calendar)."""
    dates: list[date] = []
    current = SYNTHETIC_FIRST_SESSION_DATE
    while len(dates) < SYNTHETIC_SESSION_COUNT:
        if current.weekday() < 5:  # Mon=0 .. Fri=4
            dates.append(current)
        current += timedelta(days=1)
    return tuple(dates)


def replay_session_of(position: int) -> int:
    """0-based position in the window -> replay session index t (<=0: pre-start)."""
    return position - PRE_START_SESSIONS + 1


def session_stage(t: int) -> str:
    """Stage label for replay session ``t`` (diagnostics and tests)."""
    if t <= 0:
        return "pre_start"
    if t <= 10:
        return "stage1_active"
    if t <= 20:
        return "stage2_decline"
    if t <= 24:
        return "stage3_no_trade"
    if t == SPIKE_SESSION:
        return "stage4_spike"
    if t == MISSING_SESSION:
        return "stage5_missing"
    return "stage6_recovery"


# ------------------------------------------------------------------- central trends
def _stage2_central(t: int) -> float:
    """Geometric decline 2.0M -> 0.4M over t=11..20, halving every 5 sessions.

    The ratio is an exact ``Fraction`` raised to a rational exponent, which is a
    float intermediate; it is never stored, only drawn around.
    """
    return float(
        Fraction(VOLUME_STAGE1_SHARES)
        * Fraction(VOLUME_STAGE2_END_SHARES, VOLUME_STAGE1_SHARES) ** Fraction(t - 10, 10)
    )


def _stage6_central(t: int) -> Fraction:
    """Linear recovery ramp from the 0.3M trough (t=26) up to 0.9M at t=40."""
    return Fraction(VOLUME_STAGE6_START_SHARES) + (
        Fraction(VOLUME_STAGE6_END_SHARES - VOLUME_STAGE6_START_SHARES) * Fraction(t - 26, 14)
    )


def volume_central_shares(t: int) -> int | None:
    """Whole-share central trend for replay session ``t`` (documentation view)."""
    if t <= 0:
        return VOLUME_PRE_START_SHARES
    if t <= 10:
        return VOLUME_STAGE1_SHARES
    if t <= 20:
        return round_half_up(Fraction(_stage2_central(t)))
    if t <= 24:
        return 0
    if t == SPIKE_SESSION:
        return VOLUME_STAGE4_SPIKE_SHARES
    if t == MISSING_SESSION:
        return None
    return round_half_up(_stage6_central(t))


def _volume_central(t: int) -> float:
    """Central trend the RNG draws around (intermediate; never stored)."""
    if t <= 0:
        return float(VOLUME_PRE_START_SHARES)
    if t <= 10:
        return float(VOLUME_STAGE1_SHARES)
    if t <= 20:
        return _stage2_central(t)
    if t <= 24:
        return 0.0
    if t == SPIKE_SESSION:
        return float(VOLUME_STAGE4_SPIKE_SHARES)
    return float(_stage6_central(t))  # MISSING_SESSION consumes no draw


def _is_noisy(t: int) -> bool:
    """Stages 3, 4 and 5 are exact by spec and consume no noise draw."""
    return t not in NO_TRADE_SESSIONS and t not in (SPIKE_SESSION, MISSING_SESSION)


def price_central_kobo(t: int) -> int | None:
    """Reference close (kobo) for replay session ``t``; ``None`` on the missing session."""
    if t <= 0:
        return PRICE_PRE_START_KOBO
    if t <= 10:  # flat-to-mildly-up drift
        return round_half_up(
            Fraction(PRICE_PRE_START_KOBO) * (1 + PRICE_DRIFT_PER_SESSION) ** (t - 1)
        )
    if t <= 20:  # rise into thinning trading
        stage1_end = round_half_up(
            Fraction(PRICE_PRE_START_KOBO) * (1 + PRICE_DRIFT_PER_SESSION) ** 9
        )
        return round_half_up(
            Fraction(stage1_end)
            + (Fraction(PRICE_DECLINE_TARGET_KOBO) - stage1_end) * Fraction(t - 10, 10)
        )
    if t <= 24:
        return PRICE_NO_TRADE_KOBO
    if t == SPIKE_SESSION:
        return PRICE_SPIKE_KOBO
    if t == MISSING_SESSION:
        return None
    return round_half_up(
        Fraction(PRICE_FADE_START_KOBO)
        - Fraction(PRICE_FADE_START_KOBO - PRICE_FADE_END_KOBO, 13) * (t - 27)
    )


# ------------------------------------------------------------------------ generation
def _draw_volume(rng: random.Random, central: float, sigma: Fraction) -> int:
    """Lognormal draw around ``central``, exact, rounded to whole shares."""
    return round_half_up(Fraction(rng.lognormvariate(math.log(central), float(sigma))))


def _ohlc(close_kobo: int, rng: random.Random) -> tuple[int, int, int]:
    """Intraday band around the close; high/low always bracket open and close."""
    u_open, u_high, u_low = rng.random(), rng.random(), rng.random()
    open_kobo = round_half_up(Fraction(close_kobo) * (1 + Fraction(2 * u_open - 1) / 200))
    high_kobo = round_half_up(Fraction(max(open_kobo, close_kobo)) * (1 + Fraction(u_high) / 200))
    low_kobo = round_half_up(Fraction(min(open_kobo, close_kobo)) * (1 - Fraction(u_low) / 200))
    return open_kobo, high_kobo, max(low_kobo, 1)


def _deals_count(volume_shares: int | None) -> int | None:
    if volume_shares is None:
        return None
    if volume_shares == 0:
        return 0
    return max(1, round_half_up(Fraction(volume_shares, AVERAGE_DEAL_SIZE_SHARES)))


def _quality_flags(t: int) -> tuple[str, ...]:
    """Additive flags; a missing row is never a no-trade day, and vice versa."""
    if t in NO_TRADE_SESSIONS:
        return ("zero_volume", "stale_reference_price")
    if t == MISSING_SESSION:
        return ("missing_row",)
    return ("ok",)


def _row_adjustment_factor(profile: SyntheticProfile, t: int) -> Fraction:
    if profile is SyntheticProfile.DEMO or t < SPLIT_EFFECTIVE_SESSION:
        return Fraction(1, 1)
    return SPLIT_ADJUSTMENT_FACTOR


def _adjusted_fields(
    profile: SyntheticProfile, t: int, close_kobo: int, volume_shares: int
) -> tuple[int, int, int, int]:
    """Return (close, volume, traded_value, raw_close) on the profile's basis."""
    if profile is SyntheticProfile.DEMO or t < SPLIT_EFFECTIVE_SESSION:
        return close_kobo, volume_shares, volume_shares * close_kobo, close_kobo
    close_adj = round_half_up(Fraction(close_kobo) * SPLIT_ADJUSTMENT_FACTOR)
    if profile is SyntheticProfile.SPLIT_ADJUSTED:
        volume_adj = volume_shares * SPLIT_VOLUME_RATIO
        return close_adj, volume_adj, volume_shares * close_kobo, close_kobo
    if profile is SyntheticProfile.SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY:
        # exactly one field left stale: volume is not restated on the new share count
        return close_adj, volume_shares, volume_shares * close_kobo, close_kobo
    # SPLIT_ADJUSTED_CORRUPT_VALUE_STALE: exactly one field left stale — traded_value
    # keeps the pre-split price basis instead of being updated at the boundary.
    return (
        close_adj,
        volume_shares * SPLIT_VOLUME_RATIO,
        volume_shares * SPLIT_VOLUME_RATIO * close_kobo,
        close_kobo,
    )


def generate_rows(
    profile: SyntheticProfile = SyntheticProfile.DEMO,
    seed: int = SYNTHETIC_SEED,
    sigma: Fraction = SYNTHETIC_SIGMA,
) -> tuple[CanonicalRow, ...]:
    """Build the whole demo window. Deterministic in (profile, seed, sigma)."""
    volume_rng = random.Random(seed)  # independent stream
    price_rng = random.Random(seed)  # independent stream
    dates = synthetic_session_dates()
    rows: list[CanonicalRow] = []
    for position, session_date in enumerate(dates):
        t = replay_session_of(position)
        factor = _row_adjustment_factor(profile, t)
        flags = _quality_flags(t)
        volume = (
            _draw_volume(volume_rng, _volume_central(t), sigma)
            if _is_noisy(t)
            else volume_central_shares(t)
        )
        close = price_central_kobo(t)
        if close is None or volume is None:
            rows.append(
                CanonicalRow(
                    instrument_id=SYNTHETIC_INSTRUMENT_ID,
                    session_date=session_date,
                    open_kobo=None,
                    high_kobo=None,
                    low_kobo=None,
                    close_kobo=None,
                    volume_shares=None,
                    deals_count=None,
                    traded_value_kobo=None,
                    original_instrument_id=ORIGINAL_INSTRUMENT_ID,
                    raw_close_kobo=None,
                    adjustment_factor=factor,
                    quality_flags=flags,
                    source_ref="",
                    calendar_id="",
                    timezone=SYNTHETIC_TIMEZONE,
                )
            )
            continue
        open_kobo, high_kobo, low_kobo = _ohlc(close, price_rng)
        close_out, volume_out, value_out, raw_close = _adjusted_fields(profile, t, close, volume)
        rows.append(
            CanonicalRow(
                instrument_id=SYNTHETIC_INSTRUMENT_ID,
                session_date=session_date,
                open_kobo=open_kobo,
                high_kobo=high_kobo,
                low_kobo=low_kobo,
                close_kobo=close_out,
                volume_shares=volume_out,
                deals_count=_deals_count(volume_out),
                traded_value_kobo=value_out,
                original_instrument_id=ORIGINAL_INSTRUMENT_ID,
                raw_close_kobo=raw_close,
                adjustment_factor=factor,
                quality_flags=flags,
                source_ref="",
                calendar_id="",
                timezone=SYNTHETIC_TIMEZONE,
            )
        )
    return tuple(rows)


# ------------------------------------------------------------------- CSV serialisation
def _csv_cell(row: CanonicalRow) -> list[str]:
    def num(value: int | None) -> str:
        return "" if value is None else str(value)

    return [
        row.instrument_id,
        row.original_instrument_id,
        row.session_date.isoformat(),
        num(row.open_kobo),
        num(row.high_kobo),
        num(row.low_kobo),
        num(row.close_kobo),
        num(row.raw_close_kobo),
        num(row.volume_shares),
        num(row.deals_count),
        num(row.traded_value_kobo),
        fraction_to_str(row.adjustment_factor),
        "|".join(row.quality_flags),
    ]


def rows_to_csv_bytes(rows: Sequence[CanonicalRow]) -> bytes:
    """Canonical CSV bytes for a window: header + one line per session, LF endings."""
    buffer = StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        writer.writerow(_csv_cell(row))
    return buffer.getvalue().encode("utf-8")


def _csv_int(text: str, column: str) -> int | None:
    text = text.strip()
    if text == "":
        return None  # empty means "not supplied" — never zero
    try:
        return int(text)
    except ValueError as exc:
        raise ValueError(f"synthetic CSV column {column!r} is not an integer: {text!r}") from exc


def rows_from_csv_bytes(
    raw: bytes, profile: SyntheticProfile, encoding: str = "utf-8"
) -> tuple[CanonicalRow, ...]:
    """Strict parse of the adapter's own CSV. No float text is accepted anywhere."""
    reader = csv.reader(StringIO(raw.decode(encoding), newline=""))
    try:
        header = [name.strip() for name in next(reader)]
    except StopIteration:
        return ()
    for column in REQUIRED_CSV_COLUMNS:
        if column not in header:
            raise ValueError(f"synthetic CSV is missing required column {column!r}")
    index = {name: i for i, name in enumerate(header)}
    width = len(header)

    def cell(record: Sequence[str], column: str) -> str:
        position = index.get(column, -1)
        if position < 0 or position >= len(record):
            return ""  # an absent optional column is a missing value, not an error
        return record[position].strip()

    rows: list[CanonicalRow] = []
    for line_no, record in enumerate(reader, start=2):
        if not record or all(cell_.strip() == "" for cell_ in record):
            continue
        if len(record) != width:
            raise ValueError(
                f"synthetic CSV line {line_no} has {len(record)} cells, expected {width}"
            )
        session_date_text = cell(record, "session_date")
        flags_text = cell(record, "quality_flags")
        rows.append(
            CanonicalRow(
                instrument_id=cell(record, "instrument_id"),
                session_date=date.fromisoformat(session_date_text),
                open_kobo=_csv_int(cell(record, "open_kobo"), "open_kobo"),
                high_kobo=_csv_int(cell(record, "high_kobo"), "high_kobo"),
                low_kobo=_csv_int(cell(record, "low_kobo"), "low_kobo"),
                close_kobo=_csv_int(cell(record, "close_kobo"), "close_kobo"),
                volume_shares=_csv_int(cell(record, "volume_shares"), "volume_shares"),
                deals_count=_csv_int(cell(record, "deals_count"), "deals_count"),
                traded_value_kobo=_csv_int(cell(record, "traded_value_kobo"), "traded_value_kobo"),
                original_instrument_id=cell(record, "original_instrument_id"),
                raw_close_kobo=_csv_int(cell(record, "raw_close_kobo"), "raw_close_kobo"),
                adjustment_factor=fraction_from_str(cell(record, "adjustment_factor") or "1/1"),
                quality_flags=tuple(f for f in flags_text.split("|") if f),
                source_ref=f"synthetic://{profile.value}/{session_date_text}",
                snapshot_id="",  # bound by snapshots.ingest
                calendar_id="",
                timezone=SYNTHETIC_TIMEZONE,
            )
        )
    return tuple(rows)


# ------------------------------------------------------------------------- the adapter
@dataclass(frozen=True)
class SyntheticWindow:
    """First and last session the synthetic instrument serves."""

    start: date
    end: date

    def contains(self, day: date) -> bool:
        return self.start <= day <= self.end


def synthetic_window() -> SyntheticWindow:
    dates = synthetic_session_dates()
    return SyntheticWindow(start=dates[0], end=dates[-1])


SYNTHETIC_PROVIDER = "liquidity_research_synthetic"


class SyntheticAdapter:
    """Serves one deterministic, clearly-labelled synthetic instrument as CSV bytes."""

    adapter_version = "1.0"

    def __init__(
        self,
        profile: SyntheticProfile | str = SyntheticProfile.DEMO,
        seed: int = SYNTHETIC_SEED,
        sigma: Fraction | float | str | None = None,
    ) -> None:
        self.profile = SyntheticProfile(profile)
        self.seed = seed
        self.sigma = SYNTHETIC_SIGMA if sigma is None else Fraction(sigma)
        if self.sigma <= 0:
            raise ValueError("sigma must be positive")
        self._request: FetchRequest | None = None

    # -- identity / provenance
    @property
    def adapter_id(self) -> str:
        return f"synthetic:{self.profile.value.lower()}"

    @property
    def provider(self) -> str:
        return SYNTHETIC_PROVIDER

    def uri(self) -> str:
        return f"synthetic://{self.profile.value.lower()}/{SYNTHETIC_INSTRUMENT_ID}.csv"

    @property
    def adjustment_basis(self) -> str:
        """What the source declares about corporate-action adjustment.

        ``DEMO`` is unadjusted (every factor is 1). The three split profiles all
        *declare* the fully consistent ``price_volume_value`` basis: declaring
        anything else would excuse the corruption these profiles exist to expose.
        """
        if self.profile is SyntheticProfile.DEMO:
            return "unadjusted"
        return "price_volume_value"

    def licensing_mode(self) -> str:
        """Synthetic data: demonstration is permitted, and always labelled synthetic."""
        return "demonstration_permitted"

    # -- SourceAdapter
    def fetch(self, request: FetchRequest) -> SourcePayload:
        """Return the whole deterministic window as one immutable payload.

        A request narrows which rows ``parse`` emits (a normalisation concern);
        it never narrows the bytes that are snapshotted, so a snapshot stays a
        complete, reproducible record of what the source served.
        """
        self._request = request
        rows = generate_rows(self.profile, self.seed, self.sigma)
        return SourcePayload(
            raw_bytes=rows_to_csv_bytes(rows),
            media_type="text/csv",
            encoding="utf-8",
            uri=self.uri(),
            provider=SYNTHETIC_PROVIDER,
            underlying_source=f"synthetic:{self.profile.value}",
            license_tier="synthetic_demonstration",
        )

    def parse(self, payload: SourcePayload) -> Iterator[CanonicalRow]:
        """Parse the payload back into canonical rows (``ingest`` adds the snapshot id)."""
        rows = rows_from_csv_bytes(payload.raw_bytes, self.profile, payload.encoding)
        request = self._request
        if request is None:
            yield from rows
            return
        wanted = set(request.instrument_ids)
        for row in rows:
            if wanted and row.instrument_id not in wanted:
                continue
            if not (request.start <= row.session_date <= request.end):
                continue
            yield row

    # -- conveniences
    def default_request(self) -> FetchRequest:
        """A request spanning the whole window (12 pre-start + 40 replay sessions)."""
        window = synthetic_window()
        return FetchRequest(
            provider="liquidity_research_synthetic",
            instrument_ids=(SYNTHETIC_INSTRUMENT_ID,),
            start=window.start,
            end=window.end,
        )

    def rows(self) -> tuple[CanonicalRow, ...]:
        """The generated window, without going through a payload."""
        return generate_rows(self.profile, self.seed, self.sigma)