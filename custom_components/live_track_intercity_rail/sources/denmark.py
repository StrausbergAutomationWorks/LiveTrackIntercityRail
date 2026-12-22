"""Denmark's trains -> one Snapshot: every train FROM ITS TIMETABLE, corrected by its live times. No Home Assistant
imports.

Decided 2026-12-21 (Intercity SSOT section 2, Denmark): "Every Danish train will be placed from the timetable along its route
and corrected by the live times, and replacement buses will be drawn the same way." No source publishes a Danish train's
position, so every one here is an ESTIMATE, never a fix (projection.py, NO_FIX_KEY), as SJ Nord's are. Measured:
20_Research/_shared/denmark/DK_SIRI_ET_DATAUDVEKSLEREN_20261218.md.

THE TIMETABLE is the shared client's cache of Rejseplanen's (saw_livetrack.rejseplan): four dates of this railroad's
trains, distilled here with their lines (distill), again when Rejseplanen publishes and at each Danish midnight. MEASURED on
the timetable of 2026-12-14: no train has a stop out of order along its line, and no Danish stop is over 90 m from it.

THE LIVE TIMES come from the user's own Dataudveksleren subscription (saw_livetrack.dataudveksleren), pushed; its reader
drops each message in `inbox`, on the event loop, and the next poll reads them here, in the executor. RESTARTS: messages
wait about 30 minutes at the source, and what was already received is kept in LIVE_FILE (every SAVE_S while it changes, and
at shutdown), since it is not sent again. With neither, a train runs on the timetable until its next update.

WHERE A TRAIN IS: saw_livetrack.rejseplan.runs_now. It stands at its origin from 5 minutes before it leaves and at its
last stop 5 minutes after it arrives; between two stops it moves along its line to be at the next when it is expected. A
stop passed gives its realised time (Rejseplanen sends it as Expected).

IDENTITY "<train number>-<day it leaves>", Norway's and Sweden's form. LABEL the train number. HOVER "IC 827 ·
København H–Aalborg Lufthavn". DELAY only where the railroad said a time for the next stop (D0): a train with no live
times has none.

ORESUNDSTAG'S DANISH STRETCH (OresundDenmark; decided 16:33): Trafikverket draws the train in Sweden and stops at the bridge
(MEASURED: its last fix stands at Peberholm). From there to Kastrup, København H and, for most, Østerport it is drawn from
the timetable, under the same identity, so one train stays one train. The way the other way round.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import time
from collections import deque
from typing import Any, Iterable, Mapping

from saw_livetrack import rejseplan as rp
from saw_livetrack.gtfs.realtime import Obs

from .. import geometry
from . import denmark_lines as lines
from .base import AIM_ETA_KEY, HELD_SPEED_KEY, NO_FIX_KEY, TIMED_AFTER_KEY, Snapshot
from .entur import HOLD

GEO_V = 1
LIVE_FILE = "saw_rejseplan_live_%s.json"
SAVE_S = 300.0
# Messages waiting for a poll. A 30-minute backlog of NT's feed is about 1,100 (MEASURED: 0.6 a second).
INBOX_MAX = 20000

# What a train is called in the hover, by feed: the product where it says something to a rider, else the railroad.
PRODUCT_NAMES = {"RE": "Re", "ECE": "ECE", "IC": "IC", "ICL": "ICL", "RJ": "RJ"}
FEED_NAMES = {"vores_tog": "Vores Tog", "nordjyske": "Nordjyske Jernbaner", "midtjyske": "Midtjyske Jernbaner",
              "oresundstag": "Öresundståg"}
TOGBUS = "Togbus"

# Oresundstag: the first station in Sweden, where the Danish part of a train's line begins or ends.
BORDER_STATION = "Hyllie"
# West of this Trafikverket has nothing more to say: its last fix stands at 12.7386 E, at Peberholm (MEASURED 2026-12-21).
HANDOVER_LON = 12.75
# A Swedish fix this old has stopped, wherever it stands (one comes about every 16 s).
SWEDISH_FIX_S = 120.0
MALMO_POPULATION_OF = "Hyllie"


def _digest(points: list) -> str:
    return "dk" + geometry._digest(points)


def _line(table: Mapping[str, Any], shape_ids: Iterable[str]) -> list[tuple[float, float]]:
    pts: list = []
    for sid in shape_ids:
        seg = [tuple(p) for p in table["shapes"].get(sid) or ()]
        pts += seg[1:] if pts and seg and pts[-1] == seg[0] else seg
    return pts


def distill(table: dict[str, Any], trips: list[tuple[str, str, str, list[str]]] | None = None) -> dict[str, Any]:
    """rejseplan.load_table's table -> the geometry the projector reads, with the runs beside it: `dk_table` (the table
    without its lines) and `dk_lines` (run id -> the line of each stretch, Vores Tog and DSB's replacement buses). `trips`
    is rejseplan.all_trips, what those are learnt from."""
    names = {s: rp.station_name(n) for s, n in table["names"].items()}
    shapes: dict[str, list] = {}
    trains: dict[str, list[str]] = {}
    made: dict[tuple, str] = {}
    for rid, run in table["runs"].items():
        key = tuple(run["shapes"])
        if key not in made:
            pts = [[round(a, 6), round(b, 6)] for a, b in geometry.simplify(_line(table, key), geometry.SIMPLIFY_M)]
            made[key] = _digest(pts) if len(pts) >= 2 else ""
            if made[key]:
                shapes[made[key]] = pts
        if made[key]:
            trains[rid] = [made[key]]
    return {"v": geometry.GEOMETRY_VERSION, "dk_v": GEO_V, "stable_lines": True, "stops": table["stops"],
            "stop_names": names, "trains": trains, "shapes": shapes, "dk_lines": run_lines(table, names, trips or ()),
            "dk_table": {k: v for k, v in table.items() if k not in ("shapes", "names")}}


def run_lines(table: Mapping[str, Any], names: Mapping[str, str],
              trips: Iterable[tuple[str, str, str, list[str]]]) -> dict[str, list[str | None]]:
    """run id -> its line, one per stretch (Vores Tog's timetable) or one for the whole run (the product a DSB
    replacement bus stands in for). Empty for a railroad with one colour."""
    feed, out = table.get("feed"), {}
    if feed == "vores_tog":
        learnt = lines.hundreds((number, stations) for _, _, number, stations in trips)
        for rid, run in table["runs"].items():
            out[rid] = lines.timetables([names.get(c[0], c[0]) for c in run["calls"]], run["number"], learnt)
    elif feed == "dsb":
        trains: dict[str, set[frozenset]] = {}
        for kind, product, _, stations in trips:
            if kind == rp.TRAIN:
                trains.setdefault(product, set()).add(frozenset(stations))
        runs = {p: sorted(v, key=sorted) for p, v in trains.items()}
        for rid, run in table["runs"].items():
            if run["kind"] == rp.BUS:
                out[rid] = [lines.replaced_product([names.get(c[0], c[0]) for c in run["calls"]], runs)]
    return out


def cut_to_denmark(table: dict[str, Any]) -> dict[str, Any]:
    """Oresundstag's table with each run cut to its Danish calls and Hyllie, the first in Sweden, and its line to match; a
    run with no Danish call goes. `leaves` keeps when the train itself leaves (its identity), `ends` its real ends."""
    names = {s: rp.station_name(n) for s, n in table["names"].items()}
    danish = {s for s in names if s.startswith("86")}      # UIC country code 86
    runs, shapes, cut_lines = {}, {}, {}
    for rid, run in table["runs"].items():
        calls = run["calls"]
        idx = [i for i, c in enumerate(calls) if c[0] in danish
               or (names.get(c[0]) == BORDER_STATION and any(calls[k][0] in danish for k in (i - 1, i + 1)
                                                             if 0 <= k < len(calls)))]
        if len(idx) < 2 or idx != list(range(idx[0], idx[-1] + 1)) or not any(calls[i][0] in danish for i in idx):
            continue
        part = calls[idx[0]: idx[-1] + 1]
        key = ("+".join(run["shapes"]), part[0][0], part[-1][0])
        if key not in cut_lines:
            pts = _line(table, run["shapes"])
            route = geometry.Route(pts)
            a, b = sorted(route.project(*table["stops"][s])[0] for s in (part[0][0], part[-1][0]))
            inner = [p for p, d in zip(pts, route.cum) if a < d < b]
            cut_lines[key] = "|".join(key)
            shapes[cut_lines[key]] = [list(route.point(a)), *map(list, inner), list(route.point(b))]
        runs[rid] = {**run, "calls": part, "shapes": [cut_lines[key]],
                     "leaves": calls[0][2] if calls[0][2] is not None else calls[0][1],
                     "ends": [names.get(calls[0][0], ""), names.get(calls[-1][0], "")]}
    called = {c[0] for r in runs.values() for c in r["calls"]}
    return {**table, "runs": runs, "shapes": shapes, "stops": {s: p for s, p in table["stops"].items() if s in called},
            "names": {s: n for s, n in table["names"].items() if s in called},
            "dates": {iso: [i for i in ids if i in runs] for iso, ids in table["dates"].items()}}


class StaticView:
    """The shared client's cache as route_store asks for it: one railroad, from yesterday for four dates."""

    def __init__(self, client: Any, feed: str, clock: Any = None) -> None:
        self._client, self.feed, self._clock = client, feed, clock or time.time

    def static_version(self) -> str | None:
        v = self._client.version()
        return None if v is None else f"rp{GEO_V}:{self.feed}:{v}|{rp.local_day(self._clock()).isoformat()}"

    def static_path(self) -> str | None:
        return self._client.path()

    def distill_geometry(self) -> dict[str, Any] | None:
        path = self._client.path()
        if path is None:
            return None
        table = rp.load_table(path, self.feed, rp.local_day(self._clock()))
        return distill(table, rp.all_trips(path, self.feed) if self.feed in ("dsb", "vores_tog") else None)


def read(view: StaticView) -> str | None:
    """The view's version; asking for the cache's path starts the client's daily check when one is due. Blocking."""
    view.static_path()
    return view.static_version()


class LiveFeed:
    """The live times of one subscription, between the reader (event loop: `inbox`) and the poll (executor: `take`)."""

    def __init__(self, dataset: str, storage_dir: str | None) -> None:
        self.dataset = dataset
        self.inbox: deque[bytes] = deque(maxlen=INBOX_MAX)
        self.times = rp.LiveTimes()
        self.bad = 0
        self._path = os.path.join(storage_dir, LIVE_FILE % dataset) if storage_dir else None
        self._loaded = False
        self._saved_at = 0.0

    def take(self, now: float) -> rp.LiveTimes:
        """Everything received so far, merged. Blocking (the first call reads the file, some write it)."""
        self._load(now)
        while self.inbox:
            try:
                self.times.apply(rp.parse_et(self.inbox.popleft()), now)
            except ValueError:
                self.bad += 1
        self.times.forget(now)
        if self.times.changed and now - self._saved_at >= SAVE_S:
            self.save(now)
        return self.times

    def _load(self, now: float) -> None:
        if self._loaded:
            return
        self._loaded, self._saved_at = True, now
        if self._path is None:
            return
        try:
            with open(self._path, encoding="utf-8") as fh:
                self.times.load(json.load(fh), now)
        except (OSError, ValueError):
            pass

    def save(self, now: float) -> None:
        """Write the live times down. Blocking; a failure costs only what a restart would have kept."""
        self._saved_at = now
        if self._path is None:
            return
        tmp = self._path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.times.dump(), fh, separators=(",", ":"))
            os.replace(tmp, self._path)
            self.times.changed = False
        except OSError:
            pass


class DenmarkTimetable:
    """Per config entry: one railroad's trains out now."""

    def __init__(self, live: LiveFeed | None = None) -> None:
        self.live = live
        self._index: rp.Index | None = None

    def runs(self, now: float, table: Mapping[str, Any],
             carried: Mapping[str, float] | None = None) -> tuple[list[rp.Run], dict[str, int]]:
        if self._index is None or self._index.table is not table:
            self._index = rp.Index(table)
        times = self.live.take(now) if self.live is not None else rp.LiveTimes()
        return rp.runs_now(self._index, times, now, carried=carried)

    def parse(self, now: float, geometry_: Mapping[str, Any] | None) -> Snapshot:
        """Snapshot at epoch `now`. Before the timetable is there: nothing, and why (skipped "no_timetable")."""
        geo = geometry_ or {}
        table = geo.get("dk_table") or {}
        snap = Snapshot()
        if not table:
            snap.skipped["no_timetable"] = 1
            return snap
        runs, skipped = self.runs(now, table)
        snap.skipped.update(skipped)
        for run in runs:
            add_run(snap, run, geo, now)
        return snap


def hover(feed: Any, run: Mapping[str, Any], ends: tuple[str, str]) -> str:
    """"IC 827 · København H–Aalborg Lufthavn", "Togbus 10128 · Odense–Fredericia"."""
    if run["kind"] == rp.BUS:
        what = TOGBUS
    else:
        what = FEED_NAMES.get(feed) or PRODUCT_NAMES.get(run["product"], run["product"])
    where = "–".join(e for e in ends if e)
    head = f"{what} {run['number']}".strip()
    return f"{head} · {where}" if where else head


def add_run(snap: Snapshot, run: rp.Run, geo: Mapping[str, Any], now: float, key: str | None = None) -> bool:
    """Put one run in the snapshot (module docstring, WHERE A TRAIN IS). False when its stop has no place."""
    stops, names = geo.get("stops") or {}, geo.get("stop_names") or {}
    feed = (geo.get("dk_table") or {}).get("feed")
    key = key or run.key
    times, state, i = run.times, run.state, run.index
    call, arr_i, dep_i, _ = times[i]
    pos = stops.get(call["stop"])
    if not pos:
        snap.skipped["no_stop_position"] = snap.skipped.get("no_stop_position", 0) + 1
        return False
    when = arr_i if state == "standing" and now >= arr_i else (dep_i if state == "running" else now)
    snap.observations.append(Obs(
        vehicle_id=key, lat=float(pos[0]), lon=float(pos[1]),
        observed_at=dt.datetime.fromtimestamp(min(when, now), dt.timezone.utc), in_service=True,
        train=run.run["number"] or key, line=None, reported_course=None, trip_id=key))
    calls = run.run["calls"]
    ends = tuple(run.run.get("ends") or (names.get(calls[0][0], ""), names.get(calls[-1][0], "")))
    extra: dict[str, Any] = {"line_name": hover(feed, run.run, ends), NO_FIX_KEY: True,
                             "service_family": run.run["product"]}
    if run.run["kind"] == rp.BUS:
        extra["replacement_bus"] = True
    legs = (geo.get("dk_lines") or {}).get(run.rid)
    if legs:
        # The stretch it is on, counted on the timetable's own calls: a cancelled one is not in `times`.
        at = next((k for k, c in enumerate(calls) if c[0] == call["stop"]), 0)
        line = legs[min(at, len(legs) - 1)]
        if line:
            extra["route_code"] = line
    snap.route_keys[key] = run.rid
    snap.extras[key] = extra
    nxt = times[i + 1] if i + 1 < len(times) else None
    if state == "standing" or nxt is None:
        extra.update(HOLD)
    else:
        extra[HELD_SPEED_KEY] = None
        extra[TIMED_AFTER_KEY] = 0.0
        extra[AIM_ETA_KEY] = nxt[1]
    if nxt is None:
        return True
    ncall, narr, _, known = nxt
    snap.stop_codes[key] = ncall["stop"]
    if names.get(ncall["stop"]):
        snap.next_stops[key] = (names[ncall["stop"]], narr)
    aimed = ncall.get("aimed_arrival") if ncall.get("aimed_arrival") is not None else ncall.get("aimed_departure")
    if known and aimed is not None:
        snap.trip_delays[key] = int(round(narr - aimed))
    return True


class OresundView:
    """The Danish part of Oresundstag's trains, kept in memory: Trafikverket's own geometry is what route_store keeps."""

    def __init__(self, client: Any, clock: Any = None) -> None:
        self._client, self._clock = client, clock or time.time
        self._version: str | None = None
        self.geo: dict[str, Any] | None = None

    def refresh(self) -> dict[str, Any] | None:
        """The geometry, distilled again when the timetable or the Danish date changed. Blocking."""
        path = self._client.path()
        version = f"{self._client.version()}|{rp.local_day(self._clock())}"
        if path is not None and version != self._version:
            try:
                self.geo = distill(cut_to_denmark(rp.load_table(path, "oresundstag", rp.local_day(self._clock()))))
                self._version = version
            except (OSError, ValueError):
                pass        # the last one stands
        return self.geo


class OresundDenmark:
    """Oresundstag west of the bridge (module docstring). merge() works on the Swedish snapshot in place."""

    def __init__(self, view: OresundView, live: LiveFeed | None = None,
                 ends: Mapping[str, Mapping[str, Any]] | None = None) -> None:
        self._view, self._timetable = view, DenmarkTimetable(live)
        self._ends = ends
        self._delay: dict[str, tuple[float, float]] = {}

    def _larger(self, name: str) -> bool | None:
        """Whether a Swedish end city is larger than Malmö: its hub, as Trafikverket's source has it (hub_index)."""
        if self._ends is None:
            from . import sweden_lines
            self._ends = sweden_lines.load_ends()
        pops = {v.get("name"): v.get("population") for v in self._ends.values()}
        first = name.split(" ")[0]
        other = next((p for n, p in pops.items() if p and (n == name or str(n).split(" ")[0] == first)), None)
        malmo = pops.get(MALMO_POPULATION_OF)
        return None if other is None or malmo is None else other > malmo

    def _toward_hub(self, run: Mapping[str, Any], westbound: bool) -> bool | None:
        """The look the train wears in Sweden, kept across the bridge."""
        larger = self._larger(run["ends"][0 if westbound else 1])
        return None if larger is None else (larger is not westbound)

    def merge(self, snap: Snapshot | None, now: float, projector_geometry: dict[str, Any] | None) -> Snapshot | None:
        geo = self._view.refresh()
        if snap is None or geo is None:
            return snap
        if projector_geometry is not None:
            # The lines and stops the projector needs; the ids are Denmark's own ("dk...", "86...").
            for k in ("stops", "stop_names", "shapes", "trains"):
                projector_geometry.setdefault(k, {}).update(geo[k])
        swedish = {str(o.train): o for o in snap.observations}
        for o in snap.observations:
            if o.trip_id in snap.trip_delays:
                self._delay[str(o.train)] = (snap.trip_delays[o.trip_id], now)
        self._delay = {n: v for n, v in self._delay.items() if now - v[1] < rp.LATE_WINDOW_S}
        # A train Denmark's feed says nothing about goes on as late as Sweden last said it was.
        runs, skipped = self._timetable.runs(now, geo["dk_table"], {n: v[0] for n, v in self._delay.items()})
        for why, n in skipped.items():
            snap.skipped["dk_" + why] = n
        names = geo["stop_names"]
        for run in runs:
            number = run.run["number"]
            westbound = names.get(run.run["calls"][0][0]) == BORDER_STATION
            o = swedish.get(number)
            if o is not None and self._sweden_has_it(o, now):
                continue
            in_sweden = run.index == 0 if westbound else run.index >= len(run.times) - 1
            if in_sweden and run.state == "standing":
                continue        # at Hyllie: Trafikverket's
            if o is not None:
                self._drop(snap, o)
            if not add_run(snap, run, geo, now, key=o.vehicle_id if o is not None else None):
                continue
            extra = snap.extras[o.vehicle_id if o is not None else run.key]
            extra["credit"] = rp.ATTRIBUTION
            toward = self._toward_hub(run.run, westbound)
            if toward is not None:
                extra["toward_hub"] = toward
        return snap

    @staticmethod
    def _sweden_has_it(o: Obs, now: float) -> bool:
        return o.lon > HANDOVER_LON and o.observed_at is not None and now - o.observed_at.timestamp() <= SWEDISH_FIX_S

    @staticmethod
    def _drop(snap: Snapshot, o: Obs) -> None:
        snap.observations = [x for x in snap.observations if x.vehicle_id != o.vehicle_id]
        for d in (snap.extras, snap.route_keys):
            d.pop(o.vehicle_id, None)
        for d in (snap.next_stops, snap.trip_delays, snap.stop_codes):
            d.pop(o.trip_id, None)
