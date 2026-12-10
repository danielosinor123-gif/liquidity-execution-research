# Runbook

## Environment

Python 3.11+, dependencies via `pip install -e ".[dev]"` (pytest, hypothesis).
Everything runs from the repository root.

## Build the demo dataset

```
python scripts/build_demo_dataset.py
```

Writes `data/work/demo.parquet` + a manifest JSON through the facade
(`liquidity.pipeline`). Snapshots are content-addressed under `data/snapshots`
(write-once, sha256); re-running is idempotent — the first capture's manifest
wins. Override the store root with `LIQUIDITY_SNAPSHOT_ROOT`.

Expected: 52 rows (12 pre-start + 40 replay), dataset id
`ds:698676b0f7507f3d9f0d95af959c8167c8fdcbe2de08221da767236b4e298b6a`,
licensing mode `demonstration_permitted` (synthetic data).

## Run the suite

```
python -m pytest -q
```

The as-of leakage property test (`tests/test_engine_asof.py`) is the phase's
definition of done for the engine: it randomizes every field of all sessions
after `t` and asserts the allocations `q_1..q_t` are byte-identical to the
unmodified run, separately per policy. It must pass before anything downstream
ships (ADR-8).

## Freeze / re-freeze golden values

```
python scripts/freeze_golden.py
```

Runs the four demo policies, prints per-policy allocated / residual / reference
proceeds plus the canonical sha256, and writes
`tests/golden/demo_outcomes.json`. **A human reviews the printed table before
trusting the file.** Auto-freezing without review hides drift (blueprint step
10). As frozen on the demo dataset:

| Policy | Allocated | Residual | Complete | Blocked | Breach | Proceeds (kobo) |
|---|---|---|---|---|---|---|
| EW | 7,733,334 | 266,666 | no | 1 | 25 | 9,919,200,174 |
| HC | 7,169,225 | 830,775 | no | 5 | 28 | 9,217,984,670 |
| AT | 4,072,139 | 3,927,861 | no | 6 | 20 | 5,094,193,676 |
| RV | 4,574,651 | 3,425,349 | no | 5 | 0 | 5,814,652,267 |

All four are **incomplete** by design (ADR-4): the demo's question is "which
policy completes?" and the honest answer is "none fully" — residuals are always
displayed. EW and HC allocations match an independent re-implementation of the
frozen formulas from architecture review, which is why they were accepted.

## Demo runs

```
python scripts/demo_probe.py          # one-line-per-policy summary
```

or open `notebook/phase2_demo.ipynb` (imports only `liquidity.pipeline`; the
integration test greps for violations).

## Licensing modes

`internal_research_only` vs `demonstration_permitted` is recorded per manifest.
The synthetic adapter is `demonstration_permitted`. Real-data adapters must carry
their provider's terms through the snapshot manifest; an experiment whose data
rights are unknown should refuse to render a shareable report rather than
silently assuming permission.

## Vocabulary rules (enforced by tests, not by hope)

Locked terms: **simulated allocation**, **reference-price-valued proceeds**,
**ex-post scenario**. Never: "fill", "target", "guaranteed", "predicted fill",
"VWAP" (unless the source supplies compatible traded value and volume), or any
probability language attached to a constructed stress scenario. The report
renderer lints its own output before returning (`check_report_text`) and raises
if it violates the vocabulary.

## Stress and uncertainty (Layer C)

Deterministic, named transforms only: `reduced_volume`, `volume_floor`,
`consecutive_no_trade`, `missing_interruption`; parameter sweeps
(`participation_grid`, `trailing_window_grid`, `max_horizon_cap`,
`alternate_start_dates`, `order_size_grid`). Every stress result is tagged
`stress`, never mixed with observed history, and never carries a probability.