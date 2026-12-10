"""Window-explicit rolling median of session volumes.

The median is never reimplemented here: every median comes from
``liquidity.exact.median_fraction`` (docs/contracts.md section 1 keeps ratios
as fractions.Fraction and forbids float arithmetic).

Window rule (stated, never implied): for a window of ``W`` sessions, the median
for session ``i`` covers the ``W`` sessions *strictly preceding* session ``i``
(0-based positions ``i-W .. i-1``). That is the same population the AT policy's
trailing capacity inspects (ADR-3), so a descriptive window is directly
comparable with the engine's decision window and cannot leak a session's own
volume into its own statistic. Positions without ``W`` preceding sessions carry
no median (``sample_size`` stays 0).

Population rule: null volumes are excluded from the window (they are missing
facts, ADR-3); confirmed zero volumes are included (0 is an observed fact, not
an absence). ``sample_size`` reports how many sessions actually supported the
median, so a window shrunk by missing rows is visible rather than silent.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Sequence

from ..exact import median_fraction

DEFAULT_WINDOW = 5


@dataclass(frozen=True)
class RollingMedianPoint:
    """One windowed median. ``median_shares`` is None when the window is unfilled."""

    position: int  # 0-based index into the supplied volume sequence
    session_date: date | None
    median_shares: Fraction | None
    sample_size: int  # non-null volumes inside the window
    window: int
    nulls_excluded: int
    zero_volume_sessions: int

    def canonical_dict(self) -> dict[str, object]:
        median = self.median_shares
        return {
            "position": self.position,
            "session_date": self.session_date.isoformat() if self.session_date else None,
            "median_shares": (
                {"num": median.numerator, "den": median.denominator} if median is not None else None
            ),
            "sample_size": self.sample_size,
            "window": self.window,
            "nulls_excluded": self.nulls_excluded,
            "zero_volume_sessions": self.zero_volume_sessions,
        }


def rolling_median_volume(
    volumes: Sequence[int | None],
    window: int = DEFAULT_WINDOW,
    session_dates: Sequence[date | None] | None = None,
    include_current: bool = False,
) -> tuple[RollingMedianPoint, ...]:
    """Trailing-window median over ``volumes`` using ``exact.median_fraction``.

    ``volumes`` is a sequence in session order where ``None`` means the volume
    was not supplied. ``include_current=False`` (default) is the as-of window
    documented above; ``include_current=True`` widens each window to the
    ``W`` sessions ending at and including the current session.

    Raises ValueError for a window below 1, and TypeError for a float volume.
    """
    if not isinstance(window, int) or isinstance(window, bool) or window < 1:
        raise ValueError(f"window must be a positive int, got {window!r}")
    if session_dates is not None and len(session_dates) != len(volumes):
        raise ValueError("session_dates must parallel volumes")
    dates: tuple[date | None, ...] = (
        tuple(session_dates) if session_dates is not None else (None,) * len(volumes)
    )

    points: list[RollingMedianPoint] = []
    for position, volume in enumerate(volumes):
        if volume is not None and isinstance(volume, float):
            raise TypeError(f"float volume at position {position}: {volume!r}")
        if include_current:
            start = position - window + 1
            stop = position + 1
        else:
            start = position - window
            stop = position
        window_slice = (
            volumes[max(0, start) : stop] if start >= 0 else ()
        )  # unfilled window -> empty
        observed = [v for v in window_slice if v is not None]
        zeros = sum(1 for v in window_slice if v == 0)
        median = median_fraction(observed) if observed else None
        points.append(
            RollingMedianPoint(
                position=position,
                session_date=dates[position],
                median_shares=median,
                sample_size=len(observed),
                window=window,
                nulls_excluded=sum(1 for v in window_slice if v is None),
                zero_volume_sessions=zeros,
            )
        )
    return tuple(points)