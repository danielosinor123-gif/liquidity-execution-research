# Phase 2 Decision Log (ADRs)

## ADR-1 — EW schedule expiry is literal; forfeited allocations are never rolled forward
The EW schedule is exactly `S` sessions. When a session inside the schedule is
blocked (confirmed no-trade for HC/AT/RV; missing volume for all policies), that
session's allocation is forfeited. **Verified effect on the demo dataset:** EW
allocates 7,733,334 of 8,000,000 shares and is INCOMPLETE with residual 266,666
— not "completes at session 30". Rationale: a silent rollover would let EW
recover a blocked session by doubling up later, which quietly weakens the
no-trade demonstration and makes the policy's ignore-volume posture invisible.

## ADR-2 — Three arrival bases, explicit in every request
`PRECEDING_FIRST_ALLOCATION` (default, contract literal: reference price of the
session preceding the first allocation), `FIRST_REPLAY_SESSION` (P_1 of the
replay window), `LAST_PRE_START_SESSION` (demo baseline). The demo config sets
`LAST_PRE_START_SESSION` explicitly so the choice is auditable rather than
implicit.

## ADR-3 — AT median population: nulls excluded, confirmed zeros included
The trailing window for AT keeps every confirmed-zero volume and drops only
null (missing) sessions; the denominator is the count of non-null sessions.
Verified effect: AT's W=5 median collapses to 0 as the no-trade run enters the
window, so the single 6.0M spike is invisible to AT (robust statistic) — that
is the intended demonstration of "high daily volume does not prove access".

## ADR-4 — Demo narrative rewritten: no policy completes, and that is the point
Keep N = 8,000,000 and T = 40. All four policies are INCOMPLETE
(EW 96.7%, HC 89.6%, RV 57.2%, AT 50.7%). The demo's opening question becomes
"which policy completes?" → **answer: none fully** → the viewer sees residuals,
residual notional, and why each stalled. The "change one parameter and replay"
beat is delivered by an N-sensitivity sweep (`max_horizon_cap` /
`participation_grid`), where smaller orders do complete under some policies.
This maximizes the brief's "do not call incomplete orders successful" rule
instead of dodging it.

## ADR-5 — HC demo capacity is the computed value, not the illustrative one
The pre-start median is 2,048,352 (lognormal σ=0.25 around ~1.8M), so
C = 204,835 shares/day — not the "180,000" in the original spec prose. The
generator stays spec-faithful; the prose and the golden file carry the computed
value.

## ADR-6 — RV is not "completes around session 16"
Verified: RV allocates ≈ 4,574,437 (57.2%) — incomplete, residual ≈ 3.43M.
Prose corrected.

## ADR-7 — Beat 4 wording made literal
HC holds exactly flat through the no-trade run (t=21-24); RV likewise. AT
decays over its window: it allocates ≈49k at t=22 and ≈44k at t=23 from
pre-run volumes and is blocked from t=24. We do NOT add an un-contracted
"previous session was no-trade" rule to AT. EW's proposals through the run are
unsupported and breach-flagged. Beat 4 says exactly that.

## ADR-8 — AS-OF discipline gates everything downstream
The leakage property test (step 7 of the build order) must pass before
descriptive, stress, or report work ships. An as-of leak would invalidate every
measure and scenario built on top of it.