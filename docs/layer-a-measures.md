# Layer A — Descriptive Measure Catalogue

Every measure carries its definition, denominator, source window and
missing-data policy; the renderer shows all four next to the value. This file is
the human-readable catalogue; `liquidity/descriptive/measures.py` holds the
registry and a test enforces that every entry ships non-empty prose.

| Measure | Definition | Denominator | Window | Missing policy |
|---|---|---|---|---|
| `session_coverage` | Sessions present as a fraction of calendar sessions spanning the dataset's first..last dates; gaps are reported, never filled | calendar sessions in range | whole dataset | null when absent |
| `zero_volume_run_count` | Count of maximal runs of consecutive `volume == 0` sessions; a missing session **breaks** a run | n/a (a count) | whole dataset | break run |
| `zero_volume_run_lengths` | Length in sessions of each such run, in order | n/a | whole dataset | break run |
| `volume_percentiles` | Exact p25/p50/p75/p90/p99 of supplied positive volumes (Fraction linear interpolation); nulls and zeros excluded, both counts reported | supplied positive volumes | whole dataset | exclude and count |
| `rolling_median_volume` | Median of the 5 sessions **strictly preceding** each session, via `exact.median_fraction`; nulls excluded, confirmed zeros included, per-window sample size reported | non-null volumes in the trailing window | 5 sessions preceding each session | exclude and count |
| `volume_distribution` | Histogram over fixed 1,000,000-share edges with an unbounded top bin; nulls and zeros reported outside the histogram body | supplied positive volumes | whole dataset | exclude and count |
| `traded_value_coverage` | Fraction of sessions supplying `traded_value_kobo`; an absent value is never treated as zero | sessions in dataset | whole dataset | null when absent |
| `deals_coverage` | Fraction of sessions supplying `deals_count` | sessions in dataset | whole dataset | null when absent |
| `implied_average_price_kobo` | Supplied traded value ÷ supplied volume, over rows where **both** exist; **null otherwise**. Stated as an implied average of supplied data, never as a VWAP benchmark | rows with both fields | whole dataset | null when absent |
| `price_freshness_sessions` | Sessions since the last close change; unchanged-close (stale) runs counted and bounded; a withheld price breaks a run | n/a | whole dataset | break run |
| `flag_census` | Sessions per quality flag, plus per-session rows; flags are additive and never removed | sessions in dataset | whole dataset | exclude and count |
| `corporate_action_annotations` | Per-session annotations for `adjustment_factor != 1`: adjusted close, raw close, factor, source ref | annotated sessions | whole dataset | required |

## Notes

- The rolling median is **as-of**: its window contains only sessions strictly
  preceding the session being described, so a measure can never see the future
  (same discipline as the replay engine).
- `missing` (no row / null volume) and `zero` (confirmed no-trade) are different
  facts everywhere in this catalogue; no measure conflates them.
- Percentiles use exact rational arithmetic; values are `Fraction`s and only
  become floats at render time.