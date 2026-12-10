"""Test gate 9 — report layer (docs/blueprint-phase2.md section 4).

Covers:

* ``to_canonical_dict`` raises :class:`CanonicalFloatError` on any float, at any
  depth, and renders ``Fraction`` as ``{"num": n, "den": d}``;
* two results built by different paths — direct dataclass construction versus a
  copy through a canonical round-trip (the same path ``dataset/serialize`` uses:
  canonical payload -> JSON wire -> dataclasses) — produce byte-identical
  ``canonical_bytes``;
* the rendered markdown carries the locked vocabulary, contains no forbidden
  term, and every RV rendering carries the phrase "ex-post scenario";
* incomplete results always show their residual, and a participation gap is
  never rendered as 0.

The engine models are used when they exist (``liquidity.engine.models``) and are
otherwise substituted by test-local twins with identical field names, so this
gate runs before the engine lands and keeps its meaning after it does.
"""

from __future__ import annotations

import hashlib
import json
import types
import typing
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import date
from fractions import Fraction
from typing import Any

import pytest

from liquidity.dataset.models import (
    AnalyticalDataset,
    DatasetManifest,
    Exclusion,
    SessionRecord,
    compute_dataset_id,
)
from liquidity.report import (
    CanonicalFloatError,
    canonical_bytes,
    canonical_sha256,
    render_bundle,
    render_markdown,
    to_canonical_dict,
)
from liquidity.report.canonical import canonical_json_text
from liquidity.report.figures import allocation_ladder_figure, comparison_figure
from liquidity.report.vocabulary import (
    EX_POST_MARKER,
    FORBIDDEN_TERMS,
    LOCKED_VOCABULARY,
    STANDARD_DISCLAIMER,
    check_report_text,
    has_ex_post_marker,
)

# --------------------------------------------------------------------------- #
# Test-local twins of the engine models (used only while the engine is absent)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _TwinRow:
    session_index: int = 0
    session_date: date = date(2026, 1, 5)
    volume_shares: int | None = None
    reference_price_kobo: int | None = None
    allocated_shares: int = 0
    remaining_before: int = 0
    remaining_after: int = 0
    block_code: str | None = None
    advisories: tuple[str, ...] = ()
    participation: Fraction | None = None
    capacity_used: int | None = None
    quality_flags: tuple[str, ...] = ()
    scenario_tag: str = "observed"


@dataclass(frozen=True)
class _TwinArrival:
    basis: str = "LAST_PRE_START_SESSION"
    session_date: date = date(2025, 12, 19)
    price_kobo: int = 1200


@dataclass(frozen=True)
class _TwinResult:
    result_id: str = ""
    request_id: str = ""
    instrument_id: str = "SYN-NGX-DEMO-001"
    policy_id: str = "EW"
    policy_version: str = "1.0"
    ex_post: bool = False
    order_shares: int = 8_000_000
    horizon_sessions: int = 40
    start_session_date: date = date(2026, 1, 5)
    arrival: _TwinArrival = field(default_factory=_TwinArrival)
    rows: tuple[_TwinRow, ...] = ()
    allocated_total: int = 0
    residual_shares: int = 0
    completion_session_index: int | None = None
    completion_session_date: date | None = None
    complete: bool = False
    simulated_proceeds_kobo: int = 0
    arrival_benchmark_proceeds_kobo: int = 0
    slippage_kobo: int = 0
    transaction_cost_kobo: int = 0
    residual_notional_kobo: int = 0
    breach_session_count: int = 0
    blocked_session_count: int = 0
    scenario_tag: str = "observed"
    dataset_id: str = "ds:test"
    engine_version: str = "0.2.0.dev0+phase2"
    calendar_version: str = "ngx-like-2026.1"


@dataclass(frozen=True)
class _TwinParams:
    policy_id: str = "EW"
    alpha: Fraction = Fraction(1, 10)
    kappa: Fraction = Fraction(1, 10)
    window: int = 5
    min_prior: int = 1
    sessions: int = 30
    hard_block_on_breach: bool = False
    version: str = "1.0"


def _engine_models() -> tuple[type, type, type] | None:
    """Real engine models when they exist; None while the engine is in flight."""
    try:  # pragma: no cover - exercised once the engine lands
        from liquidity.engine import models as engine_models

        return (
            engine_models.ReplayRow,
            engine_models.ReplayResult,
            engine_models.ArrivalBenchmark,
        )
    except Exception:
        return None


def _params_cls() -> type:
    return _TwinParams


# --------------------------------------------------------------------------- #
# Builders (type-hint driven, so real engine classes need no special casing)
# --------------------------------------------------------------------------- #


def _hints(cls: type) -> dict[str, Any]:
    return typing.get_type_hints(cls)


def _default_value(hint: Any) -> Any:
    # Parametrized generics (tuple[str, ...], dict[str, str], ...) are not
    # `type` instances; resolve their origin before the isinstance checks.
    generic_origin = typing.get_origin(hint)
    if generic_origin in (tuple, list, dict, set):
        if generic_origin is dict:
            return {}
        if generic_origin is set:
            return set()
        return ()
    if isinstance(hint, type):
        if is_dataclass(hint):
            return _build(hint)
        if issubclass(hint, bool):
            return False
        if issubclass(hint, int):
            return 0
        if issubclass(hint, str):
            return ""
        if issubclass(hint, Fraction):
            return Fraction(1, 10)
        if issubclass(hint, date):
            return date(2026, 1, 5)
        if issubclass(hint, tuple):
            return ()
        if issubclass(hint, dict):
            return {}
    return None


def _build(cls: type, **overrides: Any) -> Any:
    """Construct ``cls`` filling every field with a type-derived default,
    then apply named overrides (validated against the real field names)."""
    hints = _hints(cls)
    kwargs: dict[str, Any] = {}
    for f in fields(cls):
        kwargs[f.name] = overrides.pop(f.name) if f.name in overrides else _default_value(hints[f.name])
    if overrides:
        raise TypeError(f"unknown fields for {cls.__name__}: {sorted(overrides)}")
    return cls(**kwargs)


def _row(**overrides: Any) -> Any:
    models = _engine_models()
    row_cls = models[0] if models else _TwinRow
    return _build(row_cls, **overrides)


def _arrival_basis_value() -> Any:
    """The real ArrivalBasis member when the engine exists, else the twin string."""
    try:
        from liquidity.engine.models import ArrivalBasis

        return ArrivalBasis.LAST_PRE_START_SESSION
    except Exception:
        return "LAST_PRE_START_SESSION"


def _result(**overrides: Any) -> Any:
    models = _engine_models()
    arrival_cls = models[2] if models else _TwinArrival
    if "arrival" not in overrides:
        overrides["arrival"] = _build(
            arrival_cls, basis=_arrival_basis_value(), price_kobo=1200
        )
    if "rows" not in overrides:
        overrides["rows"] = tuple(_row(**kw) for kw in _demo_rows())
    result_cls = models[1] if models else _TwinResult
    return _build(result_cls, **overrides)


def _demo_rows() -> list[dict[str, Any]]:
    """A miniature replay: active sessions, a no-trade run, a spike, a gap."""
    volume_path = [2_000_000, 1_700_000, 1_450_000, 0, 0, 0, 6_000_000, None, 900_000]
    price_path = [1200, 1212, 1240, 1320, 1320, 1320, 1410, None, 1360]
    rows: list[dict[str, Any]] = []
    remaining = 8_000_000
    for i, (volume, price) in enumerate(zip(volume_path, price_path), start=1):
        blocked = volume is None or volume <= 0
        allocated = 0 if blocked else 266_666
        participation = None if blocked else Fraction(266_666, volume)
        rows.append(
            dict(
                session_index=i,
                session_date=date(2026, 1, 5 + i - 1),
                volume_shares=volume,
                reference_price_kobo=price,
                allocated_shares=allocated,
                remaining_before=remaining,
                remaining_after=remaining - allocated,
                block_code=(
                    "blocked:missing" if volume is None
                    else "blocked:no_trade" if volume == 0
                    else None
                ),
                advisories=("participation_breach",) if volume == 0 else (),
                participation=participation,
                capacity_used=266_666 if not blocked else None,
                quality_flags=(
                    ("missing_row",) if volume is None
                    else ("zero_volume",) if volume == 0
                    else ("ok",)
                ),
                scenario_tag="observed",
            )
        )
        remaining -= allocated
    return rows


# --------------------------------------------------------------------------- #
# Canonical deserialisation — the "other build path" of the byte-identity test
# --------------------------------------------------------------------------- #


def _rebuild(cls: type, payload: Any) -> Any:
    """Rebuild ``cls`` from a canonical payload.

    This is the deserialisation half of a round trip (JSON text -> dataclasses,
    or parquet frame -> dataclasses): whatever survives the wire must reproduce
    the canonical bytes exactly.
    """
    hints = typing.get_type_hints(cls)
    kwargs: dict[str, Any] = {}
    for f in fields(cls):
        if f.name not in payload:
            continue
        kwargs[f.name] = _convert(hints.get(f.name, Any), payload[f.name])
    return cls(**kwargs)


def _convert(hint: Any, value: Any) -> Any:
    args = typing.get_args(hint)
    origin = typing.get_origin(hint)
    # Canonical JSON nulls are legitimate (Optional fields): pass them through
    # rather than feeding None into Fraction(...)/date(...) converters.
    if value is None:
        return None
    if origin is types.UnionType or origin is typing.Union:
        options = [a for a in args if a is not type(None)]
        for option in options:
            if is_dataclass(option) or option is Fraction or option is date:
                return _convert(option, value)
        return value
    if origin in (tuple, list):
        item_hint = args[0] if args else Any
        converted = [_convert(item_hint, v) for v in value]
        return tuple(converted) if origin is tuple else converted
    if origin is dict:
        return dict(value)
    if isinstance(hint, type):
        if is_dataclass(hint):
            return _rebuild(hint, value)
        if issubclass(hint, Fraction):
            return Fraction(value["num"], value["den"])
        if issubclass(hint, date):
            return date.fromisoformat(value)
    if isinstance(value, dict) and set(value) == {"num", "den"}:
        return Fraction(value["num"], value["den"])
    return value


# --------------------------------------------------------------------------- #
# 1. Floats cannot enter the canonical layer
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "payload",
    [
        {"open_kobo": 1234.5},
        {"rows": [{"participation": Fraction(1, 4)}], "stray": 0.5},
        [1, 2.0],
        {"nested": {"deeper": {"value": 0.5}}},
        {"deep": [[[[0.5]]]]},
    ],
)
def test_to_canonical_dict_rejects_floats(payload: Any) -> None:
    with pytest.raises(CanonicalFloatError):
        to_canonical_dict(payload)


def test_to_canonical_dict_rejects_float_in_a_dataclass_field() -> None:
    rows = tuple(
        _row(**{**_row_kwargs(r), "participation": 0.25}) for r in _result().rows
    )
    with pytest.raises(CanonicalFloatError):
        to_canonical_dict(_result(rows=rows))


def _row_kwargs(row: Any) -> dict[str, Any]:
    return {f.name: getattr(row, f.name) for f in fields(row)}


def test_to_canonical_dict_accepts_exact_values() -> None:
    payload = {
        "int": 7,
        "fraction": Fraction(2, 4),
        "text": "kobo",
        "nothing": None,
        "flag": True,
        "pair": (Fraction(1, 2), 3),
        "set": {"b", "a"},
    }
    assert to_canonical_dict(payload) == {
        "int": 7,
        "fraction": {"num": 1, "den": 2},
        "text": "kobo",
        "nothing": None,
        "flag": True,
        "pair": [{"num": 1, "den": 2}, 3],
        "set": ["a", "b"],
    }


def test_canonical_bytes_shape() -> None:
    assert canonical_bytes({"a": Fraction(-3, 6)}) == b'{"a":{"den":2,"num":-1}}'


def test_canonical_sha256_matches_bytes() -> None:
    payload = {"z": 1, "a": Fraction(5, 4)}
    assert canonical_sha256(payload) == hashlib.sha256(canonical_bytes(payload)).hexdigest()


def test_numpy_float_is_also_rejected() -> None:
    np = pytest.importorskip("numpy")
    with pytest.raises(CanonicalFloatError):
        to_canonical_dict({"value": np.float64(1.5)})


# --------------------------------------------------------------------------- #
# 2. Byte-identity across build paths
# --------------------------------------------------------------------------- #


def test_two_build_paths_produce_identical_canonical_bytes() -> None:
    direct = _result()
    result_cls = type(direct)

    # Path B: canonical payload -> wire text -> dataclasses -> canonical again.
    wire_text = canonical_json_text(direct)
    wire = json.loads(wire_text)
    rebuilt = _rebuild(result_cls, wire)

    assert canonical_bytes(rebuilt) == canonical_bytes(direct)
    assert canonical_sha256(rebuilt) == canonical_sha256(direct)
    assert canonical_bytes(rebuilt) == wire_text.encode("ascii")


def test_session_record_round_trip_is_byte_identical() -> None:
    """The frozen dataset models round-trip through the canonical layer
    unchanged, which is what keeps `compute_dataset_id` stable."""
    record = SessionRecord(
        instrument_id="SYN-NGX-DEMO-001",
        session_date=date(2026, 1, 5),
        calendar_id="ngx-like",
        timezone="Africa/Lagos",
        open_kobo=1190,
        high_kobo=1215,
        low_kobo=1188,
        close_kobo=1200,
        raw_close_kobo=1200,
        volume_shares=2_048_352,
        deals_count=812,
        traded_value_kobo=2_458_022_400,
        adjustment_factor=Fraction(1, 2),
        quality_flags=("ok",),
        source_ref="synthetic://demo/1",
        snapshot_id="snap:abc",
    )
    dataset = AnalyticalDataset(
        instrument_id=record.instrument_id,
        calendar_id="ngx-like",
        calendar_version="ngx-like-2026.1",
        sessions=(record,),
        manifest=DatasetManifest(dataset_id="ds:x", row_count=1),
    )
    rebuilt = _rebuild(AnalyticalDataset, json.loads(canonical_json_text(dataset)))
    assert canonical_bytes(rebuilt) == canonical_bytes(dataset)
    assert compute_dataset_id(rebuilt.sessions, "ngx-like-2026.1") == compute_dataset_id(
        dataset.sessions, "ngx-like-2026.1"
    )
    assert isinstance(rebuilt.sessions[0].adjustment_factor, Fraction)


def test_manifest_exclusion_round_trip_is_byte_identical() -> None:
    manifest = DatasetManifest(
        dataset_id="ds:round",
        exclusions=(
            Exclusion(
                instrument_id="SYN-NGX-DEMO-001",
                session_date=date(2026, 1, 20),
                field="volume_shares",
                reason_code="unit_conflict",
                policy="quarantine_value",
                detail="float money rejected",
            ),
        ),
    )
    rebuilt = _rebuild(DatasetManifest, json.loads(canonical_json_text(manifest)))
    assert canonical_bytes(rebuilt) == canonical_bytes(manifest)
    assert rebuilt.exclusions[0].session_date == date(2026, 1, 20)


# --------------------------------------------------------------------------- #
# 3-5. Markdown rendering
# --------------------------------------------------------------------------- #


def _results() -> tuple[Any, Any, Any, Any]:
    rv_rows = tuple(
        _row(
            session_index=i,
            session_date=date(2026, 1, 5 + i - 1),
            volume_shares=v,
            reference_price_kobo=p,
            allocated_shares=a,
            remaining_before=8_000_000,
            remaining_after=8_000_000 - a,
            block_code=None if v else "blocked:no_trade",
            participation=Fraction(a, v) if v else None,
        )
        for i, (v, p, a) in enumerate(
            [
                (2_000_000, 1200, 200_000),
                (1_700_000, 1212, 170_000),
                (0, 1320, 0),
                (None, None, 0),
            ],
            start=1,
        )
    )
    ew = _result(
        policy_id="EW",
        allocated_total=266_666,
        residual_shares=7_733_334,
        complete=False,
        order_shares=8_000_000,
    )
    hc = _result(
        policy_id="HC",
        allocated_total=7_200_000,
        residual_shares=800_000,
        complete=False,
        order_shares=8_000_000,
    )
    at = _result(
        policy_id="AT",
        allocated_total=4_000_000,
        residual_shares=4_000_000,
        complete=False,
        order_shares=8_000_000,
    )
    rv = _result(
        policy_id="RV",
        ex_post=True,
        rows=rv_rows,
        allocated_total=370_000,
        residual_shares=7_630_000,
        complete=False,
        order_shares=8_000_000,
    )
    return ew, hc, at, rv


def _markdown() -> str:
    ew, hc, at, rv = _results()
    return render_markdown(
        [ew, hc, at, rv],
        descriptive=None,
        manifest=None,
        params_by_policy={
            "EW": _build(_params_cls(), policy_id="EW"),
            "HC": _build(_params_cls(), policy_id="HC"),
            "AT": _build(_params_cls(), policy_id="AT"),
            "RV": _build(_params_cls(), policy_id="RV"),
        },
    )


def test_markdown_contains_locked_vocabulary() -> None:
    text = _markdown()
    for phrase in LOCKED_VOCABULARY:
        assert phrase in text, f"missing locked phrase: {phrase}"
    assert STANDARD_DISCLAIMER in text


def test_markdown_has_no_forbidden_term() -> None:
    text = _markdown()
    assert check_report_text(text) == []


def test_markdown_rv_section_carries_ex_post_marker() -> None:
    text = _markdown()
    assert EX_POST_MARKER in text
    assert check_report_text(text) == []
    assert has_ex_post_marker(text)
    assert not has_ex_post_marker("RV allocates 4,574,437 shares using final volume.")


def test_markdown_always_shows_residual() -> None:
    text = _markdown()
    assert "7,733,334" in text  # EW residual (ADR-1)
    assert "800,000" in text  # HC residual
    assert "4,000,000" in text  # AT residual
    assert "7,630,000" in text  # RV residual
    assert text.count("residual shares after the replay") >= 4
    assert "incomplete" in text


def test_markdown_renders_participation_gap_as_n_a_not_zero() -> None:
    text = _markdown()
    # The no-trade and missing sessions of the RV fixture carry no participation:
    # the table renders "n/a", never a ratio of zero.
    assert "| n/a |" in text
    # "| n/a |" cells are the gap rendering (adjacent gap cells are stripped
    # too); the backticked `n/a` note below the table is the renderer's
    # deliberate explanation of that convention.
    import re

    stripped = re.sub(r"(?<=\|)\s*n/a\s*(?=\|)", "|", text)
    assert "n/a" not in stripped.replace("`n/a`", "")
    assert "no allocation" in text or "| n/a |" in text
    for forbidden_ratio in ("0/2000000", "0/1700000", "0/0"):
        assert forbidden_ratio not in text


def test_markdown_lints_its_own_output_before_returning() -> None:
    dirty = _result(
        policy_id="EW",
        rows=tuple(
            _row(
                session_index=i,
                session_date=date(2026, 1, 5 + i - 1),
                volume_shares=2_000_000,
                reference_price_kobo=1200,
                allocated_shares=1,
                advisories=("predicted fill tomorrow",),
            )
            for i in (1, 2)
        ),
    )
    with pytest.raises(ValueError):
        render_markdown(dirty)


# --------------------------------------------------------------------------- #
# 6. Figures
# --------------------------------------------------------------------------- #


def test_allocation_ladder_figure_keeps_gaps_and_marks_blocks() -> None:
    rv = _results()[3]
    figure = allocation_ladder_figure(rv)
    participation = [t for t in figure.data if t.name.startswith("Participation")][0]
    assert None in participation.y  # the gap is a gap, never 0
    blocked = [t for t in figure.data if t.name.startswith("Blocked")][0]
    assert len(blocked.x) == 2  # the zero-volume and the missing session
    assert "ex-post scenario" in figure.layout.title.text


def test_comparison_figure_lists_every_policy() -> None:
    figure = comparison_figure(list(_results()))
    names = [t.name for t in figure.data]
    assert "Residual shares (unallocated)" in names
    ticktext = " ".join(figure.layout.xaxis.ticktext or ())
    assert "EW" in ticktext and "RV" in ticktext and "ex-post" in ticktext


# --------------------------------------------------------------------------- #
# 7. Bundle
# --------------------------------------------------------------------------- #


def test_render_bundle_is_deterministic_and_clean() -> None:
    results = list(_results())
    first = render_bundle(results)
    second = render_bundle(results)
    assert first.canonical_bytes == second.canonical_bytes
    assert first.canonical_sha256 == second.canonical_sha256
    assert first.vocabulary_issues == ()
    assert first.figures  # one per policy + comparison
    assert "comparison" in first.figures
    assert first.generated
    assert hashlib.sha256(first.canonical_bytes).hexdigest() == first.canonical_sha256


def test_render_bundle_accepts_a_single_result() -> None:
    bundle = render_bundle(_results()[0])
    assert bundle.policy_ids == ("EW",)


def test_report_vocabulary_tables_are_non_empty() -> None:
    assert FORBIDDEN_TERMS
    assert LOCKED_VOCABULARY