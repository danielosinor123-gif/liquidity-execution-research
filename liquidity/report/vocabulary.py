"""The locked vocabulary (docs/contracts.md sections 4, 6; README).

This module is the machine-enforced half of a promise made in prose: the
platform never predicts a fill, never guarantees a price, never assigns a
probability to a constructed scenario, and never lets an ex-post (realized
volume) result lose its badge.

``check_report_text`` is a *lint*: it returns a list of human-readable issues
and an empty list means "clean". Anything rendered for a human — markdown, a
report body, a chart caption — is passed through it before it ships (see
tests/test_report_canonical.py, which turns the lint into a test gate).

Two directions are enforced:

**Forbidden** — probability language for stress results, prediction language,
guarantee language, and the word "VWAP" unless a traded-value basis is declared.

**Required** — any text that renders an RV (realized-volume) result must contain
the phrase "ex-post scenario". RV is permanently badged: it consumes a session's
*final* volume, which is only knowable after the close, so it is a scenario, not
an executable daily algorithm.
"""

from __future__ import annotations

import re

# --------------------------------------------------------------------------- #
# Required vocabulary
# --------------------------------------------------------------------------- #

#: Phrase that must appear in any rendering of an RV result.
EX_POST_MARKER = "ex-post scenario"

#: Spellings we accept for the marker (case-insensitive, hyphen-insensitive).
#: The full phrase is required: a bare "ex-post" badge alone is not enough for a
#: text rendering of an RV result.
EX_POST_MARKER_VARIANTS: tuple[str, ...] = (
    "ex-post-scenario",
    "ex-post-scenarios",
)

#: Short badge used on charts and column headers (the full phrase lives in the
#: accompanying narrative, which the lint checks).
EX_POST_BADGE = "EX-POST"

#: Markers that identify a rendering as an ex-post (RV) result. Matched on word
#: boundaries so bare "rv" cannot fire inside an unrelated word.
EX_POST_TRIGGERS: tuple[str, ...] = (
    r"realized[-_ ]volume",
    r"\brv\b",
    r"\bex[-_ ]post\b",
)

#: The locked vocabulary of the platform (README).
LOCKED_VOCABULARY: tuple[str, ...] = (
    "simulated allocation",
    "reference-price-valued proceeds",
    "ex-post scenario",
)

# --------------------------------------------------------------------------- #
# Forbidden vocabulary
# --------------------------------------------------------------------------- #

# (term, why) — matched case-insensitively, starting on a word boundary, and
# allowed to be a prefix of a longer word ("guarantee" catches "guaranteed").
FORBIDDEN_TERMS: tuple[tuple[str, str], ...] = (
    # Guarantee language: nothing here is a promise.
    ("guarantee", "no outcome in this platform is guaranteed"),
    ("risk-free", "no outcome in this platform is risk-free"),
    ("riskless", "no outcome in this platform is riskless"),
    ("sure thing", "no outcome in this platform is certain"),
    ("certain to", "no outcome in this platform is certain"),
    ("no downside", "no outcome in this platform is without downside"),
    ("cannot lose", "no outcome in this platform is safe"),
    # Prediction language: simulated allocations are not predicted fills.
    ("predict", "simulated allocations are not predicted fills"),
    ("forecast", "simulated allocations are not forecasts"),
    ("prediction", "simulated allocations are not predictions"),
    ("predictable", "simulated allocations are not predictable"),
    ("fill predictor", "this platform is not a fill predictor"),
    ("will fill", "a simulated allocation is not a fill"),
    ("expected fill", "a simulated allocation is not a fill"),
    ("expected return", "reference-price proceeds are not an expected return"),
    ("expected value", "reference-price proceeds are not an expected value"),
    ("we expect", "reports state computed results, not expectations"),
    ("expected to complete", "completion is a measured result, never an expectation"),
    # Probability language, forbidden for stress scenarios in particular.
    ("probability", "stress scenarios are deterministic; no probability is assigned"),
    ("probabilistic", "stress scenarios are deterministic; no probability is assigned"),
    ("likely", "no likelihood is assigned to any scenario"),
    ("likelihood", "no likelihood is assigned to any scenario"),
    ("chance", "no chance is assigned to any scenario"),
    ("odds", "no odds are assigned to any scenario"),
    ("p-value", "no significance claim is made"),
    ("confidence interval", "no significance claim is made"),
    ("confidence level", "no significance claim is made"),
    ("statistically significant", "no significance claim is made"),
    ("stochastic", "scenarios are named and constructed, not stochastic"),
    # Comparative / promotional claims: no winning strategy is manufactured.
    ("outperform", "comparisons state measured outcomes, not superiority"),
    ("optimal strategy", "no policy is presented as optimal"),
    ("best strategy", "no policy is presented as best"),
    ("free lunch", "no policy is presented as free of trade-offs"),
    ("effortless", "no policy is presented as effort-free"),
)

#: A "VWAP"-like number is permitted only when the source supplies traded value
#: AND volume. Any of these markers declares that basis in the surrounding text.
TRADED_VALUE_BASIS_MARKERS: tuple[str, ...] = (
    "traded value",
    "traded-value",
    "traded_value",
    "traded value and volume supplied",
    "value-weighted basis",
)

# --------------------------------------------------------------------------- #
# Allowlist — phrases that are permitted even though they contain a forbidden
# term, because they are the standard disclaimer or the locked vocabulary.
# --------------------------------------------------------------------------- #

ALLOWLISTED_PHRASES: tuple[str, ...] = (
    # The standard disclaimer block, verbatim (see STANDARD_DISCLAIMER).
    "not a fill prediction, a proceeds guarantee, or a manipulation finding",
    "not a fill prediction",
    "a proceeds guarantee",
    "proceeds guarantee",
    "does not guarantee",
    "no guarantee",
    "not a guarantee",
    "does not predict",
    "not predicted fills",
    "not executable fills",
    "not a fill predictor",
    "not a prediction",
    "never predicts",
    "never predicted",
    "assigns no probability",
    "no probability assigned",
    "deterministic, not probabilistic",
    "no likelihood assigned",
    # Locked vocabulary itself (must always be allowed).
    "simulated allocation",
    "simulated allocations",
    "reference-price-valued proceeds",
    "ex-post scenario",
    "ex-post scenarios",
    "ex-post",
    # Structural statements that mention the capability we do NOT claim.
    "never guaranteed",
    "no strategy is guaranteed",
    "not described as executable",
)

#: The standard disclaimer appended to every rendered report.
STANDARD_DISCLAIMER = (
    "Simulated allocations are modelled allocations, not fills. "
    "Reference-price-valued proceeds are a pricing convention, not observed "
    "execution. This is not a fill prediction, a proceeds guarantee, or a "
    "manipulation finding."
)


def _mask(text: str, phrases: tuple[str, ...]) -> str:
    """Blank out allowlisted phrases (case-insensitive) so their contents are
    not scanned for forbidden terms. Offsets are preserved."""
    chars = list(text)
    lowered = text.lower()
    for phrase in phrases:
        needle = phrase.lower()
        start = 0
        while True:
            idx = lowered.find(needle, start)
            if idx < 0:
                break
            for i in range(idx, idx + len(needle)):
                chars[i] = " "
            start = idx + len(needle)
    return "".join(chars)


def _normalise_ex_post_marker(text: str) -> str:
    lowered = text.lower().replace("\u2011", "-").replace("\u2010", "-").replace("\u00ad", "")
    return re.sub(r"[\s\-_]+", "-", lowered)


def has_ex_post_marker(text: str) -> bool:
    """True when the text carries the full ex-post phrase in any accepted spelling.

    Only the complete phrase counts: a bare "EX-POST" badge on its own does not
    discharge the obligation, because the phrase is what tells a reader that the
    numbers are a scenario rather than a record of executable allocations.
    """
    compact = _normalise_ex_post_marker(text)
    return any(variant in compact for variant in EX_POST_MARKER_VARIANTS)


def declares_traded_value_basis(text: str) -> bool:
    """True when the text declares that traded value (and volume) were supplied."""
    lowered = text.lower()
    return any(marker in lowered for marker in TRADED_VALUE_BASIS_MARKERS)


def check_report_text(text: str) -> list[str]:
    """Lint rendered text against the locked vocabulary.

    Returns a list of issues; empty means clean. Pure function of the text.
    """
    if not isinstance(text, str):
        raise TypeError(f"check_report_text expects str, got {type(text).__name__}")

    issues: list[str] = []
    masked = _mask(text.lower(), ALLOWLISTED_PHRASES)

    for term, reason in FORBIDDEN_TERMS:
        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(term)}")
        match = pattern.search(masked)
        if match:
            start = max(0, match.start())
            snippet = text[start : match.end() + 24].splitlines()[0].strip()
            issues.append(
                f"forbidden term {term!r} ({reason}); found near {snippet!r}"
            )

    lowered = text.lower()
    rendered_ex_post = any(re.search(trigger, lowered) for trigger in EX_POST_TRIGGERS)
    if rendered_ex_post and not has_ex_post_marker(text):
        issues.append(
            f"ex-post result rendered without the required marker {EX_POST_MARKER!r} "
            "(RV consumes final volume; it is a scenario, not an algorithm)"
        )

    if "vwap" in lowered and not declares_traded_value_basis(text):
        issues.append(
            "'VWAP' used without a declared traded-value basis; an average of daily "
            "closes is never called VWAP"
        )

    return issues


def require_clean_report_text(text: str) -> str:
    """Return the text unchanged, raising ``VocabularyViolation`` if it is dirty."""
    issues = check_report_text(text)
    if issues:
        raise VocabularyViolation(issues)
    return text


class VocabularyViolation(ValueError):
    """Raised when rendered text violates the locked vocabulary."""

    def __init__(self, issues: list[str]) -> None:
        self.issues = list(issues)
        super().__init__("; ".join(self.issues))


__all__ = [
    "ALLOWLISTED_PHRASES",
    "EX_POST_MARKER",
    "EX_POST_MARKER_VARIANTS",
    "EX_POST_TRIGGERS",
    "FORBIDDEN_TERMS",
    "LOCKED_VOCABULARY",
    "STANDARD_DISCLAIMER",
    "TRADED_VALUE_BASIS_MARKERS",
    "VocabularyViolation",
    "check_report_text",
    "declares_traded_value_basis",
    "has_ex_post_marker",
    "require_clean_report_text",
]