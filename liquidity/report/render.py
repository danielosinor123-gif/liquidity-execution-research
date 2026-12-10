"""Report assembly: canonical bytes + markdown + figures, as one bundle.

``ReportBundle`` is what the notebook and the application receive. Its
``canonical_bytes`` are the platform's signed statement about the run (a pure
function of the results, the descriptive report and the manifest — never of the
clock), and ``canonical_sha256`` is the digest of those bytes. That digest is
what ``scripts/freeze_golden.py`` records for hand review and what a reviewer
recomputes to prove nothing moved underneath a conclusion.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from .canonical import canonical_bytes, canonical_sha256, to_canonical_dict
from .markdown import render_markdown
from .vocabulary import check_report_text


def _as_results(results: Any) -> list[Any]:
    if results is None:
        return []
    if isinstance(results, (list, tuple)):
        return list(results)
    if hasattr(results, "__iter__") and not hasattr(results, "__dataclass_fields__"):
        return list(results)
    return [results]


#: Manifest fields that are records of *when* a source was retrieved. They are
#: manifest metadata, not run content, and must never enter canonical bytes.
_MANIFEST_CLOCK_FIELDS = ("retrieval_started_utc", "retrieval_finished_utc")


def _canonical_manifest(manifest: Any) -> Any:
    """Timestamp-free projection of a manifest for canonical output."""
    if manifest is None:
        return None
    data = to_canonical_dict(manifest)
    if isinstance(data, dict):
        for key in _MANIFEST_CLOCK_FIELDS:
            data.pop(key, None)
    return data


@dataclass(frozen=True)
class ReportBundle:
    """Everything a consumer needs from one rendering.

    Fields:

    * ``canonical_bytes`` — canonical JSON bytes of the report payload;
    * ``canonical_sha256`` — hex digest of those bytes;
    * ``markdown`` — the human-readable rendering (locked vocabulary);
    * ``figures`` — ``policy_id -> plotly.Figure`` plus the ``comparison`` key;
    * ``generated`` — UTC text of the rendering event (report timestamps live
      here and in manifests only, never inside canonical bytes);
    * ``generated_by`` — the module and engine version that produced it;
    * ``vocabulary_issues`` — empty when the rendering is clean.
    """

    canonical_bytes: bytes
    canonical_sha256: str
    markdown: str
    figures: Mapping[str, Any] = field(default_factory=dict)
    generated: str = ""
    generated_by: str = ""
    vocabulary_issues: tuple[str, ...] = ()
    policy_ids: tuple[str, ...] = ()

    def figure_for(self, policy_id: str) -> Any:
        return self.figures.get(policy_id)


def canonical_payload(
    results: Sequence[Any], descriptive: Any = None, manifest: Any = None
) -> dict[str, Any]:
    """The canonical payload a bundle hashes. Deterministic by construction."""
    payload: dict[str, Any] = {"results": list(results)}
    if descriptive is not None:
        payload["descriptive"] = descriptive
    if manifest is not None:
        payload["manifest"] = manifest
    return to_canonical_dict(payload)


def render_bundle(
    results: Any,
    descriptive: Any = None,
    manifest: Any = None,
    params_by_policy: Mapping[str, Any] | None = None,
    with_figures: bool = True,
) -> ReportBundle:
    """Render results (and optionally a descriptive report + manifest) to a bundle.

    ``results`` accepts a single result or a sequence. ``manifest`` and
    ``descriptive`` are optional; their absence is rendered rather than assumed.
    ``params_by_policy`` lets the caller report the real policy parameters.
    """
    rendered = _as_results(results)

    markdown = render_markdown(
        rendered, descriptive, manifest, params_by_policy=params_by_policy
    )
    issues = tuple(check_report_text(markdown))

    figures: dict[str, Any] = {}
    if with_figures:
        from . import figures as _figures

        for result in rendered:
            pid = str(getattr(result, "policy_id", "unknown"))
            figures[pid] = _figures.allocation_ladder_figure(result)
        if rendered:
            figures["comparison"] = _figures.comparison_figure(rendered)

    # The canonical statement is a pure function of the run, never of the clock:
    # retrieval timestamps stay in the manifest and in the markdown, but are
    # projected out of the canonical payload so two runs of the same experiment
    # are byte-identical.
    blob = canonical_bytes(
        {
            "results": list(rendered),
            "descriptive": descriptive,
            "manifest": _canonical_manifest(manifest),
        }
    )
    return ReportBundle(
        canonical_bytes=blob,
        canonical_sha256=hashlib.sha256(blob).hexdigest(),
        markdown=markdown,
        figures=figures,
        generated=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        generated_by="liquidity.report.render",
        vocabulary_issues=issues,
        policy_ids=tuple(str(getattr(r, "policy_id", "unknown")) for r in rendered),
    )


__all__ = [
    "ReportBundle",
    "canonical_payload",
    "render_bundle",
]