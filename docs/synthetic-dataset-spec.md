# Synthetic Dataset Specification — v0.2

Purpose: a deterministic, clearly-labelled SYNTHETIC instrument whose price and
volume path exercises every engine feature. It is the demo dataset for Phase 2
and is **not** market data. The second demonstration (adjustment-basis
mismatch rejection) reuses this instrument with corrupted inputs.

Instrument id: `SYN-NGX-DEMO-001`. Calendar: NGX-like Monday-Friday calendar
with no public holidays in the window (kept deliberate; real calendars arrive
with the Phase 1 data decision). Generator: seeded, deterministic — same seed,
same bytes. Noise: multiplicative lognormal around each stage's central trend,
`sigma = 0.25`, seed `20260101`. Volumes are rounded to whole shares; prices
to whole kobo.

## Window layout

| Block | Sessions | Content |
|---|---|---|
| Pre-start buffer | 12 | Active level ~1.8M shares/day (only used by HC's strictly-pre-start estimate; invisible to replay decisions) |
| Replay t=1..T, T=40 | 1-10 | Stage 1 — relatively active trading: central trend 2.0M shares/day |
| | 11-20 | Stage 2 — activity decline: 2.0M -> 0.4M, linear halving each 5 sessions |
| | 21-24 | Stage 3 — confirmed no-trade: volume exactly 0, quality flag `zero_volume` |
| | 25 | Stage 4 — sharp spike: 6.0M shares |
| | 26 | Stage 5 — missing volume: `volume_shares = None`, flag `missing_row` |
| | 27-40 | Stage 6 — recovery: 0.3M -> 0.9M with changing prices |

## Price path (reference close basis, kobo)

- Sessions 1-10: ₦12.00 flat-to-mildly-up (drift +0.3%/session with noise).
- Sessions 11-20: drift to ₦13.20 as activity thins (price rises into thin
  trading — the classic illiquidity signature).
- Sessions 21-24: ₦13.20 held (no trades; price repeated, flagged stale).
- Session 25: ₦14.10 (spike + jump).
- Session 26: price withheld (missing row carries no price either).
- Sessions 27-40: fade from ₦14.10 to ₦12.60.

## Default experiment parameters that make the divergence visible

- Order: `N = 8,000,000` shares (~₦96M notional at arrival — mid-cap scale).
- Arrival: reference price of the last pre-start session (₦12.00 baseline).
- Horizon: T = 40 sessions.
- EW: `S = 30` -> 266,666 shares/session, completes at session 30 with
  participation breaches during stages 2-3 (proposals into zero-volume
  sessions are unsupported, and that is the point).
- HC: `kappa = 0.10` over the strictly pre-start median (1.8M -> C = 180,000
  shares/day) -> blind to the decline; stalls on sessions 21-26; completes
  late or not at all depending on horizon.
- AT: `kappa = 0.10`, `W = 5`, `m = 1` -> capacity collapses as the trailing
  median crosses into the no-trade run; the median of
  `{..., 0, 0, 0, 0, 6M}` is 0, so the spike is *invisible* to AT (a robust
  statistic ignores a single outlier); never recovers enough capacity to
  finish -> incomplete order with visible residual.
- RV (badged EX-POST): `alpha = 0.10` -> ~200k shares/day early -> completes
  around session 16, and is labelled as an ex-post scenario, not a strategy.

## Required demonstration beats

1. Viewers predict which policy completes before the replay starts.
2. EW keeps proposing through the decline; participation-breach flags fire.
3. AT responds from preceding observations only; its trade-off (lower assumed
   participation leaves more shares outstanding) is stated, not hidden.
4. During the no-trade run, positions stop declining: no supported allocation
   exists, and no policy invents one.
5. The spike day: high *daily* volume does not prove the order could have
   accessed that liquidity; AT's median shows why one loud session changes
   nothing.
6. The missing day: the engine flags or pauses the affected calculation; it
   does not treat the session as inactive.
7. Comparison: completion, residual, reference proceeds, assumption
   sensitivity. Change one parameter and replay the same period — results
   change and the trade-off remains; no universally winning strategy is
   manufactured.

## Second demonstration — adjustment-basis mismatch

Corrupt the instrument in one of these ways: price series adjusted for a
2-for-1 split while volume is left unadjusted, or an adjustment factor applied
to price but not propagated to `traded_value_kobo`. The platform must reject
the experiment with a specific reason (adjustment-basis incompatibility),
before any policy runs.