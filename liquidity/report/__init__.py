"""Report layer: canonical bytes, locked vocabulary, markdown, figures.

Import surface:

* :func:`to_canonical_dict` / :func:`canonical_bytes` / :func:`canonical_sha256`
  — the float-free, deterministic hash basis for every id and every report;
* :func:`check_report_text` — the vocabulary lint (also available as
  :func:`liquidity.report.vocabulary.check_report_text`);
* :func:`render_markdown` — the locked-vocabulary human rendering;
* :func:`render_bundle` / :class:`ReportBundle` — the assembled report object;
* :func:`allocation_ladder_figure` / :func:`comparison_figure` — plotly figures
  (imported lazily so the canonical layer never requires plotly).

Consumers (notebook, application) reach this layer through
``liquidity.pipeline.render_bundle`` only.
"""

from __future__ import annotations

from .canonical import (
    CanonicalFloatError,
    canonical_bytes,
    canonical_json_text,
    canonical_sha256,
    to_canonical_dict,
)
from .markdown import render_markdown
from .render import ReportBundle, canonical_payload, render_bundle
from .vocabulary import (
    ALLOWLISTED_PHRASES,
    EX_POST_MARKER,
    FORBIDDEN_TERMS,
    LOCKED_VOCABULARY,
    STANDARD_DISCLAIMER,
    VocabularyViolation,
    check_report_text,
)

__all__ = [
    "ALLOWLISTED_PHRASES",
    "CanonicalFloatError",
    "EX_POST_MARKER",
    "FORBIDDEN_TERMS",
    "LOCKED_VOCABULARY",
    "ReportBundle",
    "STANDARD_DISCLAIMER",
    "VocabularyViolation",
    "allocation_ladder_figure",
    "canonical_bytes",
    "canonical_json_text",
    "canonical_payload",
    "canonical_sha256",
    "check_report_text",
    "comparison_figure",
    "render_bundle",
    "render_markdown",
    "to_canonical_dict",
]


def __getattr__(name: str):  # PEP 562 lazy figure exports
    if name in ("allocation_ladder_figure", "comparison_figure"):
        from . import figures

        return getattr(figures, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")