"""Materialize the demo dataset to data/work/demo.parquet (+ manifest JSON).

    python scripts/build_demo_dataset.py [--profile DEMO] [--seed 20260101]

Writes a versioned analytical dataset through the same facade the notebook and
the application use (liquidity.pipeline only). Snapshots are content-addressed
under data/snapshots by default; override with LIQUIDITY_SNAPSHOT_ROOT.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from liquidity import pipeline
from liquidity.report.canonical import to_canonical_dict


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="DEMO")
    parser.add_argument("--seed", type=int, default=pipeline.DEFAULT_SEED)
    parser.add_argument("--out", default="data/work/demo.parquet")
    args = parser.parse_args()

    build = pipeline.build_synthetic_dataset(profile=args.profile, seed=args.seed)
    blocking = build.blocking_issues
    if blocking:
        for issue in blocking:
            print(f"REJECTED: {issue.code} {issue.detail}", file=sys.stderr)
        return 1

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sha = build.write_parquet(out)
    manifest_path = out.with_suffix(out.suffix + ".manifest.json")
    manifest_path.write_text(
        json.dumps(to_canonical_dict(build.manifest), indent=2, sort_keys=True),
        encoding="utf-8",
    )
    print(f"rows: {build.row_count}")
    print(f"dataset_id: {build.dataset_id}")
    print(f"parquet: {out} (sha256 {sha[:16]}...)")
    print(f"manifest: {manifest_path}")
    print(f"licensing_mode: {getattr(build.manifest, 'licensing_mode', 'unknown')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())