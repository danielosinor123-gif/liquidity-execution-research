"""Execute a notebook headlessly with nbclient and report exactly which cell failed.

    python src/run_notebook.py notebooks/01_liquidity_exploration.ipynb

Bare `jupyter` is unreliable on this machine; nbclient names the failing cell.
"""

from __future__ import annotations

import sys
from pathlib import Path

import nbclient
import nbformat


def run(path: Path) -> int:
    notebook = nbformat.read(path, as_version=4)
    client = nbclient.NotebookClient(notebook, timeout=600, kernel_name="python3")
    try:
        client.execute()
    except nbclient.exceptions.CellExecutionError as exc:
        print(f"FAILED {path}: {exc}", file=sys.stderr)
        for cell in notebook.cells:
            for output in cell.get("outputs", []):
                if output.get("output_type") == "error":
                    print(
                        f"  cell {cell.get('execution_count')}: "
                        f"{output.get('ename')}: {output.get('evalue')}",
                        file=sys.stderr,
                    )
        return 1
    nbformat.write(notebook, path)
    error_outputs = sum(
        1
        for cell in notebook.cells
        for output in cell.get("outputs", [])
        if output.get("output_type") == "error"
    )
    print(f"OK {path}: {len(notebook.cells)} cells, {error_outputs} error outputs")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(Path(sys.argv[1])))