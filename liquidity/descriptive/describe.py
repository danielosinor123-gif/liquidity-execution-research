"""Layer A entry point: :func:`describe_dataset`.

Descriptive only. No measure here allocates, forecasts, or scores a policy; the
output characterises the dataset that the engine and the stress layer will
later consume.
"""

from __future__ import annotations

from typing import Iterable

from ..dataset.models import AnalyticalDataset, compute_dataset_id
from .measures import MEASURE_REGISTRY, build_measure
from .models import DescriptiveReport


def describe_dataset(
    dataset: AnalyticalDataset, measure_ids: Iterable[str] | None = None
) -> DescriptiveReport:
    """Compute every requested measure over ``dataset``.

    ``measure_ids=None`` computes the whole registry in register order. A
    requested subset is computed in the requested order with duplicates removed.
    An unknown measure id raises ValueError rather than being skipped silently:
    a typo must not quietly shrink a report.
    """
    if measure_ids is None:
        requested: list[str] = list(MEASURE_REGISTRY)
    else:
        requested = list(dict.fromkeys(measure_ids))
    unknown = [m for m in requested if m not in MEASURE_REGISTRY]
    if unknown:
        raise ValueError(
            f"unknown measure id(s): {', '.join(sorted(unknown))}; "
            f"known measures: {', '.join(MEASURE_REGISTRY)}"
        )
    measures = tuple(build_measure(m, dataset) for m in requested)
    dataset_id = dataset.manifest.dataset_id or compute_dataset_id(
        dataset.sessions, dataset.calendar_version
    )
    return DescriptiveReport(dataset_id=dataset_id, measures=measures)