"""The single public facade of the Liquidity-Aware Execution Research Platform.

**One engine, two consumers.** ``notebook/`` and ``app/`` import this module and
nothing else from ``liquidity`` (docs/blueprint-phase2.md section 1). A caller
here never touches the engine, the adapter, the snapshot store, or the report
layer directly, so the layering rules are enforced by construction rather than by
convention.

The data flow behind the facade is fixed:

    adapters -> snapshots.ingest -> validation.validate -> dataset.builder
        -> engine (as-of guarded) -> descriptive / stress -> report -> here

Every step is imported lazily *inside* the function that needs it, for two
reasons. First, the modules behind the facade are concurrent deliverables: this
facade must stay importable while they land, and a failure to import them must
read as "the module is not here yet", not as an import-time explosion. Second,
lazy imports keep the dependency graph honest: the pipeline owns no state and
imports no layer before a caller actually asks for it.

Public surface
--------------

============================  ==================================================
``build_synthetic_dataset``    synthetic DEMO/corrupt-profile dataset
``load_dataset``               parquet -> AnalyticalDataset
``describe``                   Layer A descriptive measures
``run_policies``               EW / HC / AT / RV over a dataset
``run_scenarios``              Layer C stress requests
``render_bundle``              canonical bytes + markdown + figures
``default_policy_params``      the demo parameter set (for rendering)
``run_demo``                   all of the above, in one call (scripts/notebook)
============================  ==================================================

Vocabulary is locked (README): *simulated allocation*, *reference-price-valued
proceeds*, *ex-post scenario*. Nothing here predicts a fill, guarantees a price,
or assigns a probability to a constructed scenario.
"""

from __future__ import annotations

import importlib
import inspect
import os
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from . import ENGINE_VERSION

# --------------------------------------------------------------------------- #
# Demo defaults (docs/synthetic-dataset-spec.md, docs/decisions.md)
# --------------------------------------------------------------------------- #

#: Demo order size: N = 8,000,000 shares (~NGN96M notional at arrival).
DEFAULT_ORDER_SHARES = 8_000_000

#: Demo replay horizon: T = 40 sessions after the 12-session pre-start buffer.
DEFAULT_HORIZON_SESSIONS = 40

#: Sessions of strictly-pre-start history the demo dataset carries.
DEFAULT_PRE_START_SESSIONS = 12

#: Instrument id of the synthetic demo instrument.
DEMO_INSTRUMENT_ID = "SYN-NGX-DEMO-001"

#: Deterministic default build parameters (same seed -> same bytes).
DEFAULT_SEED = 20260101
DEFAULT_SIGMA = Fraction(1, 4)

#: Arrival basis for the demo config, explicit per ADR-2 (never implicit).
DEFAULT_ARRIVAL_BASIS = "LAST_PRE_START_SESSION"

#: Repo-root-relative defaults, so a notebook run from any cwd finds the store.
_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SNAPSHOT_ROOT = _REPO_ROOT / "data" / "snapshots"
DEFAULT_WORK_DIR = _REPO_ROOT / "data" / "work"

#: Request window handed to the synthetic adapter. The adapter generates its own
#: session dates; this window only bounds what it is asked for.
DEMO_WINDOW_START = date(2025, 12, 8)
DEMO_WINDOW_END = date(2026, 2, 27)


# --------------------------------------------------------------------------- #
# Lazy, structural access to the layers behind the facade
# --------------------------------------------------------------------------- #


def _module(dotted: str) -> Any:
    """Import a sibling module, or explain which layer is not available yet."""
    try:
        return importlib.import_module(dotted)
    except Exception as exc:  # noqa: BLE001 - re-raised with the layer named
        raise ImportError(
            f"liquidity.pipeline needs {dotted!r}, which is not importable yet "
            f"({type(exc).__name__}: {exc}). Layers land independently; this "
            "facade imports them lazily so a missing layer fails here, with a "
            "message, rather than at import time."
        ) from exc


def _symbol(dotted: str, *names: str) -> Any:
    module = _module(dotted)
    for name in names:
        candidate = getattr(module, name, None)
        if candidate is not None:
            return candidate
    raise ImportError(
        f"{dotted!r} exposes none of {list(names)}; the layer's public surface "
        "changed underneath the facade"
    )


def _call(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Call ``fn`` passing only the keyword arguments its signature accepts.

    The sibling layers are concurrent deliverables whose signatures are allowed
    to grow optional parameters; this keeps the facade calling them without
    guessing, and without silently dropping a required argument.
    """
    try:
        parameters = inspect.signature(fn).parameters
    except (TypeError, ValueError):  # builtins / C callables
        return fn(*args, **kwargs)
    accepts_all = any(p.kind is p.VAR_KEYWORD for p in parameters.values())
    if accepts_all:
        return fn(*args, **kwargs)
    accepted = {k: v for k, v in kwargs.items() if k in parameters}
    return fn(*args, **accepted)


def _construct(cls: Any, **kwargs: Any) -> Any:
    """Instantiate ``cls`` with the keyword arguments it accepts."""
    try:
        parameters = inspect.signature(cls).parameters
    except (TypeError, ValueError):
        return cls(**kwargs)
    accepts_all = any(p.kind is p.VAR_KEYWORD for p in parameters.values())
    if accepts_all:
        return cls(**kwargs)
    accepted = {k: v for k, v in kwargs.items() if k in parameters}
    return cls(**accepted)


def _write_once_root(explicit: str | os.PathLike[str] | None) -> Any:
    """Resolve the snapshot store root: explicit, env, then repo-relative."""
    if explicit is not None:
        return Path(explicit)
    env = os.environ.get("LIQUIDITY_SNAPSHOT_ROOT")
    if env:
        return Path(env)
    return Path(DEFAULT_SNAPSHOT_ROOT)


# --------------------------------------------------------------------------- #
# Build results
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class DatasetBuildResult:
    """What a dataset build produced: dataset, manifest, validation report.

    Returned by :func:`build_synthetic_dataset` (and by :func:`run_demo` as part
    of the demo outcome). The validation report is carried alongside so a caller
    can show *why* a row is missing instead of discovering it later, and
    ``snapshot`` records the immutable payload the rows were parsed from.
    """

    dataset: Any
    manifest: Any
    validation_report: Any = None
    snapshot: Any = None

    @property
    def dataset_id(self) -> str:
        return str(
            getattr(self.manifest, "dataset_id", "")
            or getattr(self.dataset, "dataset_id", "")
        )

    @property
    def row_count(self) -> int:
        return len(getattr(self.dataset, "sessions", ()) or ())

    @property
    def blocking_issues(self) -> tuple[Any, ...]:
        report = self.validation_report
        method = getattr(report, "blocking", None)
        return tuple(method()) if callable(method) else ()

    def write_parquet(self, path: str | Path) -> str:
        """Persist the dataset (delegates to dataset/serialize, the only
        pandas-facing module). Returns the parquet sha256."""
        write_parquet = _symbol("liquidity.dataset.serialize", "write_parquet")
        return write_parquet(self.dataset, path)


@dataclass(frozen=True)
class DemoOutcome:
    """Everything one demo run produces, for scripts and notebooks."""

    build: DatasetBuildResult
    descriptive: Any
    results: tuple[Any, ...]
    bundle: Any
    params_by_policy: Mapping[str, Any] = field(default_factory=dict)
    snapshot: Any = None

    @property
    def dataset(self) -> Any:
        return self.build.dataset

    @property
    def manifest(self) -> Any:
        return self.build.manifest

    @property
    def policy_ids(self) -> tuple[str, ...]:
        return tuple(str(getattr(r, "policy_id", "")) for r in self.results)


# --------------------------------------------------------------------------- #
# Validation composition (the layer's top-level entry point may not exist yet)
# --------------------------------------------------------------------------- #


def _declared_adjustment_basis(adapter: Any, rows: Sequence[Any]) -> str:
    for attribute in ("declared_adjustment_basis", "adjustment_basis"):
        value = getattr(adapter, attribute, None)
        if isinstance(value, str) and value:
            return value
    try:
        infer = _symbol("liquidity.validation.adjustments", "infer_adjustment_basis")
        inferred = infer(rows)
        if isinstance(inferred, str) and inferred:
            return inferred
    except ImportError:
        pass
    return "price_volume_value"


def _validate(rows: Sequence[Any], calendar: Any, adapter: Any) -> Any:
    """Run validation and return a ``ValidationReport``.

    Prefers the layer's own ``validate(rows, calendar, options)`` entry point when
    it exists; otherwise composes the published checks into the same report
    shape. Both paths raise/return blockable issues rather than failing
    silently, and gaps are recorded, never filled.
    """
    options_cls = _symbol("liquidity.validation.options", "ValidationOptions")
    declared_basis = _declared_adjustment_basis(adapter, rows)
    options = _construct(options_cls, declared_adjustment_basis=declared_basis)

    validation = _module("liquidity.validation")
    validate = getattr(validation, "validate", None)
    if callable(validate):
        return _call(validate, rows=rows, calendar=calendar, options=options)

    # No top-level entry point yet: compose the published checks into the same
    # report shape. A validator-added ``validate`` wins automatically once it
    # exists, and this fallback can then go away.
    schema = _module("liquidity.validation.schema")
    integrity = _module("liquidity.validation.integrity")
    units = _module("liquidity.validation.units")
    adjustments = _module("liquidity.validation.adjustments")
    issues = _module("liquidity.validation.issues")

    checks = [
        schema.check_schema(rows, options),
        integrity.check_integrity(rows, calendar, options),
        integrity.check_calendar_alignment(rows, calendar, options),
    ]
    checks.append(units.detect_unit_conflict(rows, options.declared_units))
    checks.append(
        adjustments.check_adjustment_basis(
            rows,
            declared_basis,
            options.declared_units,
            adjustment_band=options.adjustment_band,
        )
    )
    merged = issues.CheckResult.merge(checks)
    exclusions = tuple(decision.as_exclusion() for decision in merged.decisions)
    return issues.ValidationReport(
        issues=merged.issues, rows=tuple(rows), exclusions=exclusions
    )


# --------------------------------------------------------------------------- #
# 1. build_synthetic_dataset
# --------------------------------------------------------------------------- #


def build_synthetic_dataset(
    profile: Any = None,
    snapshot_root: str | os.PathLike[str] | None = None,
    seed: int = DEFAULT_SEED,
    sigma: Fraction = DEFAULT_SIGMA,
    *,
    calendar: Any = None,
    start: date | None = None,
    end: date | None = None,
    licensing_mode: str | None = None,
    instrument_id: str | None = None,
) -> DatasetBuildResult:
    """Build the synthetic demo dataset end to end.

    adapters -> snapshots.ingest (write-once, sha256) -> validation.validate ->
    dataset.builder. All four layers are imported lazily, so this call is the
    first moment any of them is touched.

    ``profile`` names a synthetic profile (``DEMO`` by default). ``seed`` and
    ``sigma`` are the generator's deterministic parameters: same seed, same
    bytes, same ``dataset_id``.
    """
    synthetic = _module("liquidity.adapters.synthetic")
    SyntheticProfile = getattr(synthetic, "SyntheticProfile", None)
    SyntheticAdapter = _symbol("liquidity.adapters.synthetic", "SyntheticAdapter")

    if profile is None:
        profile = (
            SyntheticProfile.DEMO
            if SyntheticProfile is not None and hasattr(SyntheticProfile, "DEMO")
            else "DEMO"
        )

    adapter = _construct(
        SyntheticAdapter, profile=profile, seed=seed, sigma=Fraction(sigma)
    )

    from .adapters.base import FetchRequest

    calendar_cls = _symbol("liquidity.validation.calendar", "NGXLikeCalendar")
    resolved_calendar = calendar if calendar is not None else calendar_cls()

    fetch_request = _construct(
        FetchRequest,
        provider=str(getattr(adapter, "provider", "") or "synthetic"),
        instrument_ids=(instrument_id or DEMO_INSTRUMENT_ID,),
        start=start or DEMO_WINDOW_START,
        end=end or DEMO_WINDOW_END,
    )

    store_cls = _symbol("liquidity.snapshots.store", "SnapshotStore")
    ingest = _symbol("liquidity.snapshots.ingest", "ingest")
    store = store_cls(_write_once_root(snapshot_root))
    snapshot, rows = ingest(adapter, fetch_request, store)

    report = _validate(rows, resolved_calendar, adapter)

    build = _call(
        _symbol("liquidity.dataset.builder", "build_dataset"),
        rows=rows,
        validation_report=report,
        adapter=adapter,
        calendar=resolved_calendar,
        snapshot_ids=(snapshot.snapshot_id,),
        retrieval_started_utc=str(getattr(snapshot, "retrieved_at_utc", "") or ""),
        retrieval_finished_utc=str(getattr(snapshot, "retrieved_at_utc", "") or ""),
        licensing_mode=licensing_mode,
        instrument_id=instrument_id,
    )

    manifest = getattr(build, "manifest", None)
    return DatasetBuildResult(
        dataset=getattr(build, "dataset", None),
        manifest=manifest,
        validation_report=getattr(build, "validation_report", report),
        snapshot=snapshot,
    )


# --------------------------------------------------------------------------- #
# 2. load_dataset / describe
# --------------------------------------------------------------------------- #


def load_dataset(path: str | os.PathLike[str]) -> Any:
    """Read a dataset written by ``dataset/serialize.write_parquet``."""
    read_parquet = _symbol("liquidity.dataset.serialize", "read_parquet")
    return read_parquet(path)


def describe(dataset: Any, measure_ids: Iterable[str] | None = None) -> Any:
    """Layer A descriptive measures over ``dataset``.

    ``measure_ids=None`` computes the whole registry (11 measures).
    """
    describe_dataset = _symbol("liquidity.descriptive.describe", "describe_dataset")
    return describe_dataset(dataset, measure_ids)


# --------------------------------------------------------------------------- #
# 3. run_policies / run_scenarios
# --------------------------------------------------------------------------- #


def default_policy_params() -> dict[str, Any]:
    """The demo parameter set: EW S=30, HC kappa=1/10, AT kappa=1/10 W=5 m=1,
    RV alpha=1/10 (docs/synthetic-dataset-spec.md)."""
    PolicyParams = _symbol("liquidity.policies", "PolicyParams")
    return {
        "EW": _construct(PolicyParams, policy_id="EW", sessions=30),
        "HC": _construct(PolicyParams, policy_id="HC", kappa=Fraction(1, 10)),
        "AT": _construct(
            PolicyParams,
            policy_id="AT",
            kappa=Fraction(1, 10),
            window=5,
            min_prior=1,
        ),
        "RV": _construct(PolicyParams, policy_id="RV", alpha=Fraction(1, 10)),
    }


def _normalise_params(params: Any) -> dict[str, Any]:
    """Accept None, a policy-params mapping, a params sequence, or plain kwargs."""
    if params is None:
        return {}
    if isinstance(params, Mapping):
        known = ("EW", "HC", "AT", "RV")
        if all(key in known for key in params):
            resolved: dict[str, Any] = {}
            for key, value in params.items():
                if isinstance(value, Mapping):
                    resolved[key] = dict(value)
                else:
                    resolved[key] = value
            return resolved
        return dict(params)
    if isinstance(params, Sequence):
        return {str(getattr(p, "policy_id", "")): p for p in params if p is not None}
    raise TypeError(
        "params must be None, a mapping of policy_id -> PolicyParams (or kwargs "
        f"dict), or a sequence of PolicyParams, got {type(params).__name__}"
    )


def _params_for(
    policy_id: str, supplied: Mapping[str, Any], extra: Mapping[str, Any]
) -> Any:
    PolicyParams = _symbol("liquidity.policies", "PolicyParams")
    existing = supplied.get(policy_id)
    kwargs: dict[str, Any] = dict(extra)
    kwargs["policy_id"] = policy_id
    if isinstance(existing, PolicyParams):
        return _construct(
            PolicyParams,
            policy_id=existing.policy_id,
            alpha=existing.alpha,
            kappa=existing.kappa,
            window=existing.window,
            min_prior=existing.min_prior,
            sessions=existing.sessions,
            hard_block_on_breach=existing.hard_block_on_breach,
            version=existing.version,
        )
    if isinstance(existing, Mapping):
        kwargs.update(existing)
    elif existing is not None:
        raise TypeError(
            f"params[{policy_id!r}] must be PolicyParams or a kwargs mapping, "
            f"got {type(existing).__name__}"
        )
    return _construct(PolicyParams, **kwargs)


def first_replay_session_date(
    dataset: Any, pre_start_sessions: int = DEFAULT_PRE_START_SESSIONS
) -> date:
    """The first replayed session: the first session after the pre-start buffer."""
    sessions = getattr(dataset, "sessions", ()) or ()
    if not sessions:
        raise ValueError("dataset has no sessions; nothing to replay")
    index = min(pre_start_sessions, len(sessions) - 1)
    return sessions[index].session_date


def run_policies(
    dataset: Any,
    params: Any = None,
    **overrides: Any,
) -> tuple[Any, ...]:
    """Replay the four demo policies (EW, HC, AT, RV) over ``dataset``.

    Default parameter set: EW ``S=30``; HC ``kappa=1/10``; AT ``kappa=1/10``,
    ``W=5``, ``m=1``; RV ``alpha=1/10``. Arrival basis is
    ``LAST_PRE_START_SESSION`` (ADR-2, stated explicitly in every request).

    ``overrides`` may carry:

    ``order_shares``      order size N (default 8,000,000)
    ``horizon_sessions``  replay horizon T (default 40; capped by the dataset)
    ``start_session_date`` first replayed session (default: after the 12-session
                          pre-start buffer)
    ``price_convention``  ``close`` (default) or ``raw_close``
    ``arrival_basis``     ``LAST_PRE_START_SESSION`` (demo default),
                          ``PRECEDING_FIRST_ALLOCATION`` or
                          ``FIRST_REPLAY_SESSION``
    ``transaction_cost_bps`` separate cost line, never folded into slippage
    ``scenario_tag``      ``observed`` (default) or ``stress``
    ``policy_ids``        which policies to run (default: all four)

    Any other keyword is applied to *every* policy's ``PolicyParams`` (for
    instance ``alpha=1/5`` or ``sessions=20``).
    """
    models = _module("liquidity.engine.models")
    replay_all = _symbol("liquidity.engine.replay", "replay_all")

    order_shares = int(overrides.pop("order_shares", DEFAULT_ORDER_SHARES))
    horizon = int(overrides.pop("horizon_sessions", DEFAULT_HORIZON_SESSIONS))
    start = overrides.pop("start_session_date", None) or first_replay_session_date(dataset)
    price_convention = overrides.pop("price_convention", None) or models.PriceConvention.CLOSE
    arrival_basis = overrides.pop("arrival_basis", None) or DEFAULT_ARRIVAL_BASIS
    transaction_cost_bps = overrides.pop("transaction_cost_bps", None)
    scenario_tag = overrides.pop("scenario_tag", "observed")
    policy_ids = overrides.pop("policy_ids", None) or ("EW", "HC", "AT", "RV")

    supplied = _normalise_params(params)
    param_overrides = dict(overrides)

    sessions = getattr(dataset, "sessions", ()) or ()
    start_index = dataset.index_of(start) if hasattr(dataset, "index_of") else None
    if start_index is None:
        for position, record in enumerate(sessions):
            if record.session_date == start:
                start_index = position
                break
    if start_index is None:
        raise ValueError(
            f"start_session_date {start!r} is not a session of this dataset"
        )
    horizon = min(horizon, len(sessions) - start_index)

    requests = []
    for policy_id in policy_ids:
        policy_params = _params_for(policy_id, supplied, param_overrides)
        requests.append(
            _construct(
                models.ReplayRequest,
                instrument_id=str(getattr(dataset, "instrument_id", "")),
                order_shares=order_shares,
                horizon_sessions=horizon,
                start_session_date=start,
                policy=policy_params,
                price_convention=price_convention,
                arrival_basis=arrival_basis,
                transaction_cost_bps=transaction_cost_bps,
                scenario_tag=scenario_tag,
            )
        )
    return replay_all(dataset, requests)


def run_scenarios(dataset: Any, requests: Sequence[Any]) -> tuple[Any, ...]:
    """Run Layer C stress requests, each tagged ``stress``.

    Delegates to ``liquidity.stress.run_scenarios`` when that layer is present
    and falls back to the engine's ``replay_all``; either way the caller
    receives one outcome per request, in request order.
    """
    try:
        runner = _symbol("liquidity.stress.runner", "run_scenarios")
    except ImportError:
        runner = None
    if runner is not None:
        return tuple(runner(dataset, requests))
    replay_all = _symbol("liquidity.engine.replay", "replay_all")
    return tuple(replay_all(dataset, requests))


# --------------------------------------------------------------------------- #
# 4. render_bundle
# --------------------------------------------------------------------------- #


def render_bundle(
    results: Any,
    descriptive: Any = None,
    manifest: Any = None,
    *,
    params_by_policy: Mapping[str, Any] | None = None,
) -> Any:
    """Render a :class:`~liquidity.report.render.ReportBundle`.

    ``canonical_bytes`` are the platform's signed statement about the run (a
    pure function of results + descriptive + manifest), ``markdown`` carries the
    locked vocabulary, and ``figures`` holds the per-policy allocation ladders
    plus the comparison figure.

    Pass ``params_by_policy`` (see :func:`default_policy_params`) so the
    assumptions section reports the parameters actually used.
    """
    render = _symbol("liquidity.report.render", "render_bundle")
    return render(results, descriptive, manifest, params_by_policy=params_by_policy)


def lint_text(text: str) -> tuple[str, ...]:
    """Vocabulary lint for interface-rendered strings (locked-vocabulary guard).

    The application calls this on every string it renders so a UI surface can
    never contradict the locked vocabulary — the same guard the report renderer
    applies to itself, exposed through the facade rather than imported directly.
    """
    check = _symbol("liquidity.report.vocabulary", "check_report_text")
    return tuple(check(text))


# --------------------------------------------------------------------------- #
# 5. run_demo (scripts / notebook convenience)
# --------------------------------------------------------------------------- #


def run_demo(
    profile: Any = None,
    snapshot_root: str | os.PathLike[str] | None = None,
    seed: int = DEFAULT_SEED,
    sigma: Fraction = DEFAULT_SIGMA,
    *,
    measure_ids: Iterable[str] | None = None,
    params: Any = None,
    with_figures: bool = True,
    **overrides: Any,
) -> DemoOutcome:
    """Build the synthetic dataset, describe it, run the four policies, render.

    One call, one place, for the demo script, the golden freeze and the
    notebook. Everything it returns is derived from the same pipeline calls the
    application makes.
    """
    build = build_synthetic_dataset(profile, snapshot_root, seed, sigma)
    descriptive = describe(build.dataset, measure_ids)
    resolved_params = dict(default_policy_params())
    if params is not None:
        supplied = _normalise_params(params)
        resolved_params.update(supplied)
    results = run_policies(build.dataset, resolved_params, **overrides)
    bundle = render_bundle(
        results, descriptive, build.manifest, params_by_policy=resolved_params
    )
    return DemoOutcome(
        build=build,
        descriptive=descriptive,
        results=results,
        bundle=bundle,
        params_by_policy=resolved_params,
        snapshot=build.snapshot,
    )


__all__ = [
    "DEFAULT_ARRIVAL_BASIS",
    "DEFAULT_HORIZON_SESSIONS",
    "DEFAULT_ORDER_SHARES",
    "DEFAULT_PRE_START_SESSIONS",
    "DEFAULT_SEED",
    "DEFAULT_SIGMA",
    "DEFAULT_SNAPSHOT_ROOT",
    "DEFAULT_WORK_DIR",
    "DEMO_INSTRUMENT_ID",
    "DatasetBuildResult",
    "DemoOutcome",
    "ENGINE_VERSION",
    "build_synthetic_dataset",
    "default_policy_params",
    "describe",
    "first_replay_session_date",
    "load_dataset",
    "lint_text",
    "render_bundle",
    "run_demo",
    "run_policies",
    "run_scenarios",
]