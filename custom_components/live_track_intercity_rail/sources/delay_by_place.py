"""How late a train is, from where it is and when its timetable puts it there. No Home Assistant imports.

For a feed that says where a train is but not how late: Renfe's long-distance feed, since some time in November or December
2026 (backlog 422). MEASURED on 6 November's recording, when the feed still sent its own delays (bin\\bl422_tune.py; the
rules chosen on half of the trains, this the other half): within 5 minutes of the feed's on 81% of readings, within 10 on
95%; of the readings 15 minutes late or more by the feed, 88% found.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from saw_livetrack.gtfs.place import FORGET_S, Place, RunPlaces

# A position that has not changed for this long says nothing more of the delay: the feed leaves some trains at a station
# for an hour and more, then puts them several stops on. Away from a station a train can be held longer.
FROZEN_AT_STOP_S = 900.0
FROZEN_S = 1200.0
# From this share of the way to the next stop on, time made up since the last one counts. Before it a train is still
# gathering speed, and looks later than it is.
MADE_UP_FROM = 0.2
# Falling behind on the way counts past this much: trains do not run at one speed, so less than it may be the line's.
LOST_S = 300
# Later than this it is another run under the trip's number (17128, 9 km into a trip that ended four hours before).
MAX_LATE_S = 3 * 3600
# A train first seen nearer than this to the stop behind it tells nothing yet.
FIRST_SEEN_FROM = 0.05


class TrainPlaces(RunPlaces):
    """RunPlaces that also says how far along its line a train is."""

    def way(self, key: str, trip_id: str) -> tuple[float, dict[int, float]] | None:
        """(metres along the line at the train's last place, {stop_sequence: metres along}), or None."""
        line, last = self._lines.get(trip_id), self._along.get(key)
        return (last[0], dict(line.stops)) if line is not None and last is not None else None


@dataclass
class _Run:
    trip_id: str
    place: Place
    seen: float
    # The delay at the last stop, or since.
    late: int | None = None
    # When it was last seen standing at the stop it is at, or has just left.
    stood: float = 0.0


def _times(rows: Sequence[tuple]) -> dict[int, tuple[float, float]]:
    """{stop_sequence: (arrival, departure)}, each standing in for the other where the timetable gives one."""
    return {seq: (arrival if arrival is not None else departure, departure if departure is not None else arrival)
            for seq, _, arrival, departure in rows if arrival is not None or departure is not None}


class RunDelays:
    """Seconds late of each train of one feed, poll after poll."""

    def __init__(self) -> None:
        self._runs: dict[str, _Run] = {}

    def late(self, key: str, trip_id: str, rows: Sequence[tuple], place: Place | None, now: float,
             still_s: float = 0.0, way: tuple[float, Mapping[int, float]] | None = None) -> int | None:
        """Seconds late, negative when it reached its stop early; None while nothing shows it.

        rows: the trip's (stop_sequence, stop_id, arrival epoch, departure epoch) from its first stop. place: where the
        train is among them. still_s: how long its position has not changed. way: TrainPlaces.way.

        AT ITS FIRST STOP nothing is said: trains are reported there long before they leave. A stop it is seen to reach
        gives the delay of its arrival; one it stands at past its departure, the time past it. ON THE WAY it has the delay
        it left with, less what it has made up and more what it has lost (past LOST_S) by the timetable's time for where it
        is, and never less than the next stop's time is past."""
        if place is None or not rows:
            return None
        run = self._runs.get(key)
        first = run is None or run.trip_id != trip_id or now - run.seen > FORGET_S
        if first:
            for k in [k for k, r in self._runs.items() if now - r.seen > FORGET_S]:
                del self._runs[k]
            run = self._runs[key] = _Run(trip_id, place, now, stood=now)
        was, run.place, run.seen = run.place, place, now
        times = _times(rows)
        if place.at is not None:
            if still_s > 0 or was.at != place.at:
                run.stood = now
            self._at_stop(run, was, rows, times, now, first)
            late, frozen = run.late, still_s > FROZEN_AT_STOP_S and place.at != rows[-1][0]
        else:
            late, frozen = self._on_the_way(run, was, rows, times, now, first, way), still_s > FROZEN_S
        return None if frozen or late is None or late > MAX_LATE_S else late

    @staticmethod
    def _at_stop(run: _Run, was: Place, rows: Sequence[tuple], times: Mapping[int, tuple[float, float]], now: float,
                 first: bool) -> None:
        at = run.place.at
        if at == rows[0][0] or at not in times:
            run.late = None
            return
        arrive, leave = times[at]
        if not first and was.at != at:
            run.late = int(now - arrive)
        if at != rows[-1][0] and now > leave:
            run.late = max(run.late or 0, int(now - leave))

    @staticmethod
    def _on_the_way(run: _Run, was: Place, rows: Sequence[tuple], times: Mapping[int, tuple[float, float]], now: float,
                    first: bool, way: tuple[float, Mapping[int, float]] | None) -> int | None:
        ahead = run.place.ahead
        passed = was.at
        if passed is None and not first and was.ahead is not None and was.ahead != ahead:
            # It went by the stop between two polls.
            passed, run.stood = was.ahead, now
        if passed in times and passed != rows[-1][0]:
            run.late = max(0, int(run.stood - times[passed][1]))
        late = run.late
        if ahead not in times:
            return late
        due = times[ahead][0]
        behind = _leg(rows, ahead)
        if way is not None and behind in times and behind in way[1] and ahead in way[1] and way[1][ahead] > way[1][behind]:
            share = (way[0] - way[1][behind]) / (way[1][ahead] - way[1][behind])
            left = times[behind][1]
            by_place = max(0, int(now - left - share * (due - left)))
            if late is None:
                late = by_place if share > FIRST_SEEN_FROM else None
            elif share > MADE_UP_FROM:
                late = min(late, by_place) if by_place - late <= LOST_S else by_place - LOST_S
        return max(late or 0, int(now - due)) if now > due else late


def _leg(rows: Sequence[Any], ahead: int) -> int | None:
    """The stop before `ahead`; None for the first."""
    before = None
    for seq, *_ in rows:
        if seq == ahead:
            return before
        before = seq
    return None
