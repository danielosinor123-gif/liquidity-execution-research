"""Session calendars are injected dependencies, never a constant in the engine.

``NGXLikeCalendar`` is the Phase 2 placeholder: Monday to Friday, no public
holidays. It exists so the engine and validation can be exercised end to end
before the Phase 1 data decision closes; a real calendar implements the same
protocol and is injected at build time (docs/contracts.md section 1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Protocol, runtime_checkable

#: Bounded forward scan so a calendar that never reports a session returns
#: ``None`` instead of hanging a build.
_SEARCH_LIMIT_DAYS = 400


@runtime_checkable
class SessionsCalendar(Protocol):
    """What validation and the engine need from a session calendar."""

    calendar_id: str
    calendar_version: str

    def is_session(self, day: date) -> bool: ...

    def sessions_between(self, start: date, end: date) -> tuple[date, ...]: ...

    def next_session(self, day: date) -> date | None: ...


@dataclass(frozen=True)
class NGXLikeCalendar:
    """Mon-Fri sessions, no holidays (Phase 2 placeholder calendar).

    ``holidays`` is empty by design and only exists so a real calendar can be
    expressed with the same class while the Phase 1 decision is open.
    """

    calendar_id: str = "ngx-like"
    calendar_version: str = "1.0-ph2-placeholder"
    timezone: str = "Africa/Lagos"
    holidays: tuple[date, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "holidays", tuple(self.holidays))

    def is_session(self, day: date) -> bool:
        if not isinstance(day, date):
            return False
        return day.weekday() < 5 and day not in self.holidays

    def sessions_between(self, start: date, end: date) -> tuple[date, ...]:
        if end < start:
            return ()
        found: list[date] = []
        day = start
        while day <= end:
            if self.is_session(day):
                found.append(day)
            day += timedelta(days=1)
        return tuple(found)

    def next_session(self, day: date) -> date | None:
        probe = day + timedelta(days=1)
        for _ in range(_SEARCH_LIMIT_DAYS):
            if self.is_session(probe):
                return probe
            probe += timedelta(days=1)
        return None

    def previous_session(self, day: date) -> date | None:
        probe = day - timedelta(days=1)
        for _ in range(_SEARCH_LIMIT_DAYS):
            if self.is_session(probe):
                return probe
            probe -= timedelta(days=1)
        return None