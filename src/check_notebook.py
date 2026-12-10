"""Verify a notebook was executed cleanly: every cell ran, zero error outputs.

    python src/check_notebook.py notebooks/01_liquidity_exploration.ipynb
"""

from __future__ import annotations

import sys
from pathlib import Path

import nbformat


def check(path: Path) -> int:
    notebook = nbformat.read(path, as_version=4)
    code_cells = [c for c in notebook.cells if c.cell_type == "code"]
    unexecuted = [c for c in code_cells if c.get("execution_count") is None]
    errors = [
        output
        for c in code_cells
        for output in c.get("outputs", [])
        if output.get("output_type") == "error"
    ]
    print(
        f"{path.name}: {len(code_cells)} code cells, "
        f"{len(unexecuted)} unexecuted, {len(errors)} error outputs"
    )
    if unexecuted:
        print("  UNEXECUTED cells remain — run src/run_notebook.py first", file=sys.stderr)
        return 1
    if errors:
        for output in errors:
            print(f"  ERROR: {output.get('ename')}: {output.get('evalue')}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(check(Path(sys.argv[1])))