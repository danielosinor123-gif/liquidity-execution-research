"""Markdown rendering of replay results — the human-readable half of a report.

Rendering rules locked here (docs/blueprint-phase2.md "report/"):

* the locked vocabulary is used verbatim — **simulated allocation**,
  **reference-price-valued proceeds**, **ex-post scenario**;
* an incomplete order *always* shows its residual position next to every
  performance figure (docs/contracts.md section 4, rule 5), so no fragment of
  an incomplete order can be read as a result;
* every policy gets its own section with its own assumptions (policy params,
  arrival basis, price convention);
* every session row keeps the distinction between "no participation because the
  row was blocked / missing" (rendered ``n/a``) and a real ratio;
* RV rows carry the ex-post badge and the phrase "ex-post scenario".

Nothing here imports the engine: it reads the result objects structurally, so
the report layer stays renderable while the engine is still moving.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction
from typing import Any, Iterable, Sequence

from ..exact import fraction_to_str, round_half_up
from .vocabulary import EX_POST_BADGE, STANDARD_DISCLAIMER

# --------------------------------------------------------------------------- #
# Structural readers — the engine models are never imported here
# --------------------------------------------------------------------------- #


def _g(obj: Any, name: str, default: Any = None) -> Any:
    """Duck-typed field read (dataclass, mapping, or plain attribute)."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _as_results(results: Any) -> list[Any]:
    if results is None:
        return []
    if isinstance(results, (list, tuple)):
        return list(results)
    if hasattr(results, "__iter__") and not hasattr(results, "__dataclass_fields__"):
        return list(results)
    return [results]


def _money(kobo: Any) -> str:
    """Integer kobo -> '1320 kobo (N13.20)'. String formatting only; no float."""
    if kobo is None:
        return "n/a"
    naira, rest = divmod(int(kobo), 100)
    return f"{kobo:,} kobo (NGN {naira}.{rest:02d})"


def _fmt(value: Any, default: str = "n/a") -> str:
    if value is None:
        return default
    if isinstance(value, Fraction):
        return fraction_to_str(value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _pct(numerator: Any, denominator: Any) -> str:
    """Exact percentage, rounded half up, rendered as an integer percent."""
    if numerator is None or denominator is None or int(denominator) == 0:
        return "n/a"
    frac = Fraction(int(numerator) * 100, int(denominator))
    return f"{round_half_up(frac)}%"


def _block_code(code: Any) -> str:
    value = getattr(code, "value", code)
    return str(value) if value is not None else "-"


def _participation(value: Any) -> str:
    """Never render a gap as 0. Missing / blocked sessions read 'n/a'."""
    if value is None:
        return "n/a"
    if isinstance(value, Fraction):
        if value == 0:
            return "0 (no allocation)"
        return fraction_to_str(value)
    return str(value)


def _policy_title(result: Any) -> str:
    return str(_g(result, "policy_id", "unknown"))


def _is_rv(result: Any) -> bool:
    if bool(_g(result, "ex_post", False)):
        return True
    return str(_g(result, "policy_id", "")).upper() == "RV"


def _rows(result: Any) -> Sequence[Any]:
    return tuple(_g(result, "rows", ()) or ())


# --------------------------------------------------------------------------- #
# Section renderers
# --------------------------------------------------------------------------- #


def _header(results: Sequence[Any], manifest: Any) -> list[str]:
    provider = _g(manifest, "provider", "")
    underlying = _g(manifest, "underlying_source", "")
    licensing = _g(manifest, "licensing_mode", "not supplied")
    policies = ", ".join(_policy_title(r) for r in results)
    snapshots = ", ".join(str(s) for s in (_g(manifest, "snapshot_ids", ()) or ()))
    derived = ", ".join(str(s) for s in (_g(manifest, "derived_from", ()) or ()))
    lines = [
        "# Simulated allocation replay report",
        "",
        "> **Simulated allocations are modelled allocations, not fills. "
        "Reference-price-valued proceeds are a pricing convention, not observed execution. "
        "This is not a fill prediction, a proceeds guarantee, or a manipulation finding.**",
        "",
        "| Report item | Value |",
        "|---|---|",
        "| policies rendered | " + (policies or "none") + " |",
        "| dataset id | " + str(_g(manifest, "dataset_id", "not supplied")) + " |",
        "| provider / underlying source | "
        + f"{provider or 'not supplied'} / {underlying or 'not supplied'}"
        + " |",
        "| adapter | " + str(_g(manifest, "adapter_id", "not supplied")) + " "
        + str(_g(manifest, "adapter_version", "not supplied")) + " |",
        "| engine version | " + str(_g(manifest, "engine_version", "not supplied")) + " |",
        "| calendar | " + str(_g(manifest, "calendar_id", "not supplied")) + " "
        + str(_g(manifest, "calendar_version", "not supplied")) + " |",
        "| adjustment basis | " + str(_g(manifest, "adjustment_basis", "not supplied")) + " |",
        "| licensing mode | " + str(licensing) + " |",
        "| rows in dataset | " + _fmt(_g(manifest, "row_count", None)) + " |",
        "| snapshots | " + (snapshots or "none") + " |",
        "| derived from | " + (derived or "none") + " |",
    ]
    return lines


def _comparison_table(results: Sequence[Any]) -> list[str]:
    header = [
        "## 1. Results at a glance",
        "",
        "Every figure below is a *simulated allocation* valued at a reference "
        "price; it is not a record of fills.",
        "",
        "| Policy | Ex-post scenario | Complete | Allocated shares | Residual shares | "
        "Residual as share of order | Completion session | Reference-price-valued "
        "proceeds (kobo) | Arrival-benchmark proceeds (kobo) | Slippage (kobo) | "
        "Residual notional (kobo) | Blocked sessions |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    body: list[str] = []
    for r in results:
        order = _g(r, "order_shares", None)
        residual = _g(r, "residual_shares", None)
        complete = bool(_g(r, "complete", False))
        completion = _g(r, "completion_session_date", None)
        body.append(
            "| "
            + " | ".join(
                [
                    _policy_title(r),
                    "yes — ex-post scenario" if _is_rv(r) else "no",
                    "yes" if complete else "**no — incomplete**",
                    _fmt(_g(r, "allocated_total", None)),
                    _fmt(residual),
                    _pct(residual, order),
                    _fmt(completion),
                    _fmt(_g(r, "simulated_proceeds_kobo", None)),
                    _fmt(_g(r, "arrival_benchmark_proceeds_kobo", None)),
                    _fmt(_g(r, "slippage_kobo", None)),
                    _fmt(_g(r, "residual_notional_kobo", None)),
                    _fmt(_g(r, "blocked_session_count", 0)),
                ]
            )
            + " |"
        )
    lines = header + body
    lines += [
        "",
        "Residual shares and residual notional are shown for every policy, "
        "including the ones that completed, so an incomplete order is never "
        "read as a filled one.",
        "",
    ]
    return lines


def _assumption_block(result: Any) -> list[str]:
    request = _g(result, "request_id", "")
    lines = [
        "**Assumptions for this section**",
        "",
        "| Assumption | Value |",
        "|---|---|",
        "| order shares | " + _fmt(_g(result, "order_shares", None)) + " |",
        "| horizon sessions | " + _fmt(_g(result, "horizon_sessions", None)) + " |",
        "| first replay session | " + _fmt(_g(result, "start_session_date", None)) + " |",
        "| scenario tag | " + str(_g(result, "scenario_tag", "observed")) + " |",
        "| dataset id | " + str(_g(result, "dataset_id", "not supplied")) + " |",
        "| request id | " + str(request) + " |",
        "| calendar version | " + str(_g(result, "calendar_version", "not supplied")) + " |",
    ]
    arrival = _g(result, "arrival", None)
    if arrival is not None:
        lines += [
            "| arrival basis | " + str(_g(arrival, "basis", "not supplied")) + " |",
            "| arrival session | " + _fmt(_g(arrival, "session_date", None)) + " |",
            "| arrival price | " + _money(_g(arrival, "price_kobo", None)) + " |",
        ]
    return lines


def _policy_params_block(result: Any, params: Any) -> list[str]:
    rows: list[tuple[str, Any]] = []
    if params is not None:
        rows = [
            ("policy id", _g(params, "policy_id", "")),
            ("participation cap alpha", _g(params, "alpha", None)),
            ("capacity multiplier kappa", _g(params, "kappa", None)),
            ("trailing window W", _g(params, "window", None)),
            ("minimum prior sessions m", _g(params, "min_prior", None)),
            ("equal-share sessions S", _g(params, "sessions", None)),
            ("hard block on breach", _g(params, "hard_block_on_breach", None)),
            ("policy version", _g(params, "version", "")),
        ]
    lines = ["**Policy parameters**", "", "| Parameter | Value |", "|---|---|"]
    for name, value in rows:
        lines.append(f"| {name} | {_fmt(value) if value is not None else 'not applicable'} |")
    return lines


def _session_table(result: Any) -> list[str]:
    lines = [
        "**Per-session simulated allocation**",
        "",
        "| t | Session date | Volume shares | Reference price | Simulated "
        "allocation q_t (shares) | Remaining after | Participation q_t/V_t | "
        "Block code | Advisories | Quality flags |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in _rows(result):
        lines.append(
            "| "
            + " | ".join(
                [
                    _fmt(_g(row, "session_index", None)),
                    _fmt(_g(row, "session_date", None)),
                    _fmt(_g(row, "volume_shares", None)),
                    _fmt(_g(row, "reference_price_kobo", None)),
                    _fmt(_g(row, "allocated_shares", None)),
                    _fmt(_g(row, "remaining_after", None)),
                    _participation(_g(row, "participation", None)),
                    _block_code(_g(row, "block_code", None)),
                    ", ".join(_g(row, "advisories", ()) or ()) or "-",
                    ", ".join(_g(row, "quality_flags", ()) or ()) or "-",
                ]
            )
            + " |"
        )
    lines.append("")
    lines.append(
        "`n/a` participation means the session supplied no usable volume "
        "(missing, zero-volume or suspended): absence of data is never "
        "rendered as zero participation."
    )
    return lines


def _residual_block(result: Any) -> list[str]:
    order = _g(result, "order_shares", None)
    allocated = _g(result, "allocated_total", None)
    residual = _g(result, "residual_shares", None)
    complete = bool(_g(result, "complete", False))
    completion = _g(result, "completion_session_date", None)
    lines = [
        "**Completion and residual**",
        "",
        f"- order shares: {_fmt(order)}",
        f"- allocated shares across the replay: {_fmt(allocated)}",
        f"- residual shares after the replay: {_fmt(residual)} "
        f"({_pct(residual, order)} of the order)",
        "- status: "
        + ("complete" if complete else "**incomplete**"),
    ]
    if complete:
        lines.append(f"- completion session: {_fmt(completion)}")
    else:
        lines.append(
            "- the residual position is displayed alongside every figure in "
            "this section; the order is not complete."
        )
    return lines


def _policy_section(result: Any, params: Any) -> list[str]:
    title = _policy_title(result)
    badge = f" [{EX_POST_BADGE} — ex-post scenario]" if _is_rv(result) else ""
    lines = [
        f"## {title}{badge}",
        "",
        f"Policy version {_fmt(_g(result, 'policy_version', 'not supplied'))}; "
        f"scenario tag `{_g(result, 'scenario_tag', 'observed')}`.",
        "",
    ]
    if _is_rv(result):
        lines += [
            "> **Ex-post scenario.** This section renders an ex-post scenario, "
            "not an executable daily allocation rule: each session's allocation "
            "uses that session's *final* volume, which is only knowable after "
            "the close. Treat the numbers as a retrospectively-computed "
            "scenario for comparing what a volume-participation rule would "
            "have consumed.",
            "",
        ]
    lines += _assumption_block(result)
    lines += [""]
    lines += _policy_params_block(result, params)
    lines += [""]
    lines += _residual_block(result)
    lines += [""]
    lines += _session_table(result)
    lines += [""]
    blocked = _g(result, "blocked_session_count", 0)
    breaches = _g(result, "breach_session_count", 0)
    lines += [
        f"- sessions with a block code: {_fmt(blocked)}",
        f"- sessions with a participation-breach advisory: {_fmt(breaches)}",
    ]
    return lines


def _descriptive_section(descriptive: Any) -> list[str]:
    if descriptive is None:
        return []
    measures = tuple(_g(descriptive, "measures", ()) or ())
    if not measures:
        return []
    lines = [
        "## Descriptive measures (Layer A)",
        "",
        "Computed from the same as-of-clean dataset, not from the replay "
        "allocations.",
        "",
        "| Measure | Value | Numerator | Sample size | Window | Missing policy | "
        "Definition | Denominator |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for m in measures:
        lines.append(
            "| "
            + " | ".join(
                [
                    str(_g(m, "measure_id", "")),
                    _fmt(_g(m, "value", None)),
                    _fmt(_g(m, "numerator", None)),
                    _fmt(_g(m, "sample_size", None)),
                    _fmt(_g(m, "window", None)),
                    _fmt(_g(m, "missing_policy", None)),
                    _fmt(_g(m, "definition", None)).replace("|", "\\|"),
                    _fmt(_g(m, "denominator", None)).replace("|", "\\|"),
                ]
            )
            + " |"
        )
    lines += ["", "Dataset id: " + str(_g(descriptive, "dataset_id", "not supplied")), ""]
    return lines


def _assumptions_section(results: Sequence[Any], params_by_policy: dict[str, Any]) -> list[str]:
    lines = [
        "## Assumptions (all policies in this report)",
        "",
        "| Policy | S (EW) | alpha | kappa | W | m | hard block on breach | "
        "Arrival basis | Price convention |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        pid = _policy_title(r)
        params = params_by_policy.get(pid)
        arrival = _g(r, "arrival", None)
        lines.append(
            "| "
            + " | ".join(
                [
                    pid,
                    _fmt(_g(params, "sessions", None)),
                    _fmt(_g(params, "alpha", None)),
                    _fmt(_g(params, "kappa", None)),
                    _fmt(_g(params, "window", None)),
                    _fmt(_g(params, "min_prior", None)),
                    _fmt(_g(params, "hard_block_on_breach", None)),
                    str(_g(arrival, "basis", "not supplied")),
                    "session close (reference convention, not an observed fill price)",
                ]
            )
            + " |"
        )
    lines += [
        "",
        "The reference price is the session close under the chosen "
        "convention. Reference-price-valued proceeds are a modelling choice "
        "applied uniformly to every policy in this report; they are not "
        "observed execution prices.",
        "",
        "Arrival basis is stated explicitly per request. "
        "`PRECEDING_FIRST_ALLOCATION` is the contract default, "
        "`FIRST_REPLAY_SESSION` uses the first replayed session, and "
        "`LAST_PRE_START_SESSION` uses the last pre-start session (the demo "
        "baseline, ADR-2).",
        "",
    ]
    return lines


def _closing_section() -> list[str]:
    return [
        "## Vocabulary and disclaimer",
        "",
        "Locked vocabulary used throughout this report:",
        "",
        "- **simulated allocation** — a modelled share quantity, never a fill;",
        "- **reference-price-valued proceeds** — value at a declared reference "
        "price convention, not observed execution;",
        "- **ex-post scenario** — a computation over final session volumes, "
        "which is only knowable after the close.",
        "",
        ">" + STANDARD_DISCLAIMER,
        "",
    ]


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #


def render_markdown(
    results: Any,
    descriptive: Any = None,
    manifest: Any = None,
    params_by_policy: dict[str, Any] | None = None,
) -> str:
    """Render replay results to Markdown.

    ``results`` accepts a single result or a sequence. ``descriptive`` is an
    optional ``DescriptiveReport``; ``manifest`` is an optional
    ``DatasetManifest`` (its absence is rendered, not silently assumed).
    ``params_by_policy`` supplies the ``PolicyParams`` actually used per policy
    so the assumptions section reports real values rather than defaults.
    """
    rendered = _as_results(results)
    params_by_policy = dict(params_by_policy or {})

    lines: list[str] = []
    lines += _header(rendered, manifest)
    lines += [""]
    lines += _comparison_table(rendered)
    for result in rendered:
        pid = _policy_title(result)
        lines += _policy_section(result, params_by_policy.get(pid))
        lines += [""]
    lines += _descriptive_section(descriptive)
    lines += _assumptions_section(rendered, params_by_policy)
    lines += _closing_section()

    text = "\n".join(lines).rstrip() + "\n"
    # Guard the guard: never emit text that violates the locked vocabulary.
    from .vocabulary import check_report_text

    issues = check_report_text(text)
    if issues:
        raise ValueError(
            "render_markdown produced text that violates the locked vocabulary: "
            + "; ".join(issues)
        )
    return text


__all__ = ["render_markdown"]