# Liquidity-Aware Execution Research

Replaying **hypothetical order-execution policies** against a versioned historical record — how the way a hypothetical order is spread across sessions changes its participation in market activity, its residual position, and its exposure to changing prices. Same discipline as the credit-risk project: a complete, verifiable walk from raw records to an interactive replay, with the honesty rules (what the data cannot say) enforced by tests, not by prose.

**The headline result, ready to be argued with:** on the demo dataset, **none of the four policies completes** an 8,000,000-share order over 40 sessions — EW leaves 266,666 · HC 830,775 · AT 3,927,861 · RV 3,425,349 — and the platform always displays the residual next to the reference-price proceeds. The schedule that finishes soonest (EW) is the one most willing to assume liquidity it cannot see.

## Results

| Policy | Allocated | Residual | Complete | Blocked sessions | Breach sessions | Reference proceeds (kobo) |
| --- | --- | --- | --- | --- | --- | --- |
| EW — equal-share | 7,733,334 | 266,666 | no | 1 | 25 | 9,919,200,174 |
| HC — historical-capacity | 7,169,225 | 830,775 | no | 5 | 28 | 9,217,984,670 |
| AT — adaptive trailing | 4,072,139 | 3,927,861 | no | 6 | 20 | 5,094,193,676 |
| RV — realized-volume (**ex-post scenario**) | 4,574,651 | 3,425,349 | no | 5 | 0 | 5,814,652,267 |

Arrival benchmark: last pre-start session, ₦12.00 (ADR-2, explicit in every request). EW/HC allocations match an independent re-implementation of the frozen formulas — that cross-check is why these values were accepted into `tests/golden/demo_outcomes.json`. Reference-price proceeds are a pricing convention applied uniformly, **not observed execution**.

## Repository structure

```
├── notebooks/
│   ├── 01_liquidity_exploration.ipynb        # Part 1: provenance, data quality, Layer A measures
│   ├── 02_execution_replay.ipynb             # Part 2: the four policies, the replay, divergence
│   └── 03_uncertainty_and_evidence.ipynb     # Part 3: deterministic stress, refusal demo, evidence
├── app/
│   └── app.py                                # Part 4: Streamlit replay (5 screens)
├── src/
│   ├── run_notebook.py   check_notebook.py   # headless execution + verification
│   ├── show_nb02_results.py                  # the numbers behind Part 2's claims
│   ├── show_demo_summary.py                  # the numbers behind the results table
│   ├── build_demo_dataset.py                 # versioned dataset -> data/work/demo.parquet
│   └── freeze_golden.py                       # freeze (and review) the golden outcomes
├── liquidity/                                # the engine: adapters -> snapshots -> validation ->
│                                             # dataset -> engine -> descriptive/stress -> report
├── tests/                                    # 403 tests incl. the as-of leakage property test
├── data/snapshots/                           # content-addressed write-once snapshots (git-ignored)
├── README.md  report.md  requirements.txt
└── docs/                                     # frozen contracts, ADRs, dataset spec, runbook, walkthrough
```

## How to run

```
pip install -r requirements.txt          # Python 3.11+ was used

# 1. Verify the engine (403 pass, 1 expected skip — the Phase-4 app guard):
python -m pytest -q

# 2. Run the notebooks headlessly, in order (~30-60s each):
python src/run_notebook.py notebooks/01_liquidity_exploration.ipynb
python src/run_notebook.py notebooks/02_execution_replay.ipynb
python src/run_notebook.py notebooks/03_uncertainty_and_evidence.ipynb

# 3. Verify (every cell executed, zero error outputs):
python src/check_notebook.py notebooks/01_liquidity_exploration.ipynb
python src/check_notebook.py notebooks/02_execution_replay.ipynb
python src/check_notebook.py notebooks/03_uncertainty_and_evidence.ipynb

# 4. The numbers behind the results table:
python src/show_demo_summary.py

# 5. The interactive replay (5 screens):
python -m streamlit run app/app.py
```

## Key decisions (and the evidence behind each)

| Decision | Why |
| --- | --- |
| **Missing volume ≠ zero volume**, enforced end to end | a missing row and a confirmed no-trade session are different facts; forward-filling either would invent liquidity (or its absence). The demo's missing session stays a gap — in the data, the chart, and the replay |
| The as-of rule is enforced by construction, and proved | policies receive value objects, never the dataset; `AsOfGuard` hands out sessions one at a time; and a Hypothesis property test randomizes every field of every session after `t` and asserts `q_1..q_t` byte-identical. A leak fails in at least two of the three layers |
| EW schedule expiry is literal (ADR-1) | a blocked session's allocation is forfeited, never rolled forward. Verified effect: EW ends at 7,733,334 of 8,000,000 with residual 266,666 — a silent rollover would have hidden the no-trade run |
| AT's median excludes nulls, includes zeros (ADR-3) | so the trailing median collapses through the no-trade run and the single 6.0M spike is *invisible* to it (median of `{0,0,0,0,6M}` is 0) — the demo's lesson that loud sessions prove nothing about access |
| RV is permanently badged an **ex-post scenario** | it consumes each session's final volume, knowable only after the close; the badge is in the result object, the markdown report, the notebook, and the UI — not just the docs |
| All four policies are left **incomplete** (ADR-4) | the brief forbids calling an incomplete order successful; keeping N = 8,000,000 exercises the residual-display rule maximally, and the N-sweep provides the "change one parameter" beat |
| Adjustment-basis mismatch **rejects the experiment** | the ratio test rejects a field at the boundary before any policy runs (verified: both corrupt profiles blocked, the clean profile accepted) — the platform refuses inconsistent inputs instead of producing confident nonsense |
| Money is integer kobo, shares are whole, ratios are `Fraction` | exact arithmetic end to end; `to_canonical_dict` raises on any float at any depth, and a test proves a float cannot slip through a vendor `canonical_dict` hook |
| One facade, two clients | notebook and app import only `liquidity.pipeline`; the integration test greps both for direct layer imports |
| Real NGX data is **not** used anywhere | no Nigerian source is cleared for these calculations or a public demonstration; Phase 5 is blocked on that external decision by design, and the synthetic adapter carries `demonstration_permitted` |

## What is committed, and why

- **Golden outcomes** (`tests/golden/demo_outcomes.json`) — committed, hand-reviewed at freeze time; `test_golden_demo.py` re-derives them and fails on drift. The EW/HC values were cross-validated against an independent re-implementation before acceptance.
- **`report.md`** — a rendered report bundle from the current engine, committed so the output format is inspectable without running anything.
- **Snapshots** — *not* committed (git-ignored, content-addressed under `data/snapshots`): regenerated identically from the seed. `build_demo_dataset.py` materializes the Parquet dataset to `data/work/` on demand.
- **Synthetic data** — committed as *code* (the seeded generator), not as bytes: same seed, same bytes, same `dataset_id`.

## Deploy to Streamlit Cloud

1. Push this repository to GitHub (done).
2. On [share.streamlit.org](https://share.streamlit.org): New app → repository / branch `main` / main file `app/app.py` → Deploy.
3. The app needs only the repo itself: the dataset is built from the seeded generator on first run (cached per-session), no external data or model artifacts.

## Environment quirks (learned the hard way)

- Notebooks are executed with **nbclient** (`src/run_notebook.py`), which names the failing cell; bare `jupyter execute` hides it.
- The as-of leakage test is Hypothesis-heavy and slow (hundreds of randomized runs): budget a few minutes for the full suite on this machine, or run `pytest tests/test_engine_asof.py` alone for just that gate.
- The snapshot store is write-once and content-addressed: re-running a build with the same seed is idempotent (the first capture's manifest wins), so never edit files under `data/snapshots` by hand.
- `python -m pytest` requires no install step (`pythonpath` is set in `pyproject.toml`); an editable install is still recommended for the scripts.
- PowerShell will mangle inline f-strings in `python -c "..."` — put anything non-trivial in a file under `src/` (that is how this repo's scripts exist).

## About

Replay hypothetical order-execution policies over versioned market data: as-of-disciplined engine, four allocation policies, liquidity explorer, stress pulls, and a Streamlit replay — synthetic-data only until NGX licensing closes.