"""Freeze hand-reviewable golden values for the demo run.

    python scripts/freeze_golden.py [--out tests/golden/demo_outcomes.json]

Runs the four demo policies through the facade, prints the per-policy outcomes,
and writes a JSON file recording the canonical sha256 of each policy's result
plus the dataset id and the demo parameters. A human reviews the printed table
BEFORE these values are trusted: auto-freezing would bake in whatever the
engine currently produces, silently or not (docs/blueprint-phase2.md, step 10).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from liquidity import pipeline
from liquidity.report.canonical import canonical_sha256


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="tests/golden/demo_outcomes.json")
    parser.add_argument("--seed", type=int, default=pipeline.DEFAULT_SEED)
    args = parser.parse_args()

    outcome = pipeline.run_demo(seed=args.seed, with_figures=False)

    print(f"dataset_id: {outcome.build.dataset_id}")
    print(f"rows: {outcome.build.row_count}")
    print()
    header = (
        f"{'policy':4} {'allocated':>12} {'residual':>12} {'complete':>9} "
        f"{'blocked':>8} {'breach':>7} {'proceeds_kobo':>18}  canonical_sha256"
    )
    print(header)
    print("-" * len(header))
    records = []
    for r in outcome.results:
        digest = canonical_sha256(r)
        print(
            f"{r.policy_id:4} {r.allocated_total:>12,} {r.residual_shares:>12,} "
            f"{str(r.complete):>9} {r.blocked_session_count:>8} {r.breach_session_count:>7} "
            f"{r.simulated_proceeds_kobo:>18,}  {digest[:16]}..."
        )
        records.append(
            {
                "policy_id": r.policy_id,
                "allocated_total": r.allocated_total,
                "residual_shares": r.residual_shares,
                "complete": r.complete,
                "blocked_session_count": r.blocked_session_count,
                "breach_session_count": r.breach_session_count,
                "simulated_proceeds_kobo": r.simulated_proceeds_kobo,
                "canonical_sha256": digest,
            }
        )

    payload = {
        "note": (
            "Hand-reviewed golden values. Review the printed table before trusting "
            "these hashes; re-freezing without review hides drift."
        ),
        "dataset_id": outcome.build.dataset_id,
        "seed": args.seed,
        "order_shares": pipeline.DEFAULT_ORDER_SHARES,
        "horizon_sessions": pipeline.DEFAULT_HORIZON_SESSIONS,
        "arrival_basis": pipeline.DEFAULT_ARRIVAL_BASIS,
        "engine_version": pipeline.ENGINE_VERSION,
        "policies": records,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print()
    print(f"written: {out}")
    print("REVIEW the table above, then commit the golden file.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())