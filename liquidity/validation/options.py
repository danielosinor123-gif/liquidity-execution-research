"""Options for ``liquidity.validation.validate``.

Every knob that decides *how hard* validation pushes is declared here instead of
being buried in the checks, so a dataset build can be reproduced from its
manifest: the declared units, the declared adjustment basis and the treatment
policies are all part of the frozen inputs (docs/contracts.md section 3).

The defaults implement the frozen contracts:
  * money is integer kobo, quantities are whole shares,
  * the synthetic 2-for-1 split profile is declared on the fully adjusted
    basis (``price_volume_value``): adjusted price, adjusted volume and the
    supplied traded value are all continuous across the corporate action,
  * a ratio outside the +-40% band around the declared-basis expectation is a
    rejection, never a silent correction.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction

from .issues import EXCLUSION_POLICIES

MONEY_UNIT = "kobo"
SHARE_UNIT = "shares"

#: Money/shares fields that must be integers (or None). Floats are rejected.
MONEY_FIELDS: tuple[str, ...] = (
    "open_kobo",
    "high_kobo",
    "low_kobo",
    "close_kobo",
    "raw_close_kobo",
    "traded_value_kobo",
)
SHARE_FIELDS: tuple[str, ...] = ("volume_shares",)
COUNT_FIELDS: tuple[str, ...] = ("deals_count",)
INTEGER_FIELDS: tuple[str, ...] = MONEY_FIELDS + SHARE_FIELDS + COUNT_FIELDS

#: Adjustment bases recognised by the frozen manifests (unadjusted | price_only
#: | price_volume_value). "price_volume" is accepted as a spelling of the
#: fully adjusted basis.
SUPPORTED_ADJUSTMENT_BASES: tuple[str, ...] = (
    "unadjusted",
    "price_only",
    "price_volume",
    "price_volume_value",
    "",
)

DEFAULT_UNITS: dict[str, str] = {
    "money": MONEY_UNIT,
    "money_kobo": MONEY_UNIT,
    "volume_shares": SHARE_UNIT,
    "volume": SHARE_UNIT,
    "deals_count": "count",
}


@dataclass(frozen=True)
class ValidationOptions:
    """Declared dataset truth plus the treatment policies.

    ``declared_units`` / ``declared_adjustment_basis`` describe what the source
    claims; the ``*_treatment`` fields say what validation does when a row
    contradicts the claim. Treatments are one of
    ``quarantine_value`` (the offending value is removed from the analytical
    rows and preserved in the exclusion ledger detail), ``drop_row`` (the row
    leaves the dataset) or ``flag_only`` (the row stays, flagged and recorded).
    """

    declared_units: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_UNITS))
    declared_adjustment_basis: str = "price_volume_value"
    adjustment_band: Fraction = Fraction(2, 5)  # +-40% around the expected ratio

    duplicate_treatment: str = "drop_row"
    contradiction_treatment: str = "drop_row"
    unit_conflict_treatment: str = "quarantine_value"
    implied_price_treatment: str = "flag_only"
    adjustment_basis_treatment: str = "quarantine_value"
    future_session_treatment: str = "drop_row"
    outlier_treatment: str = "flag_only"

    #: Declared money unit must be kobo (contracts section 1); a naira
    #: declaration is a unit conflict, not a conversion we perform.
    unit_band: Fraction = Fraction(1, 1)  # implied average price vs close

    #: As-of boundary. ``None`` falls back to today; builds that must be
    #: reproducible pass the snapshot retrieval date instead.
    as_of_date: date | None = None

    #: Outlier detection is opt-in: the platform must never silently drop a
    #: loud-but-real session (see docs/synthetic-dataset-spec.md beat 5).
    detect_outliers: bool = False
    outlier_band: Fraction = Fraction(10, 1)

    def __post_init__(self) -> None:
        for name in (
            "declared_adjustment_basis",
        ):
            value = getattr(self, name)
            if value not in SUPPORTED_ADJUSTMENT_BASES:
                raise ValueError(
                    f"ValidationOptions.{name}={value!r} is not one of "
                    f"{SUPPORTED_ADJUSTMENT_BASES}"
                )
        treatments = {
            "duplicate_treatment": self.duplicate_treatment,
            "contradiction_treatment": self.contradiction_treatment,
            "unit_conflict_treatment": self.unit_conflict_treatment,
            "implied_price_treatment": self.implied_price_treatment,
            "adjustment_basis_treatment": self.adjustment_basis_treatment,
            "future_session_treatment": self.future_session_treatment,
            "outlier_treatment": self.outlier_treatment,
        }
        for name, value in treatments.items():
            if value not in EXCLUSION_POLICIES:
                raise ValueError(
                    f"ValidationOptions.{name}={value!r} is not one of {EXCLUSION_POLICIES}"
                )
        for name, value in (
            ("adjustment_band", self.adjustment_band),
            ("unit_band", self.unit_band),
            ("outlier_band", self.outlier_band),
        ):
            if not isinstance(value, Fraction):
                raise TypeError(
                    f"ValidationOptions.{name} must be a Fraction, got {type(value).__name__}"
                )
            if value <= 0:
                raise ValueError(f"ValidationOptions.{name} must be positive, got {value}")
        if not isinstance(self.declared_units, dict):
            raise TypeError("ValidationOptions.declared_units must be a dict")
        if self.as_of_date is not None and not isinstance(self.as_of_date, date):
            raise TypeError("ValidationOptions.as_of_date must be a date")

    def unit_of(self, *keys: str, default: str = "") -> str:
        """First declared unit among ``keys`` (e.g. ``money``/``money_kobo``)."""
        for key in keys:
            if key in self.declared_units:
                return self.declared_units[key]
        return default