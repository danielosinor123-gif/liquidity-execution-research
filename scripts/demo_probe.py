"""Print the demo run summary: per-policy allocation, residual, and reference outcomes.

Run from the repo root:  python scripts/demo_probe.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from liquidity.pipeline import run_demo

out = run_demo(snapshot_root="data/work/demo-final", with_figures=False)
print("dataset rows:", out.build.row_count, "| id:", out.build.dataset_id[:20])
print("measures:", len(out.descriptive.measures))
for r in out.results:
    print(
        f"{r.policy_id:3} alloc={r.allocated_total:>9,} residual={r.residual_shares:>9,} "
        f"complete={r.complete} blocked={r.blocked_session_count} breach={r.breach_session_count} "
        f"proceeds={r.simulated_proceeds_kobo:,} kobo"
    )
print("arrival basis:", out.results[0].arrival.basis.value, "| price:", out.results[0].arrival.price_kobo)