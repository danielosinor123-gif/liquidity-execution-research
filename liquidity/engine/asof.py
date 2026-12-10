"""As-of discipline for the replay engine (docs/contracts.md section 5, ADR-8).

The guard is the only path the replay loop takes to session data:

* ``reveal(t)`` hands over session ``t`` and nothing else, in strict ``1..T``
  order — a repeat or a skip is an ``AsOfViolation``, not a reordering;
* ``prefix(end)`` hands over sessions ``1..end``, all of which must already
  have been revealed (strictly pre-session information);
* ``LeakTripwire`` wraps a dataset so that reading a session position at or
  beyond a cutoff raises ``AsOfViolation`` at run time. ``replay()`` reads
  every dataset through a tripwire that is tightened after each reveal, so the
  discipline is enforced by construction rather than by policy politeness.

Policies never see this module: they receive ``SessionObservation`` value
objects built by ``observation_from_record``.
"""

from __future__ import annotations

from typing import Any, Iterator

from liquidity.dataset.models import AnalyticalDataset, SessionRecord
from liquidity.policies import SessionObservation

#: Flags that make a row unusable for participation purposes. Mirrors the
#: blocking set used by ``AnalyticalDataset.rows_usable()`` (frozen module).
BLOCKING_QUALITY_FLAGS = frozenset(
    {"missing_row", "volume_suppressed", "suspended_session", "unit_conflict"}
)


class AsOfViolation(RuntimeError):
    """A session was read out of order, repeated, or beyond the decision point."""


def observation_from_record(record: SessionRecord, index: int) -> SessionObservation:
    """Project a record into the value object a policy is allowed to see.

    ``index`` is the 1-based replay session index (position inside the replay
    window), which is what policies reason about.
    """
    flags = tuple(record.quality_flags)
    usable = not (BLOCKING_QUALITY_FLAGS & set(flags))
    return SessionObservation(
        session_index=index,
        session_date=record.session_date,
        volume_shares=record.volume_shares,
        close_kobo=record.close_kobo,
        quality_flags=flags,
        usable=usable,
    )


def read_position(source: Any, position: int) -> SessionRecord:
    """Read exactly one session position from a dataset-like source.

    Prefers the per-item ``session_at`` accessor (a ``LeakTripwire`` provides
    one so each access is checked); falls back to a ``sessions`` sequence, and
    finally to plain indexing for a tuple/list of records.
    """
    getter = getattr(source, "session_at", None)
    if callable(getter):
        return getter(position)
    sessions = getattr(source, "sessions", None)
    if sessions is not None:
        return sessions[position]
    return source[position]


def _source_size(source: Any, start: int) -> int:
    count = getattr(source, "session_count", None)
    if count is None:
        count = len(source)
    return max(0, int(count) - start)


class AsOfGuard:
    """As-of stream over a window of sessions.

    ``source`` is either a dataset-like object (anything exposing
    ``session_count`` and either ``session_at`` or ``sessions``) or a plain
    sequence of records; ``start`` is the 0-based position of replay session 1
    inside that source, and ``count`` the number of replay sessions. If the
    source is a ``LeakTripwire`` (or anything exposing ``reveal_position``),
    each reveal advances its as-of mark, so after session ``t`` no session
    after ``t`` may be read through that source at all.
    """

    def __init__(self, source: Any, *, start: int = 0, count: int | None = None) -> None:
        self._source = source
        self._start = start
        self._count = count if count is not None else _source_size(source, start)
        if self._count < 0:
            self._count = 0
        self._revealed: list[int] = []
        self._observations: dict[int, SessionObservation] = {}
        self._records: dict[int, SessionRecord] = {}

    # -- introspection ----------------------------------------------------
    @property
    def total(self) -> int:
        """Number of replay sessions in the window (T)."""
        return self._count

    @property
    def revealed(self) -> tuple[int, ...]:
        """Exactly the session indices revealed so far: 1..n, no gaps."""
        return tuple(self._revealed)

    # -- the two legal reads ---------------------------------------------
    def reveal(self, t: int) -> SessionObservation:
        """Reveal session ``t`` (1-based). Must be called 1, 2, 3, ... in order."""
        record = self._reveal_record(t)
        observation = observation_from_record(record, index=t)
        self._revealed.append(t)
        self._observations[t] = observation
        self._records[t] = record
        return observation

    def record(self, t: int) -> SessionRecord:
        """The full record of an already-revealed session (for engine pricing)."""
        if t not in self._records:
            raise AsOfViolation(
                f"as-of violation: record({t}) requested before reveal({t})"
            )
        return self._records[t]

    def prefix(self, end_inclusive: int) -> tuple[SessionObservation, ...]:
        """Sessions 1..end_inclusive, all already revealed (strictly pre-session)."""
        if isinstance(end_inclusive, bool) or not isinstance(end_inclusive, int):
            raise TypeError(f"prefix expects an integer, got {end_inclusive!r}")
        if end_inclusive < 0:
            raise AsOfViolation(f"prefix({end_inclusive}) is negative")
        if end_inclusive > len(self._revealed):
            raise AsOfViolation(
                f"as-of violation: prefix({end_inclusive}) exceeds revealed history "
                f"{len(self._revealed)}; the future may not define the present"
            )
        return tuple(self._observations[i] for i in range(1, end_inclusive + 1))

    # -- internals ---------------------------------------------------------
    def _reveal_record(self, t: int) -> SessionRecord:
        if isinstance(t, bool) or not isinstance(t, int):
            raise TypeError(f"reveal expects a 1-based integer session index, got {t!r}")
        expected = len(self._revealed) + 1
        if t < expected:
            raise AsOfViolation(
                f"as-of violation: reveal({t}) repeats history; revealed so far {list(self._revealed)}"
            )
        if t > expected:
            raise AsOfViolation(
                f"as-of violation: reveal({t}) skips ahead; expected reveal({expected}) next, "
                f"revealed so far {list(self._revealed)}"
            )
        if t > self._count:
            raise AsOfViolation(
                f"as-of violation: reveal({t}) is beyond the replay window of {self._count} sessions"
            )
        position = self._start + t - 1
        # Advancing the as-of mark is the ONE legal reason a source may expose
        # session t: the advancement is validated (no skip, no hard-limit
        # crossing) and then the read is permitted because nothing after the
        # mark may be read.
        self._advance(position)
        record = read_position(self._source, position)
        return record

    def _advance(self, position: int) -> None:
        advancer = getattr(self._source, "reveal_position", None)
        if callable(advancer):
            advancer(position)


class LeakTripwire:
    """Dataset wrapper that raises ``AsOfViolation`` on any access at index >= cutoff.

    The cutoff starts at the dataset size (full access) and is only ever
    tightened via ``advance_to``; it never moves backwards, so a guard can
    hand out sessions 1..t and then forbid everything after t for the rest of
    the run. Access is per-position (``session_at``); bulk access
    (``.sessions``) checks every position before returning, so a full dump of a
    window that reaches the forbidden region fails loudly too.
    """

    def __init__(self, dataset: AnalyticalDataset, cutoff: int | None = None) -> None:
        self._dataset = dataset
        total = dataset.session_count
        # The hard limit is an absolute ceiling a caller may impose; the mark
        # starts at full access and only moves as sessions are legally revealed.
        self._hard_limit = total if cutoff is None else min(int(cutoff), total)
        self._mark = self._hard_limit - 1

    # -- as-of mark ---------------------------------------------------------
    @property
    def cutoff(self) -> int:
        """First forbidden 0-based session position (one past the as-of mark)."""
        return self._mark + 1

    @property
    def hard_limit(self) -> int:
        """Absolute ceiling: no reveal may ever cross this position."""
        return self._hard_limit

    def reveal_position(self, position: int) -> None:
        """Advance the as-of mark: session ``position`` is now legally read.

        This is the only way the mark moves forward, and it may only ever move
        to the immediately-next position (no skipping ahead) and never to or
        beyond the hard limit. Everything after the mark is forbidden.
        """
        if position < 0:
            raise AsOfViolation(f"as-of violation: negative session position {position}")
        if position >= self._hard_limit:
            raise AsOfViolation(
                f"as-of violation: position {position} is at or beyond the hard limit "
                f"{self._hard_limit}"
            )
        if position > self._mark + 1:
            raise AsOfViolation(
                f"as-of violation: cannot advance the as-of mark from {self._mark} to {position}; "
                "the next legal position is the immediately following session"
            )
        self._mark = position

    def _check(self, position: int) -> None:
        if position > self._mark:
            raise AsOfViolation(
                f"as-of violation: access to session position {position} while the as-of mark is "
                f"{self._mark} (that session is beyond the current decision point)"
            )

    # -- per-item access ---------------------------------------------------
    def session_at(self, position: int) -> SessionRecord:
        self._check(position)
        return self._dataset.sessions[position]

    # -- dataset surface (mirrors AnalyticalDataset, per-item checked) -----
    @property
    def sessions(self) -> tuple[SessionRecord, ...]:
        for i in range(self._dataset.session_count):
            self._check(i)
        return self._dataset.sessions

    @property
    def session_count(self) -> int:
        return self._dataset.session_count

    @property
    def instrument_id(self) -> str:
        return self._dataset.instrument_id

    @property
    def calendar_id(self) -> str:
        return self._dataset.calendar_id

    @property
    def calendar_version(self) -> str:
        return self._dataset.calendar_version

    @property
    def schema_version(self) -> str:
        return self._dataset.schema_version

    @property
    def manifest(self):
        return self._dataset.manifest

    def index_of(self, session_date) -> int | None:
        for i in range(self._dataset.session_count):
            if self.session_at(i).session_date == session_date:
                return i
        return None

    def sessions_before(self, index: int) -> tuple[SessionRecord, ...]:
        """Sessions strictly before 1-based position ``index`` (per-item checked)."""
        return tuple(self.session_at(i) for i in range(max(0, index - 1)))

    def rows_usable(self) -> tuple[SessionRecord, ...]:
        return tuple(
            self.session_at(i) for i in range(self._dataset.session_count)
            if not (BLOCKING_QUALITY_FLAGS & set(self.session_at(i).quality_flags))
        )

    def date_range(self):
        last = self._dataset.session_count - 1
        return self.session_at(0).session_date, self.session_at(last).session_date

    def iter_records(self) -> Iterator[SessionRecord]:
        for i in range(self._dataset.session_count):
            yield self.session_at(i)

    def __getattr__(self, name: str) -> Any:
        dataset = self.__dict__.get("_dataset")
        if dataset is None:
            raise AttributeError(name)
        return getattr(dataset, name)


__all__ = [
    "AsOfGuard",
    "AsOfViolation",
    "BLOCKING_QUALITY_FLAGS",
    "LeakTripwire",
    "observation_from_record",
    "read_position",
]