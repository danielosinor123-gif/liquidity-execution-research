# Frozen Contracts — v0.2 (Phase 2)

This document is the single source of truth for data shapes and policy
mathematics. Both the notebook and the application must call the same engine
that implements these contracts. Changes require a version bump and a note
here, never a silent edit.

## 1. Units and arithmetic

- Money: integer **kobo** (₦1 = 100 kobo). No floats in stored money fields.
- Quantities: integers (whole shares).
- Ratios (participation, slippage bps, coverage): `fractions.Fraction`
  internally; conversion to float happens only at render time.
- Time: dates are exchange session dates; timezone identifier
  `Africa/Lagos` for the NGX calendar (placeholder calendar until Phase 1
  data decision closes; the calendar is an injected dependency, not a constant
  baked into the engine).

## 2. Session record (one row per instrument x session)

| Field | Type | Notes |
|---|---|---|
| `instrument_id` | str | canonical internal id; original identifiers preserved in a mapping table |
| `session_date` | date | exchange session date |
| `calendar_id` | str | session calendar this row was aligned to |
| `open_kobo`, `high_kobo`, `low_kobo`, `close_kobo` | int or None | null = not supplied (NOT zero) |
| `raw_close_kobo` | int or None | unadjusted close, kept alongside adjusted |
| `volume_shares` | int or None | **null = MISSING, 0 = confirmed no-trade.** These are different facts and may never be conflated |
| `deals_count` | int or None | trade count where supplied |
| `traded_value_kobo` | int or None | traded value where supplied; never computed by us |
| `adjustment_factor` | Fraction | adjusted = raw x factor; used only when the source supplies adjustments |
| `quality_flags` | list[str] | additive flags, see below |
| `source_ref`, `snapshot_id` | str | lineage back to the immutable snapshot |

### Quality flags (additive)

`ok`, `zero_volume`, `missing_row`, `volume_suppressed`, `stale_adjustment`,
`corporate_action_pending`, `suspended_session`, `identifier_change`,
`unit_conflict`, `outlier_rejected`, `stale_reference_price`.

`stale_reference_price` is descriptive only (a price repeated across confirmed
no-trade sessions): it never blocks an allocation and never counts as missing.
Blocking flags, when they decide whether a session can support an analysis, are
`missing_row`, `volume_suppressed`, `suspended_session`, `unit_conflict` — see
`liquidity/engine/asof.py::BLOCKING_QUALITY_FLAGS`.

### Hard data rules

- Never forward-fill volume.
- A missing row never becomes a no-trade day.
- Source snapshots are immutable; corrections are new snapshots.
- Every exclusion applied to an experiment is row-level auditable.

## 3. Snapshot and dataset manifests

A **snapshot manifest** records: provider, underlying source, retrieval
timestamp (UTC), content sha256, byte length, encoding, endpoint/URI, and
license tier. A **dataset manifest** records: constituent snapshot ids,
adapter + engine versions, calendar version, adjustment basis, units
dictionary, per-instrument date ranges, exclusions applied, and the licensing
mode (`internal_research_only` or `demonstration_permitted`).

## 4. Policy contracts

Notation: `N` shares to place; sessions `t = 1..T`; `r_t` shares remaining
before allocation at session `t` (`r_1 = N`); `V_t` observed session volume;
`q_t` shares allocated at session `t`; `P_t` session close (kobo); `alpha`
participation cap; `W` trailing window; `m` minimum prior sessions; `kappa`
capacity multiplier; `S` number of sessions chosen for an equal-share split.

### Universal rules

1. Allocations use `floor()` and never exceed remaining shares:
   `0 <= q_t <= r_t` (proved as a property in tests).
2. The decision for session `t` may inspect only data from sessions `1..t-1`
   (strictly pre-session information). This is the as-of rule; it is enforced
   by engine construction, not by policy discipline.
3. Equal-share remainder: `floor(N/S)` per session, then the remainder
   distributed one share per session to the earliest sessions. Deterministic.
4. `participation_t = q_t / V_t` only when `V_t > 0` and the row is `ok`;
   otherwise it is None. Absence of data is never reported as zero
   participation.
5. Completion: `c = min{t : r_{t+1} = 0}`. If `r_{T+1} > 0` the order is
   **incomplete**, and the residual position is always displayed alongside
   any performance figure. An incomplete order is never called successful
   because the allocated portion achieved an attractive reference price.

### Policies

| Policy | Formula | Decision time | Ex-post |
|---|---|---|---|
| Equal-share (EW) | `q_t = min(r_t, floor(N/S))` + remainder pass over the `S` sessions | pre-start (fixed schedule) | No |
| Historical-capacity (HC) | `C = floor(kappa * median(V over strictly pre-start window))`; `q_t = min(r_t, C)` | pre-start only | No |
| Adaptive trailing (AT) | `C_t = floor(kappa * median(V_{t-W..t-1}))`; `q_t = min(r_t, C_t)`; requires at least `m` prior sessions, else no allocation | end of session `t-1` | No |
| Realized-volume (RV) | `q_t = min(r_t, floor(alpha * V_t))` using the final `V_t` | after close of `t` | **Yes — permanently badged EX-POST**; never described as an executable daily algorithm |

### Blocked states

- `V_t` missing → `q_t = 0`, status `blocked:missing`. No silent fallback.
- `V_t == 0` (confirmed no-trade) → `q_t = 0` for HC, AT, RV (no supported
  liquidity). EW still proposes and raises a participation-breach warning.
- `q_t > alpha * V_t` (EW with thin sessions) → warning by default;
  configurable hard block.

### Pricing (modelling choice, not a fill)

- `reference_price_t` = session close under the chosen convention (default
  `close`). Labelled everywhere as a reference convention, not an observed
  fill price.
- `simulated_proceeds = sum(q_t * P_t)`.
- Arrival benchmark = reference price of the session preceding the first
  allocation (default `P_1` of the replay window as an alternative config).
- `slippage = simulated_proceeds - sum(q_t * P_arrival)`.
- Transaction costs: a separate configurable line item in bps applied to
  proceeds; never folded into slippage.
- No impact penalty in v1. Any later impact model must expose its formula and
  parameters and must not be described as empirically calibrated without
  evidence.
- "VWAP" may only be computed when the source supplies compatible traded value
  and volume. An average of daily closes is never called VWAP.

## 5. Engine as-of discipline (the invariant that matters)

The engine consumes an **as-of stream**: at decision time for session `t` it
can read sessions `1..t-1` and nothing else. This is a construction
constraint, not a convention. The critical test (Hypothesis property):
randomize every field of all sessions after `t` and assert that allocations
`q_1..q_t` are byte-identical to the unmodified run. Any future leak fails
loudly.

## 6. Stress scenarios are deterministic, not statistical

Layer C transforms are named, deliberately constructed scenarios
(`reduced_volume`, `consecutive_no_trade`, `missing_interruption`,
`volume_floor`, `participation_grid`, `trailing_window_grid`,
`max_horizon_cap`, `alternate_start_dates`). No invented scenario is ever
assigned a probability, and generated reports contain no probability language
for stress results. Every result row is tagged `observed` or `stress`.