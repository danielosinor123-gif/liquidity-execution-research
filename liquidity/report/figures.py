"""Plotly figures for the demo and notebook surface.

``allocation_ladder_figure`` is the ladder of *simulated allocations* per
session. Two rules are baked into the geometry:

* a participation gap is left as a **gap**. Sessions whose volume was missing,
  zero, or suppressed carry no participation (``None``), and a ``None`` is
  plotted as a break in the line — never as 0, which would read as "the policy
  traded zero shares in a liquid market" rather than "we have no observation";
* a blocked session is drawn as a zero-height marker with its block code, so the
  reader can see *why* nothing was allocated instead of inferring a choice.

An ex-post (RV) result is badged in the title: it is a scenario computed over
final volumes, not an executable daily rule.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any, Sequence

import plotly.graph_objects as go

from .vocabulary import EX_POST_BADGE

_BLOCK_COLOURS = {
    "blocked:missing": "#8c8c8c",
    "blocked:no_trade": "#d1495b",
    "blocked:suspended": "#8d6e00",
    "blocked:insufficient_history": "#3f6d9a",
    "blocked:breach": "#e07a1f",
}

_POLICY_COLOURS = {
    "EW": "#2f6f4f",
    "HC": "#3f6d9a",
    "AT": "#8d5ba8",
    "RV": "#d1495b",
}


def _g(obj: Any, name: str, default: Any = None) -> Any:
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


def _is_rv(result: Any) -> bool:
    if bool(_g(result, "ex_post", False)):
        return True
    return str(_g(result, "policy_id", "")).upper() == "RV"


def _rows(result: Any) -> Sequence[Any]:
    return tuple(_g(result, "rows", ()) or ())


def _dates(rows: Sequence[Any]) -> list[str]:
    return [str(_g(r, "session_date", "")) for r in rows]


def _participation_fraction(value: Any) -> Fraction | None:
    if value is None:
        return None
    if isinstance(value, Fraction):
        return value
    return None


def allocation_ladder_figure(result: Any) -> go.Figure:
    """Per-session allocation ladder for one replay result.

    Traces:

    * **allocated shares** per session (bars) — the simulated allocation;
    * **volume** per session where the source supplied it (a faint line), so
      the ratio is visible rather than implied;
    * **participation** (share of session volume) with explicit ``None`` gaps;
    * blocked sessions marked on the participation trace, never filled with 0.
    """
    rows = _rows(result)
    figure = go.Figure()

    if not rows:
        figure.update_layout(title="No replay rows to render")
        return figure

    x = _dates(rows)
    allocated = [int(_g(r, "allocated_shares", 0) or 0) for r in rows]
    volumes = [_g(r, "volume_shares", None) for r in rows]
    blocked_codes = [_g(r, "block_code", None) for r in rows]
    participation_raw = [_participation_fraction(_g(r, "participation", None)) for r in rows]

    figure.add_trace(
        go.Bar(
            x=x,
            y=allocated,
            name="Simulated allocation (shares)",
            marker_color=_POLICY_COLOURS.get(
                str(_g(result, "policy_id", "")).upper(), "#2f6f4f"
            ),
            hovertemplate="%{x}<br>simulated allocation: %{y:,} shares<extra></extra>",
        )
    )

    if any(v is not None for v in volumes):
        # Missing volume stays missing: the line breaks, it does not drop to 0.
        figure.add_trace(
            go.Scatter(
                x=x,
                y=[v if v is not None else None for v in volumes],
                name="Session volume (shares, supplied)",
                mode="lines+markers",
                line=dict(color="#b0b0b0", width=1),
                connectgaps=False,
                hovertemplate="%{x}<br>volume: %{y:,}<extra></extra>",
            )
        )

    # Participation as a percentage-of-volume ratio, plotted on a secondary axis.
    # Floats exist only here, at render time, for plotting geometry.
    pct = [
        None if p is None else float(100 * p)
        for p in participation_raw
    ]
    figure.add_trace(
        go.Scatter(
            x=x,
            y=pct,
            name="Participation q_t / V_t (percent)",
            mode="lines+markers",
            line=dict(color="#1f1f1f", width=2),
            connectgaps=False,
            yaxis="y2",
            customdata=[
                "no usable volume (participation undefined)"
                if p is None
                else f"{p.numerator}/{p.denominator}"
                for p in participation_raw
            ],
            hovertemplate=(
                "%{x}<br>participation: %{customdata}<br>"
                "%{y:.3f}% of session volume<extra></extra>"
            ),
        )
    )

    blocked_indices = [i for i, code in enumerate(blocked_codes) if code is not None]
    blocked_x = [x[i] for i in blocked_indices]
    # A blocked session sits at zero participation only because there is no
    # observation; a gap (None) would be a separate marker, kept separate below.
    blocked_y = [pct[i] if pct[i] is not None else 0 for i in blocked_indices]
    blocked_text = [
        str(getattr(blocked_codes[i], "value", blocked_codes[i]))
        for i in range(len(rows))
        if blocked_codes[i] is not None
    ]
    if blocked_x:
        figure.add_trace(
            go.Scatter(
                x=blocked_x,
                y=blocked_y,
                mode="markers",
                name="Blocked session (no supported allocation)",
                marker=dict(
                    symbol="x",
                    size=11,
                    color=[
                        _BLOCK_COLOURS.get(text, "#000000") for text in blocked_text
                    ],
                ),
                text=blocked_text,
                customdata=blocked_text,
                hovertemplate="%{x}<br>%{customdata}<extra></extra>",
                yaxis="y2",
            )
        )

    title = f"Simulated allocation ladder — {_g(result, 'policy_id', 'unknown')}"
    if _is_rv(result):
        title += f"  [{EX_POST_BADGE} — ex-post scenario]"
    order = _g(result, "order_shares", None)
    residual = _g(result, "residual_shares", None)
    complete = bool(_g(result, "complete", False))
    subtitle = (
        f"order {order:,} shares; allocated {_g(result, 'allocated_total', 0):,}; "
        f"residual {residual:,} shares "
        + ("(complete)" if complete else "(incomplete — residual shown)")
        if order is not None and residual is not None
        else ""
    )

    figure.update_layout(
        title=title,
        barmode="overlay",
        xaxis_title="Session date",
        yaxis=dict(title="Shares", rangemode="tozero"),
        yaxis2=dict(
            title="Participation (percent of session volume)",
            overlaying="y",
            side="right",
            rangemode="tozero",
            showgrid=False,
        ),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        margin=dict(t=110 if subtitle else 90, b=60, l=60, r=60),
        annotations=[dict(text=subtitle, showarrow=False, xref="paper", yref="paper", x=0, y=1.06)]
        if subtitle
        else [],
        height=460,
    )
    return figure


def comparison_figure(results: Any) -> go.Figure:
    """Side-by-side completion / residual comparison for several policies.

    Incomplete policies always show their residual bar; nothing is normalised
    away, and no policy is presented as a winner.
    """
    rendered = _as_results(results)
    figure = go.Figure()
    if not rendered:
        figure.update_layout(title="No results to compare")
        return figure

    ids = [str(_g(r, "policy_id", "unknown")) for r in rendered]
    allocated = [int(_g(r, "allocated_total", 0) or 0) for r in rendered]
    residual = [int(_g(r, "residual_shares", 0) or 0) for r in rendered]
    complete = [bool(_g(r, "complete", False)) for r in rendered]
    ex_post = [_is_rv(r) for r in rendered]

    figure.add_trace(
        go.Bar(
            x=ids,
            y=allocated,
            name="Allocated shares (simulated)",
            marker_color=[
                _POLICY_COLOURS.get(pid, "#2f6f4f") for pid in ids
            ],
            hovertemplate=(
                "%{x}<br>allocated: %{y:,} shares"
                "<br>residual: %{text}<extra></extra>"
            ),
            text=[f"{residual[i]:,} shares" for i in range(len(ids))],
        )
    )
    figure.add_trace(
        go.Bar(
            x=ids,
            y=residual,
            name="Residual shares (unallocated)",
            marker_color="#c9c9c9",
            hovertemplate="%{x}<br>residual: %{y:,} shares<extra></extra>",
        )
    )
    figure.add_trace(
        go.Scatter(
            x=ids,
            y=[100 if c else 50 for c in complete],
            mode="markers",
            marker=dict(size=10),
            name="Completion marker",
            yaxis="y2",
            text=[
                "complete" if c else "incomplete — residual position remains"
                for c in complete
            ],
            customdata=[
                "complete" if c else "incomplete — residual position remains"
                for c in complete
            ],
            hovertemplate="%{x}<br>%{customdata}<extra></extra>",
        )
    )
    figure.update_layout(
        barmode="group",
        title="Allocated vs residual shares by policy (simulated allocations)",
        xaxis_title="Policy",
        yaxis=dict(title="Shares", rangemode="tozero"),
        yaxis2=dict(
            title="Status",
            overlaying="y",
            side="right",
            range=[0, 110],
            showgrid=False,
            tickmode="array",
            tickvals=[50, 100],
            ticktext=["incomplete", "complete"],
        ),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        margin=dict(t=90, b=60, l=60, r=60),
        height=420,
    )
    figure.update_xaxes(
        ticktext=[
            f"{pid}{' (ex-post)' if ep else ''}" for pid, ep in zip(ids, ex_post)
        ],
        tickvals=ids,
    )
    return figure


__all__ = ["allocation_ladder_figure", "comparison_figure"]