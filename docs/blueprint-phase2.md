# Architecture Blueprint — Phase 2 Vertical Slice

## 1. Layering rules (enforced by review, not hope)

- Only `liquidity/dataset/models.py` and `liquidity/exact.py` may import the stdlib alone. `dataset/models.py` must NOT import pandas: Parquet/DataFrame conversion lives entirely in `dataset/serialize.py`.
- Money/shares/ratios stay integer- or Fraction-typed end-to-end. `report/canonical.to_canonical_dict` walks the result graph and raises `CanonicalFloatError` on any float.
- As-of discipline is enforced by construction: (a) policies receive value objects (`SessionObservation`), never a dataset handle; (b) the engine's `AsOfGuard` exposes only `prefix(t-1)` and records every `reveal(t)`; (c) the property test randomizes all data after `t`.
- One engine, two consumers: `liquidity/pipeline.py` is the ONLY public entry point for `notebook/` and `app/`. The byte-identity test compares a fresh build against a parquet round-trip and asserts identical canonical bytes.
- Deterministic ids: `dataset_id` hashes sessions + calendar version + engine version (never wall-clock). `request_id`/`result_id` hash canonical bytes. Timestamps live only in manifests.
- Blocked states are classified by the engine, not the policy. Each policy carries `halts_on_confirmed_no_trade` (False only for EW).
- Pricing is engine-level, uniform across policies.
- EW schedule expiry is literal (ADR-1): a blocked session's allocation is forfeited, never rolled forward.
- No numpy RNG anywhere: seeded `random.Random` only, independent streams for prices vs volumes.
- Stress results never carry probability language; `report/vocabulary.check_report_text` lints rendered text and the lint is a test.

## 2. Module interfaces (frozen signatures — implement verbatim)

### exact.py (EXISTS — frozen, do not edit)
`floor_div(num, den)`, `round_half_up(Fraction) -> int`, `median_fraction(seq) -> Fraction|None`, `participation_ratio(allocated, volume) -> Fraction|None`, `fraction_to_str/fraction_from_str` (rejects "3.5"), `exceeds_alpha(allocated, volume, alpha) -> bool` (volume None or <=0 with allocated>0 -> True).

### policies/ (EXISTS — frozen, do not edit)
`BlockCode` texts: blocked:missing, blocked:no_trade, blocked:suspended, blocked:insufficient_history, blocked:breach. `PolicyParams(policy_id, alpha=1/10, kappa=1/10, window=5, min_prior=1, sessions=30, hard_block_on_breach=False, version="1.0")`. `SessionObservation(session_index, session_date, volume_shares, close_kobo, quality_flags, usable)`. `DecisionInput(t, remaining, prior, pre_start_capacity, schedule)`. `ExPostInput(t, remaining, final_volume, quality_flags)`. `PolicyDecision(allocated_shares, block, advisories, capacity_used)`. `POLICY_REGISTRY = {"EW","HC","AT","RV"}`. `build_equal_share_schedule(order_shares, sessions)`, `trailing_capacity(prior, window, min_prior, kappa) -> (capacity|None, sample_size)`.

### dataset/models.py (EXISTS — frozen, do not edit)
`SessionRecord(instrument_id, session_date, calendar_id, timezone, open_kobo, high_kobo, low_kobo, close_kobo, raw_close_kobo, volume_shares, deals_count, traded_value_kobo, adjustment_factor: Fraction, quality_flags: tuple, source_ref, snapshot_id)` + `.canonical_dict()`. `Exclusion(instrument_id, session_date, field, reason_code, policy, detail)`. `DatasetManifest(manifest_version, dataset_id, engine_version, provider, underlying_source, adapter_id, adapter_version, snapshot_ids, retrieval_started_utc, retrieval_finished_utc, calendar_id, calendar_version, adjustment_basis, units, per_instrument_date_ranges, exclusions, licensing_mode, row_count, derived_from)` + `.canonical_dict()`. `AnalyticalDataset(instrument_id, calendar_id, calendar_version, sessions, manifest, schema_version)` + `.session_count/.date_range/.index_of()/.sessions_before(index)/.rows_usable()`. `compute_dataset_id(sessions, calendar_version, engine_version)`.

### adapters/base.py
```python
@dataclass(frozen=True)
class FetchRequest: provider: str; instrument_ids: tuple[str, ...]; start: date; end: date
@dataclass(frozen=True)
class SourcePayload: raw_bytes: bytes; media_type: str; encoding: str; uri: str; provider: str; underlying_source: str; license_tier: str
@dataclass(frozen=True)
class CanonicalRow:  # pre-normalization; same fields as SessionRecord but raw, un-validated
    instrument_id: str; session_date: date; open_kobo: int | None; high_kobo: int | None; low_kobo: int | None; close_kobo: int | None
    volume_shares: int | None; deals_count: int | None; traded_value_kobo: int | None
    original_instrument_id: str = ""   # original identifiers preserved
class SourceAdapter(Protocol):
    adapter_id: str; adapter_version: str
    def fetch(self, request: FetchRequest) -> SourcePayload: ...
    def parse(self, payload: SourcePayload) -> Iterator[CanonicalRow]: ...
    def licensing_mode(self) -> str: ...
```

### adapters/synthetic.py
`SyntheticProfile(str, Enum): DEMO, SPLIT_ADJUSTED, SPLIT_ADJUSTED_CORRUPT_PRICE_ONLY, SPLIT_ADJUSTED_CORRUPT_VALUE_STALE`. `SyntheticAdapter(profile=DEMO)` returns CSV bytes; seeded `random.Random` streams (volumes vs prices independent), sigma=0.25, seed=20260101. DEMO profile: 12 pre-start sessions (~1.8M, lognormal) + 40 replay sessions per docs/synthetic-dataset-spec.md: t1-10 2.0M central; t11-20 decline 2.0M->0.4M linear; t21-24 exactly 0 (flag zero_volume); t25 6.0M; t26 volume=None (flag missing_row); t27-40 recovery 0.3M->0.9M. Prices per spec (start 1200 kobo, rise to 1320 through decline, held flat 1320 during no-trade run flagged stale, 1410 at spike, price withheld on missing session, fade to 1260). SPLIT_ADJUSTED profile adds a 2-for-1 split boundary with adjustment_factor propagated consistently to close/raw_close/volume/traded_value (accepted by validation). The two CORRUPT profiles each break exactly one field's adjustment (rejection demos). `parse()` yields CanonicalRow records with quality flags attached and source_ref="synthetic://<profile>/<session>", snapshot_id set by ingest.

### adapters/csv_source.py
Market-agnostic reference adapter over a CSV file path (columns: instrument_id, session_date, close_kobo, volume_shares optional...). Proves ingestion is not NGX-specific.

### snapshots/
`Snapshot(snapshot_id="snap:<sha256hex>", provider, underlying_source, retrieved_at_utc, sha256, byte_length, encoding, uri, license_tier, licensing_mode, raw_media_type)`. `SnapshotStore(root)` write-once (second write with different bytes raises), read, verify (re-hash compare), manifest at `data/snapshots/<sha[:2]>/<sha>.manifest.json` canonical JSON. `sha256_bytes`, `sha256_file`. `snapshots/ingest.py: ingest(adapter, request, store) -> (Snapshot, tuple[CanonicalRow, ...])` — fetch, hash, write snapshot, parse.

### dataset/serialize.py
`COLUMN_SPEC` canonical column order + dtype names ("Int64","string","datetime64[ns]"). `to_frame(dataset)`, `from_frame(frame, manifest)` (asserts dtypes exactly; raises SchemaError on float money), `write_parquet(dataset, path) -> sha256`, `read_parquet(path)`, `rational_to_int_columns(Fraction) -> (num, den)`, `int_columns_to_rational(num, den)`. Nullable Int64 round-trips null != 0; float->Int64 cast must raise.

### validation/
`Severity(INFO, WARNING, ERROR, REJECTION)`. `ValidationIssue(code, severity, instrument_id, session_date, field, detail)`. `ValidationReport(issues, rows, exclusions) + .blocking()`. `SessionsCalendar` protocol (calendar_id, calendar_version, is_session(day), sessions_between(start,end), next_session(day)); `NGXLikeCalendar` Mon-Fri no holidays (injected placeholder). `validate(rows, calendar, options) -> ValidationReport`: schema/units/duplicate/calendar-gap (recorded never filled)/future-dated/contradiction (high<low). `check_adjustment_basis(rows, declared_basis, declared_units)`: for a split factor f at boundary B compare price_ratio close[B-1]/close[B] (~f), volume_ratio volume[B]/volume[B-1] (~f when volume adjusted), value_ratio value[B]/value[B-1] (~1 when value adjusted), plus per-row close == round_half_up(raw_close * adjustment_factor); outside ±40% band -> REJECTION naming field + boundary + expected/observed, BEFORE any policy runs. `detect_unit_conflict(rows, units)`. `Exclusion` ledger rows appended with reason_code.

### engine/models.py
`PriceConvention(CLOSE, RAW_CLOSE)`. `ArrivalBasis(PRECEDING_FIRST_ALLOCATION default, FIRST_REPLAY_SESSION, LAST_PRE_START_SESSION)`. `ReplayRequest(instrument_id, order_shares, horizon_sessions, start_session_date, policy: PolicyParams, price_convention, arrival_basis, transaction_cost_bps: Fraction|None, scenario_tag="observed", scenario_id) + .request_id (sha256 canonical)`. `ReplayRow(session_index, session_date, volume_shares, reference_price_kobo, allocated_shares, remaining_before, remaining_after, block_code, advisories, participation: Fraction|None, capacity_used, quality_flags, scenario_tag)`. `ArrivalBenchmark(basis, session_date, price_kobo)`. `ReplayResult(result_id, request_id, instrument_id, policy_id, policy_version, ex_post, order_shares, horizon_sessions, start_session_date, arrival, rows, allocated_total, residual_shares, completion_session_index, completion_session_date, complete, simulated_proceeds_kobo, arrival_benchmark_proceeds_kobo, slippage_kobo, transaction_cost_kobo, residual_notional_kobo, breach_session_count, blocked_session_count, scenario_tag, dataset_id, engine_version, calendar_version)`.

### engine/replay.py
`replay(dataset, request) -> ReplayResult`, `replay_all(dataset, requests)`. Errors: `AsOfViolation`, `InsufficientPreStartData` (HC empty pre-start — never a silent fallback), `ArrivalPriceUnavailable`, `ValuationGapError` (q_t>0 with missing reference price). Loop per t in fixed order: (1) obs = guard.reveal(t); (2) block = classify(obs, policy.halts_on_confirmed_no_trade); (3) build DecisionInput (prior = sessions 1..t-1 as SessionObservation) or ExPostInput for RV; (4) policy decides; (5) effective = block or decision.block; q_t = 0 if effective else min(r_t, decision.allocated_shares); (6) exceeds_alpha(q_t, V_t, alpha) -> advisory participation_breach (+ q_t=0 when hard_block_on_breach); (7) participation = participation_ratio(q_t, V_t) if obs.usable and V_t and V_t>0 else None (never 0); (8) q_t>0 and reference price None -> raise ValuationGapError; (9) r_{t+1} = r_t - q_t; proceeds += q_t*P_t; (10) after loop: complete = residual==0; completion = first t with r_{t+1}==0 or None; residual always populated. Pre-start: EW builds schedule via build_equal_share_schedule (needs order_shares + S); HC computes floor(kappa*median(non-null pre-start volumes)) or raises InsufficientPreStartData; AT uses decision.prior only.

### descriptive/
`MissingPolicy(EXCLUDE_AND_COUNT, NULL_WHEN_ABSENT, BREAK_RUN, REQUIRED)`. `Measure(measure_id, definition, denominator, window, missing_policy, value, numerator, sample_size, detail)`. `DescriptiveReport(dataset_id, measures)`. `describe_dataset(dataset, measure_ids=None) -> DescriptiveReport`. `MEASURE_REGISTRY` with all 11: session_coverage, zero_volume_run_count, zero_volume_run_lengths, volume_percentiles (p25/p50/p75/p90/p99; population excludes null AND zero, reports both counts), rolling_median_volume (window-explicit, uses exact.median_fraction), volume_distribution (bins), traded_value_coverage, deals_coverage, implied_average_price_kobo (null UNLESS traded value AND volume both supplied — the only VWAP-like number permitted), price_freshness_sessions, flag_census, corporate_action_annotations. Every measure carries definition/denominator/window/missing_policy (test enforces non-empty).

### stress/
`reduced_volume(ds, multiplier)` floor(V*m), None->None, 0->0. `volume_floor(ds, floor_shares)`. `consecutive_no_trade(ds, start_session_date, count)` (flags zero_volume, never touches price). `missing_interruption(ds, session_date)` (price untouched). `participation_grid(base, alphas)`, `trailing_window_grid(base, windows, min_priors)`, `max_horizon_cap(base, horizons)`, `alternate_start_dates(base, start_session_dates)` -> list[ReplayRequest] with scenario_tag="stress". Transforms return NEW immutable datasets, appending flags (never removing), lineage in manifest.derived_from.

### report/
`to_canonical_dict(obj)` (raises CanonicalFloatError on float), `canonical_bytes` (json sort_keys, separators=(",",":"), ensure_ascii=True), `canonical_sha256`. `check_report_text(text) -> list[str]` (vocabulary lint; forbidden: probability language for stress, "guaranteed", "predicted fill", "VWAP" unless source supplied traded value; required in RV results: "ex-post scenario"). `render_bundle(results, descriptive) -> ReportBundle(canonical_bytes, markdown, figures)`. `allocation_ladder_figure(result) -> plotly.Figure` (participation gaps stay gaps, never 0).

### pipeline.py (single facade)
`build_synthetic_dataset(profile=DEMO, snapshot_root, seed=20260101, sigma=Fraction(1,4)) -> DatasetBuildResult(dataset, manifest, validation_report)`, `load_dataset(path)`, `describe(dataset, measure_ids=None)`, `run_policies(dataset, params=None, **overrides) -> tuple[ReplayResult, ...]` (default params = EW/HC/AT/RV demo config), `run_scenarios(dataset, requests)`, `render_bundle(results, descriptive)`.

## 3. Data flow
adapters -> snapshots (sha256 write-once) -> validation (flags + exclusions) -> dataset builder (+ serialize parquet) -> engine (as-of guarded) -> descriptive/stress -> report/canonical -> pipeline -> notebook/app.

## 4. Test gates (per file)
1. test_exact + test_policies GREEN (done).
2. snapshots + adapters: byte-identical payload sha256 for same seed; 6-stage table exact (4 zero sessions, one None, one 6.0M spike); write-once enforcement; tamper detection.
3. dataset roundtrip: dataclass->frame->parquet->dataclass identity; null vs 0 preserved; dataset_id stable across builds.
4. validation: float money REJECTION; duplicate REJECTION; gaps recorded not filled; both corrupt split profiles rejected before policy execution.
5. engine: blocked 3x3 matrix {missing, zero, suspended} q_t=0, correct BlockCode, participation None never 0; pricing: slippage and transaction costs separate fields; arrival bases; ValuationGapError; residual always non-null when incomplete.
6. **test_engine_asof.py (CRITICAL, ships before steps 7+): Hypothesis >=100 examples — after any session t randomize EVERY field of all later sessions (volumes, prices, flags, dates) via tests/mutators.py, assert canonical_bytes(rows[:t]) and allocation vector q_1..q_t byte-identical to the unmodified run, separately for EW/HC/AT/RV. Plus AsOfGuard.reveal records exactly [1..T] with no repeat/skip; LeakTripwire (raises on index >= t) raises nothing. Any future leak fails loudly.**
7. descriptive: every measure has non-empty definition/denominator/window/missing_policy; zero-runs break at missing; implied average price null without traded value.
8. stress: transforms return new immutable datasets, append flags never remove, never touch prices; every stress result scenario_tag=="stress"; vocabulary lint clean.
9. report: two results from different build paths byte-identical; float raises CanonicalFloatError; markdown has locked vocabulary, no forbidden term.
10. integration: end-to-end adapter->snapshot->validation->dataset->describe->4 policies->bundle; notebook/app import only liquidity.pipeline.
11. golden: hand-reviewed frozen canonical_sha256 for the 4 policies + both rejection messages.