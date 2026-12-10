"""Layer A: descriptive measures over an AnalyticalDataset (blueprint "descriptive/").

Nothing in this layer allocates, forecasts, or scores a policy. It states what
the supplied data contains, what it does not contain, and what was excluded,
using exact integer/Fraction arithmetic throughout.
"""

from __future__ import annotations

from .describe import describe_dataset
from .measures import (
    DEFAULT_ROLLING_WINDOW,
    MEASURE_REGISTRY,
    PERCENTILE_LEVELS,
    PERCENTILE_RANKS,
    VALUE_BIN_WIDTH,
    build_measure,
    calendar_basis,
    calendar_sessions,
    equal_price_runs,
    measure_ids,
    percentile_exact,
    resolve_calendar,
    weekday_sessions_between,
    zero_volume_runs,
)
from .models import (
    DescriptiveReport,
    Measure,
    MissingPolicy,
    canonical_node,
    reject_float,
)
from .rolling import RollingMedianPoint, rolling_median_volume

__all__ = [
    "DEFAULT_ROLLING_WINDOW",
    "MEASURE_REGISTRY",
    "PERCENTILE_LEVELS",
    "PERCENTILE_RANKS",
    "VALUE_BIN_WIDTH",
    "DescriptiveReport",
    "Measure",
    "MissingPolicy",
    "RollingMedianPoint",
    "build_measure",
    "calendar_basis",
    "calendar_sessions",
    "canonical_node",
    "describe_dataset",
    "equal_price_runs",
    "measure_ids",
    "percentile_exact",
    "reject_float",
    "resolve_calendar",
    "rolling_median_volume",
    "weekday_sessions_between",
    "zero_volume_runs",
]