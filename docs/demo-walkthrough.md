# Demo Walkthrough — Phase 2 (maps spec section 8 to engine behavior)

Each beat names the engine mechanism that produces it. All outcomes below are
the ADR-verified expectations for the frozen demo configuration
(N = 8,000,000, T = 40, per docs/decisions.md).

## Opening question
"Which of the four policies completes the order?" — asked BEFORE the replay.
Recorded answer: **none fully** (ADR-4). EW 96.7% · HC 89.6% · RV 57.2% ·
AT 50.7% allocated; every policy leaves a residual, and the residual is always
shown next to any proceeds figure.

## Beat 1 — EW proposes through the decline
Mechanism: EW's schedule is fixed pre-start (floor(N/S)), volume-blind; the
engine flags `participation_breach` whenever q_t exceeds alpha*V_t as activity
falls. Visible: breach count climbing during sessions 11-20; proposals into
sessions 21-24 are unsupported (q_t > 0 proposed into zero volume).

## Beat 2 — AT responds only from preceding observations
Mechanism: `C_t = floor(kappa * median(V_{t-W..t-1}))`, nulls excluded, zeros
included (ADR-3). Visible: capacity decaying over the decline; ADR-7 wording —
AT still allocates ~49k at t=22 and ~44k at t=23 from pre-run volumes and is
blocked from t=24. State the trade-off: lower assumed participation leaves more
shares outstanding.

## Beat 3 — the no-trade run stops positions (for HC and RV exactly)
Mechanism: engine classifies `blocked:no_trade` and zeroes q_t for halting
policies. Visible: HC and RV flat through sessions 21-24 with block codes
recorded; EW's continuing proposals are breach-flagged; no policy invents
liquidity.

## Beat 4 — the spike does not prove access
Mechanism: AT's W=5 median at t=25-27 still contains post-run zeros, so the
6.0M session is invisible to a robust statistic; HC's capacity is frozen from
pre-start history; only RV (badged EX-POST) would have used it, and using the
final daily volume is exactly what "not an executable daily algorithm" means.

## Beat 5 — the missing session flags or pauses
Mechanism: `volume_shares = None` -> `blocked:missing`, q_t = 0, participation
= None (never 0). Visible: the session row shows missing-row status; the chart
leaves a gap, not a zero bar. The engine never treats missing as inactive.

## Beat 6 — comparison and the one-parameter change
Visible: allocation/remaining curves, residuals, reference-price proceeds
(close basis, labelled as convention), slippage vs the LAST_PRE_START_SESSION
arrival price (ADR-2, explicit in the request). Then the deterministic stress
pull: `max_horizon_cap` sweep (shorter horizons) and `participation_grid`
(alpha changes) re-run the SAME observed period. Results are tagged `observed`
vs `stress`. No probabilities are attached to any stress scenario (contract 6).

## Second demo — adjustment-basis mismatch rejection
Mechanism: validation's `check_adjustment_basis` boundary-ratio test fires a
REJECTION naming field + boundary + expected/observed ratio before any policy
runs (SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY breaks the volume side;
SPLIT_ADJUSTED_CORRUPT_VALUE_STALE breaks traded value). SPLIT_ADJUSTED passes.
The lesson: the platform refuses an experiment whose inputs are inconsistent
rather than producing confident nonsense.

## Reviewer comprehension check (spec section 11)
A reviewer must be able to state, unaided: (1) which numbers are observed,
(2) which are simulated allocations, (3) which policy used information it could
not have had at decision time (RV), and (4) why an incomplete order is not a
successful one.