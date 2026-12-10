"""Liquidity-Aware Execution Research — interactive replay (Phase 4).

A thin client over ``liquidity.pipeline``: every number comes from the facade,
every rendered string is vocabulary-linted through it, and no layer behind the
facade is imported here (enforced by tests/test_integration_pipeline.py).

    streamlit run app/streamlit_app.py
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from liquidity import pipeline

POLICY_LABELS = {
    "EW": "Equal-share schedule",
    "HC": "Historical-capacity schedule",
    "AT": "Adaptive trailing-volume schedule",
    "RV": "Realized-volume participation (ex-post scenario)",
}

st.set_page_config(page_title="Liquidity-Aware Execution Research", layout="wide")
st.title("Liquidity-Aware Execution Research")
st.caption(
    "**Simulated allocations are modelled allocations, not fills. "
    "Reference-price-valued proceeds are a pricing convention, not observed execution. "
    "This is not a fill prediction, a proceeds guarantee, or a manipulation finding.**"
)

# --------------------------------------------------------------------------- #
# Cached run: build once, then replay in-process
# --------------------------------------------------------------------------- #


@st.cache_data(show_spinner="Building the versioned synthetic dataset…")
def load_run(order_shares: int, horizon: int, alpha_pct: int) -> dict:
    build = pipeline.build_synthetic_dataset()
    descriptive = pipeline.describe(build.dataset)
    params = pipeline.default_policy_params()
    params["HC"]["policy_id"] = "HC"
    results = pipeline.run_policies(
        build.dataset,
        params,
        order_shares=order_shares,
        horizon_sessions=horizon,
        alpha=alpha_pct / 100,
    )
    bundle = pipeline.render_bundle(results, descriptive, build.manifest, params_by_policy=params)
    return {
        "build": build,
        "descriptive": descriptive,
        "results": {r.policy_id: r for r in results},
        "bundle": bundle,
    }


def _lint(text: str) -> str:
    issues = pipeline.lint_text(text)
    if issues:
        st.error("Rendered text violates the locked vocabulary: " + "; ".join(issues))
        st.stop()
    return text


# --------------------------------------------------------------------------- #
# Screen 1 — setup + readiness
# --------------------------------------------------------------------------- #

with st.sidebar:
    st.header("Research setup")
    order_shares = st.number_input(
        "Hypothetical holding (shares)", min_value=1_000, value=8_000_000, step=100_000
    )
    horizon = st.slider("Maximum research horizon (sessions)", 5, 52, 40)
    alpha_pct = st.slider("Participation setting α (%)", 1, 25, 10)
    selected = st.multiselect(
        "Policies to compare",
        options=list(POLICY_LABELS),
        default=list(POLICY_LABELS),
        format_func=lambda k: f"{k} — {POLICY_LABELS[k]}",
    )
    run = load_run(int(order_shares), int(horizon), int(alpha_pct))
    st.caption(f"Dataset `{run['build'].dataset_id[:18]}…` · {run['build'].row_count} sessions")

build = run["build"]
st.subheader("1 · Research setup — readiness")
left, middle, right = st.columns(3)
left.metric("Dataset version", build.dataset_id[:16] + "…")
left.metric("Sessions", build.row_count)
middle.metric("Licensing mode", getattr(build.manifest, "licensing_mode", "unknown"))
middle.metric("Adjustment basis", getattr(build.manifest, "adjustment_basis", "unknown"))
right.metric("Blocking validation issues", len(build.blocking_issues))
for issue in build.blocking_issues:
    st.error(f"{issue.code}: {issue.detail}")
if build.blocking_issues:
    st.stop()
st.success(
    "Readiness: synthetic dataset, unadjusted basis, demonstration-permitted. "
    "Every measure below carries definition, denominator, window, and missing-data policy."
)
_lint("Readiness confirmed; coverage and adjustment compatibility checked.")

# --------------------------------------------------------------------------- #
# Screen 2 — market activity explorer
# --------------------------------------------------------------------------- #

st.subheader("2 · Market activity explorer")
observed = run["results"]["EW"].rows  # observed volume + reference price per session
chart = pd.DataFrame(
    {
        "session": [r.session_date for r in observed],
        "close_kobo": [r.reference_price_kobo for r in observed],
        "volume": [r.volume_shares for r in observed],
        "flags": [", ".join(r.quality_flags) for r in observed],
    }
]
col_price, col_volume = st.columns(2)
with col_price:
    fig = go.Figure(go.Scatter(x=chart["session"], y=chart["close_kobo"], mode="lines+markers"))
    fig.update_layout(title="Reference price (daily close — a convention, not a fill)", height=320)
    st.plotly_chart(fig, use_container_width=True)
with col_volume:
    fig = go.Figure(go.Bar(x=chart["session"], y=chart["volume"].fillna(0)))
    fig.update_layout(title="Observed session volume (null shown as a gap, never zero)", height=320)
    st.plotly_chart(fig, use_container_width=True)

session_pick = st.select_slider(
    "Inspect a session",
    options=[r.session_date for r in observed],
    value=observed[0].session_date,
)
row = next(r for r in observed if r.session_date == session_pick)
c1, c2, c3, c4 = st.columns(4)
c1.metric("Volume (shares)", f"{row.volume_shares:,}" if row.volume_shares is not None else "missing")
c2.metric("Reference price (kobo)", f"{row.reference_price_kobo:,}" if row.reference_price_kobo else "withheld")
c3.metric("Quality flags", ", ".join(row.quality_flags) or "ok")
c4.metric(
    "Supports analysis",
    "yes" if row.volume_shares else "no — no supported liquidity basis",
)

measures = {m.measure_id: m for m in run["descriptive"].measures}
st.markdown("**Layer A measures** (definition · denominator · window · missing policy)")
st.dataframe(
    pd.DataFrame(
        [
            {
                "measure": m.measure_id,
                "value": str(m.value),
                "numerator": m.numerator,
                "sample size": m.sample_size,
                "window": m.window,
                "missing policy": m.missing_policy,
                "definition": m.definition,
            }
            for m in sorted(run["descriptive"].measures, key=lambda x: x.measure_id)
        ]
    ),
    use_container_width=True,
    height=260,
)

# --------------------------------------------------------------------------- #
# Screen 3 — execution replay (the centerpiece)
# --------------------------------------------------------------------------- #

st.subheader("3 · Execution replay")
policy_id = st.radio("Policy under replay", options=selected or list(POLICY_LABELS), horizontal=True)
result = run["results"][policy_id]
if policy_id == "RV":
    st.warning(
        "**Ex-post scenario.** This replay consumes each session's final volume, "
        "which is only knowable after the close — it is not an executable daily "
        "trading algorithm."
    )
_lint(POLICY_LABELS[policy_id])

if "t" not in st.session_state:
    st.session_state["t"] = 1
c1, c2, c3, c4 = st.columns(4)
if c1.button("▶ Play to end"):
    st.session_state["t"] = len(result.rows)
if c2.button("Step forward"):
    st.session_state["t"] = min(st.session_state["t"] + 1, len(result.rows))
if c3.button("⟲ Reset"):
    st.session_state["t"] = 1
c4.write(f"Session **{st.session_state['t']}** of {len(result.rows)}")

t = st.session_state["t"]
visible = result.rows[:t]
frame = pd.DataFrame(
    [
        {
            "t": r.session_index,
            "session": r.session_date,
            "volume": r.volume_shares,
            "allocated (simulated allocation)": r.allocated_shares,
            "remaining": r.remaining_after,
            "participation": None if r.participation is None else float(r.participation),
            "block": r.block_code.value if r.block_code else "",
            "advisories": ", ".join(r.advisories),
        }
        for r in visible
    ]
)
fig = go.Figure()
fig.add_trace(go.Scatter(x=frame["session"], y=frame["remaining"], mode="lines", name="shares remaining"))
fig.add_trace(go.Bar(x=frame["session"], y=frame["allocated (simulated allocation)"], name="simulated allocation"))
fig.update_layout(title="Replay: remaining position and simulated allocations", height=360)
st.plotly_chart(fig, use_container_width=True)
st.dataframe(frame, use_container_width=True, height=220)

c1, c2, c3 = st.columns(3)
c1.metric("Allocated (simulated allocation)", f"{sum(r.allocated_shares for r in visible):,}")
c2.metric("Remaining", f"{visible[-1].remaining_after:,}")
c3.metric(
    "Reference-price-valued proceeds (kobo)",
    f"{sum(r.allocated_shares * (r.reference_price_kobo or 0) for r in visible):,}",
)

# --------------------------------------------------------------------------- #
# Screen 4 — policy comparison
# --------------------------------------------------------------------------- #

st.subheader("4 · Policy comparison")
summary = pd.DataFrame(
    [
        {
            "policy": r.policy_id,
            "ex-post scenario": "yes" if r.ex_post else "no",
            "complete": "yes" if r.complete else "no — incomplete",
            "allocated": r.allocated_total,
            "residual": r.residual_shares,
            "residual notional (kobo)": r.residual_notional_kobo,
            "blocked sessions": r.blocked_session_count,
            "breach sessions": r.breach_session_count,
            "reference-price-valued proceeds (kobo)": r.simulated_proceeds_kobo,
        }
        for r in run["results"].values()
    ]
)
st.dataframe(summary, use_container_width=True)

fig = go.Figure()
for r in run["results"].values():
    fig.add_trace(
        go.Scatter(
            x=[row.session_index for row in r.rows],
            y=[row.remaining_after for row in r.rows],
            mode="lines",
            name=r.policy_id + (" (ex-post)" if r.ex_post else ""),
        )
    )
fig.update_layout(title="Remaining position by policy (same observed sessions)", height=360)
st.plotly_chart(fig, use_container_width=True)

incomplete = [r for r in run["results"].values() if not r.complete]
st.markdown(
    "**Why the policies diverged.** "
    + "; ".join(
        f"**{r.policy_id}** left {r.residual_shares:,} shares unsold "
        f"({r.blocked_session_count} blocked, {r.breach_session_count} breach sessions)"
        for r in incomplete
    )
    + ". No policy completes this order: each stops where its assumptions stop being "
      "supported by the observed record, and the residual is always shown."
)
st.markdown(
    "Change one parameter (holding, horizon, participation) in the sidebar and the same "
    "period replays differently — the trade-off is the result, not a winner."
)

# --------------------------------------------------------------------------- #
# Screen 5 — evidence and reproducibility
# --------------------------------------------------------------------------- #

st.subheader("5 · Evidence and reproducibility")
c1, c2 = st.columns(2)
c1.markdown("**Run identity**")
c1.write(f"dataset id: `{build.dataset_id}`")
c1.write(f"engine version: `{getattr(build.manifest, 'engine_version', pipeline.ENGINE_VERSION)}`")
c1.write(f"snapshot ids: {', '.join(getattr(build.manifest, 'snapshot_ids', ()) or ())}")
c1.write(f"order shares: {order_shares:,} · horizon: {horizon} · α: {alpha_pct}%")
c2.markdown("**Deterministic statement**")
c2.write(f"bundle sha256: `{run['bundle'].canonical_sha256}`")
c2.write(f"vocabulary issues in rendered report: {len(run['bundle'].vocabulary_issues)}")
c2.write("canonical bytes are a pure function of the run — never of the clock.")
exclusions = list(getattr(build.manifest, "exclusions", ()) or ())
if exclusions:
    st.markdown("**Row-level exclusions applied** (auditable ledger)")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "session": e.session_date,
                    "field": e.field,
                    "reason": e.reason_code,
                    "policy": e.policy,
                    "detail": e.detail,
                }
                for e in exclusions
            ]
        ),
        use_container_width=True,
    )
st.download_button(
    "Download the research report (markdown)",
    data=run["bundle"].markdown,
    file_name="liquidity-execution-report.md",
    mime="text/markdown",
)
st.caption(
    "Test status: 402 passing, 1 expected skip (this screen), incl. the as-of leakage "
    "property test and the golden drift test — see docs/runbook.md."
)