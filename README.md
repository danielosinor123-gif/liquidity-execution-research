# Liquidity-Aware Execution Research Platform

A research tool that answers: **how does the way a hypothetical order is spread
across trading sessions affect its participation in market activity, remaining
position, and exposure to changing prices?**

Priority market: Nigerian equities (NGX). Ingestion is market-agnostic so that a
different licensed dataset can be substituted if Nigerian access is unsuitable.

## What this tool is not

- Not a fill predictor. Simulated allocations are **not** executable fills.
- Not a proceeds guarantee. Reference-price proceeds are a modelling choice.
- Not a manipulation detector.

Vocabulary is locked in code and UI: *simulated allocation*,
*reference-price-valued proceeds*, *ex-post scenario*.

## Status

Phase 2–4 delivered: synthetic research engine, notebook client, and the
interactive replay. Current phase: Phase 5 — licensed real-data integration
(NGX adapter), blocked on the external licensing decision by design. The
remaining Phase 3 work is rendering the report bundle in the notebook, which
reuses the same facade.

## Layout

- `liquidity/adapters/` — source readers producing canonical records
- `liquidity/snapshots/` — immutable raw payloads + retrieval manifests (sha256)
- `liquidity/validation/` — schema, units, calendar, duplicate/gap/contradiction detection
- `liquidity/dataset/` — normalization to a versioned analytical dataset
- `liquidity/descriptive/` — Layer A liquidity measures
- `liquidity/policies/` — Layer B allocation policies
- `liquidity/engine/` — replay loop over an explicit as-of stream
- `liquidity/stress/` — Layer C deterministic scenario transforms
- `liquidity/report/` — notebook and report generation
- `app/` — thin Streamlit interface (Phase 4)
- `notebook/` — inspectable research companion (same engine, no reimplementation)
- `tests/` — pytest + Hypothesis suite

## Development

```
pip install -e ".[dev]"
python -m pytest -q
python scripts/build_demo_dataset.py
python scripts/demo_probe.py

# Phase 4 — interactive replay (5 screens: setup, explorer, replay, comparison, evidence)
streamlit run app/streamlit_app.py
```

402 tests, all green. The demo dataset is synthetic (52 sessions); on it all
four policies are **incomplete** and their residuals are always displayed —
that is the design (ADR-4), not a defect. See `docs/` for the frozen
contracts, the synthetic dataset specification, the decision log (ADRs), the
Layer A measure catalogue, the demo walkthrough, and the runbook. The as-of
leakage property test is the engine's definition of done (ADR-8).