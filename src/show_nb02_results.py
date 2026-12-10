"""The numbers behind notebook 02's claims — recompute them from the engine.

    python src/show_nb02_results.py

Prints the headline table, the deciding-session slice (no-trade run and spike),
and the residual discipline figures. Run it after any engine change to confirm
the published numbers still hold.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from liquidity import pipeline


def main() -> int:
    outcome = pipeline.run_demo(with_figures=False)
    print(f"dataset_id: {outcome.build.dataset_id}\n")
    print(
        f"{'policy':4} {'allocated':>12} {'residual':>12} {'complete':>9} "
        f"{'blocked':>8} {'breach':>7} {'proceeds_kobo':>18}"
    )
    print("-" * 80)
    for r in outcome.results:
        print(
            f"{r.policy_id:4} {r.allocated_total:>12,} {r.residual_shares:>12,} "
            f"{str(r.complete):>9} {r.blocked_session_count:>8} {r.breach_session_count:>7} "
            f"{r.simulated_proceeds_kobo:>18,}"
        )
    print()
    at = next(r for r in outcome.results if r.policy_id == "AT")
    ew = next(r for r in outcome.results if r.policy_id == "EW")
    print("Deciding sessions (no-trade run 21-24, spike 25, missing 26):")
    print(f"{'t':>3} {'volume':>12} {'EW alloc':>10} {'AT alloc':>10} {'AT capacity':>12} {'block':>22}")
    for t in (21, 22, 23, 24, 25, 26):
        a, e = at.rows[t - 1], ew.rows[t - 1]
        vol = f"{a.volume_shares:,}" if a.volume_shares is not None else "MISSING"
        cap = f"{a.capacity_used:,}" if a.capacity_used is not None else "-"
        blk = a.block_code.value if a.block_code else "-"
        print(f"{t:>3} {vol:>12} {e.allocated_shares:>10,} {a.allocated_shares:>10,} {cap:>12} {blk:>22}")
    print()
    print("Residual discipline (residual is always displayed next to proceeds):")
    for r in outcome.results:
        print(
            f"  {r.policy_id}: proceeds {r.simulated_proceeds_kobo:,} kobo, "
            f"residual {r.residual_shares:,} shares = {r.residual_notional_kobo:,} kobo"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())