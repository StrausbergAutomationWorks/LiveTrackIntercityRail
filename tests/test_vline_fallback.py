"""V/Line drawn from its timetable while Transport Victoria's feed is dead (backlog 418): the adapter, the estimate along the
line, the mark, the count, the notice and the way back, through the real coordinator with Home Assistant stubbed
(tests/_ha_stub.py). The rules themselves are saw_livetrack.vline's and tested there.
Run from the repo root: python -m unittest tests.test_vline_fallback
"""

import asyncio
import datetime as dt
import json
import math
import pathlib
import sys
import tempfile
import types
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _ha_stub  # noqa: E402
_ha_stub.install()
from _load import load  # noqa: E402
from test_vline_source import MEL, empty, positions, update  # noqa: E402

const = load("const")
operators = load("operators")
src = load("sources.vline")
geometry = load("geometry")
coordinator = load("coordinator")
attributes = load("attributes")

DAY = "20261230"
ORIGIN = dt.datetime(2026, 12, 30, 12, tzinfo=MEL).timestamp() - 43200.0
T = lambda h, m=0, s=0: ORIGIN + h * 3600 + m * 60 + s  # noqa: E731
ABY = "aus:vic:vic-01-ABY:"
KM_PER_DEG = 111.195


def table(hour, minute):
    t = hour * 3600 + minute * 60
    return [[1, "A", t, t], [2, "B", t + 3600, t + 3900], [3, "C", t + 7200, t + 7200], [4, "D", t + 10800, t + 10800]]


# Three Albury trains, ten minutes apart from 10:00, and a Geelong train the commuter integration draws.
TRIPS = {"01-ABY--5-T0-8605": (10, 0), "01-ABY--5-T0-8607": (10, 10), "01-ABY--5-T0-8609": (10, 20),
         "01-GEL--5-T0-8810": (10, 0)}
# The line bends: a straight slide between two places on it leaves it.
LINE = [[-37.8, 145.0], [-37.0, 145.0], [-36.5, 145.6], [-36.0, 145.0], [-35.0, 145.0]]
GEO = {
    "stops": {"A": [-37.8, 145.0], "B": [-37.0, 145.0], "C": [-36.0, 145.0], "D": [-35.0, 145.0]},
    "stop_names": {"A": "Southern Cross Station", "B": "Seymour Station", "C": "Benalla Station", "D": "Albury Station"},
    "route_names": {ABY: "Albury - Melbourne via Seymour"},
    "stop_tables": {k: table(*v) for k, v in TRIPS.items()},
    "trip_tables": {k: k for k in TRIPS},
    "trip_services": {k: "S" for k in TRIPS},
    "services": {"S": ["1111111", "20261201", "20270131", [], []]},
    "trains": {k: ["L"] for k in TRIPS},
    "shapes": {"L": LINE},
}
FIRST = "8605-30"


def live(lat, when, trip="01-ABY--5-T0-8605"):
    return positions((trip, DAY, lat, 145.0, when, ABY))


def off_line_m(lat, lon):
    best = 1e9
    for (a, b), (c, d) in zip(LINE, LINE[1:]):
        k = math.cos(math.radians(lat))
        px, py, qx, qy = (lon - b) * k, lat - a, (d - b) * k, c - a
        t = max(0.0, min(1.0, (px * qx + py * qy) / (qx * qx + qy * qy)))
        best = min(best, math.hypot(px - t * qx, py - t * qy) * KM_PER_DEG * 1000)
    return best


class Case(unittest.TestCase):
    """One V/Line entry polled by hand: the feed's answers and the clock are the test's."""

    def setUp(self):
        self.addCleanup(setattr, src, "read", src.read)
        self.addCleanup(setattr, src, "whole", src.whole)
        self.addCleanup(setattr, coordinator, "time", coordinator.time)
        src.read = lambda client, consumer: self.answer()
        src.whole = lambda client, consumer: src.newest_fix(self.feed)
        self.now = T(10, 30)
        coordinator.time = types.SimpleNamespace(time=lambda: self.now)
        self.hass = _ha_stub.Hass(tempfile.gettempdir())
        entry = types.SimpleNamespace(data={"operator": "vline", "api_key": "K"}, options={}, domain=const.DOMAIN,
                                      entry_id="E1")
        self.c = coordinator.IntercityRailCoordinator(self.hass, entry, operators.OPERATORS["vline"])
        self.c.routes.projector = geometry.Projector(GEO)
        self.c.routes.due = lambda: False

        async def cached():
            return None
        self.c.routes.async_load_cached = cached
        _ha_stub.ISSUES.clear()

    def answer(self):
        if isinstance(self.feed, Exception):
            raise self.feed
        return self.feed, self.updates, "v1"

    def poll(self, now, feed, updates=None):
        self.now, self.feed, self.updates = now, feed, updates if updates is not None else empty()
        self.data = asyncio.run(self.c._async_update_data())
        return self.data["vehicles"]

    def die(self, now=None):
        """The 30 December feed: one old row, empty updates, HTTP 200."""
        now = T(11, 30) if now is None else now
        return self.poll(now, live(-37.5, now - 38000, "01-ABY--5-T0-8821"))


class Drawn(Case):
    def test_the_long_trains_marked_and_no_geelong(self):
        with self.assertLogs(coordinator._LOGGER, "WARNING") as logs:
            v = self.die()
        self.assertEqual(sorted(v), ["8605-30", "8607-30", "8609-30"])
        a = attributes.to_attributes(v[FIRST], "vline")
        self.assertEqual((a["marker_status"], a["marker_fade"]["min"], a["position_source"]), ("Timetable", 0.5, "estimated"))
        self.assertEqual(a["line_name"], "Albury - Melbourne via Seymour · timetable only, live feed down")
        self.assertEqual((a["marker_label"], a["marker_color"], a["next_stop"]), ("8605", "#8F1A95", "Benalla Station"))
        for k in ("fix_latitude", "fix_longitude", "previous_latitude", "segment_duration_s", "stalled", "delay_min"):
            self.assertNotIn(k, a)
        json.dumps(a)
        self.assertIn("since 2026-12-30 00:56 (Melbourne time), and 3 trains", logs.output[0])

    def test_between_its_stops_by_the_clock_and_on_its_line(self):
        v = self.die(T(12, 2, 30))                          # 8605: 11:05 from B, 12:00 at C, 13:00 at D
        self.assertAlmostEqual(v[FIRST]["latitude"], -36.0 + 2.5 / 60, places=3)
        self.assertEqual((v[FIRST]["icon_rotation_basis"], v[FIRST]["course_deg"]), ("course", 0.0))
        for t in range(int(T(12, 3)), int(T(13, 10)), 30):
            for rec in self.die(t).values():
                self.assertLess(off_line_m(rec["latitude"], rec["longitude"]), 30)

    def test_it_slides_along_the_line(self):
        self.die(T(11, 30))
        rec = self.die(T(11, 30, 30))[FIRST]
        self.assertEqual(rec["track_path"][-1], [rec["latitude"], rec["longitude"]])
        self.assertNotIn("position_jump", rec)

    def test_standing_at_a_stop(self):
        rec = self.die(T(11, 2))[FIRST]
        self.assertAlmostEqual(rec["latitude"], -37.0, places=4)
        self.assertNotIn("course_deg", rec)
        self.assertEqual(rec["icon_rotation_basis"], "held")

    def test_it_does_not_run_on_through_its_stop(self):
        for m, s in ((58, 0), (58, 30), (59, 0), (59, 30)):
            self.die(T(10, m, s))
        for s in range(0, 300, 30):                         # 11:00 to 11:05 at B
            self.assertAlmostEqual(self.die(T(11, 0, s))[FIRST]["latitude"], -37.0, places=4)

    def test_standing_it_is_told_to_hold(self):
        self.die(T(11, 2))
        extra = self.c._last_snap.extras[FIRST]
        self.assertEqual({k: extra.get(k, "absent") for k in src.HOLD}, src.HOLD)

    def test_the_count_stays_the_live_trains(self):
        self.die()
        self.assertEqual((self.data["trains_in_service"], len(self.data["vehicles"])), (0, 3))

    def test_live_updates_still_say_the_delay(self):
        self.poll(T(11, 30), live(-37.5, T(1), "01-ABY--5-T0-8821"),
                  update((3, 0, 780), (4, 0, 780), trip="01-ABY--5-T0-8605", start=DAY))
        rec = self.data["vehicles"][FIRST]
        self.assertEqual((rec["delay_min"], rec["late_threshold_min"]), (13, 11))
        self.assertNotIn("marker_status", rec)


class Notice(Case):
    def test_said_once_and_taken_back(self):
        with self.assertLogs(coordinator._LOGGER, "INFO") as logs:
            self.die(T(11, 30))
            self.die(T(11, 30, 30))
            self.assertEqual(list(_ha_stub.ISSUES), [(const.DOMAIN, "vline_feed_dead_E1")])
            kw = _ha_stub.ISSUES[(const.DOMAIN, "vline_feed_dead_E1")]
            self.assertEqual((kw["translation_key"], kw["is_fixable"]), ("vline_feed_dead", False))
            self.assertEqual(kw["translation_placeholders"], {"name": "V/Line", "since": "2026-12-30 00:56", "trains": "3"})
            self.poll(T(11, 31), live(-36.9, T(11, 30, 50)))
            self.poll(T(11, 31, 30), live(-36.9, T(11, 31, 20)))
        self.assertEqual(_ha_stub.ISSUES, {})
        self.assertEqual([r.levelname for r in logs.records], ["WARNING", "INFO"])

    def test_the_text_has_every_placeholder(self):
        comp = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "live_track_intercity_rail"
        texts = [json.loads((comp / f).read_text(encoding="utf-8"))["issues"]["vline_feed_dead"]
                 for f in ("strings.json", "translations/en.json")]
        self.assertEqual(*texts)
        self.assertIn("{name}", texts[0]["title"])
        for p in ("{since}", "{trains}"):
            self.assertIn(p, texts[0]["description"])

    def test_removing_the_entry_takes_it_away(self):
        with self.assertLogs(coordinator._LOGGER, "WARNING"):
            self.die()
        self.c.async_release()
        self.assertEqual(_ha_stub.ISSUES, {})


class Thin(Case):
    """1 January 2027 (backlog 424): a feed that lives without most of its trains."""

    def thin(self, start=T(11, 30)):
        # A live train of another number: none of the three that should be out.
        for s in range(0, 601, 30):
            v = self.poll(start + s, live(-37.4, start + s - 20, "01-ABY--5-T0-8699"))
        return v

    def test_the_missing_ones_marked_and_the_notice(self):
        with self.assertLogs(coordinator._LOGGER, "INFO") as logs:
            v = self.thin()
            self.assertEqual(sorted(v), ["8605-30", "8607-30", "8609-30", "8699-30"])
            self.assertEqual(v[FIRST]["line_name"], "Albury - Melbourne via Seymour · timetable only, no live position")
            self.assertEqual(v[FIRST]["marker_status"], "Timetable")
            self.assertNotIn("marker_status", v["8699-30"])
            self.assertEqual(self.data["trains_in_service"], 1)
            self.assertEqual(list(_ha_stub.ISSUES), [(const.DOMAIN, "vline_feed_dead_E1")])
            kw = _ha_stub.ISSUES[(const.DOMAIN, "vline_feed_dead_E1")]
            self.assertEqual(kw["translation_key"], "vline_feed_thin")
            self.assertEqual(kw["translation_placeholders"],
                             {"name": "V/Line", "since": "2026-12-30 11:40", "trains": "3", "live": "0"})
            for s in (30, 60):
                now = T(11, 40, s)
                self.poll(now, positions(*[("01-ABY--5-T0-86%s" % n, DAY, -36.9, 145.0, now - 20, ABY) for n in ("05", "07")]))
        self.assertEqual(_ha_stub.ISSUES, {})
        self.assertEqual([r.levelname for r in logs.records], ["WARNING", "INFO"])
        self.assertIn("only 0 of the 3 trains", logs.output[0])

    def test_a_failed_read_keeps_what_was_drawn(self):
        with self.assertLogs(coordinator._LOGGER, "WARNING"):
            self.thin()
            v = self.poll(T(11, 40, 30), coordinator.KeyedError("HTTP 500 from x"))
        self.assertEqual(sorted(v), ["8605-30", "8607-30", "8609-30", "8699-30"])
        self.assertEqual(v[FIRST]["marker_status"], "Timetable")

    def test_the_text_has_every_placeholder(self):
        comp = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "live_track_intercity_rail"
        texts = [json.loads((comp / f).read_text(encoding="utf-8"))["issues"]["vline_feed_thin"]
                 for f in ("strings.json", "translations/en.json")]
        self.assertEqual(*texts)
        self.assertIn("{name}", texts[0]["title"])
        for p in ("{live}", "{trains}", "{since}"):
            self.assertIn(p, texts[0]["description"])


class Switching(Case):
    def test_from_live_to_the_timetable(self):
        self.poll(T(10, 30), live(-37.4, T(10, 30)))
        with self.assertLogs(coordinator._LOGGER, "WARNING"):
            rec = self.poll(T(10, 50, 1), live(-37.4, T(10, 30)))[FIRST]
        self.assertIs(rec["position_jump"], True)
        for k in ("previous_latitude", "track_path", "segment_duration_s"):
            self.assertNotIn(k, rec)
        self.assertNotIn("position_jump", self.poll(T(10, 50, 31), live(-37.4, T(10, 30)))[FIRST])

    def test_back_to_live_places_it_even_a_little_behind(self):
        # The estimate never goes back along its line under 5 km: without forgetting it, the marker would wait ahead.
        with self.assertLogs(coordinator._LOGGER, "WARNING"):
            before = self.die(T(12, 30))[FIRST]["latitude"]
        behind = before - 0.02                              # 2.2 km
        rec = self.poll(T(12, 30, 30), live(behind, T(12, 30, 30)))[FIRST]
        self.assertAlmostEqual(rec["latitude"], behind, places=3)
        self.assertIs(rec["position_jump"], True)
        for k in ("previous_latitude", "track_path", "marker_status", "marker_fade"):
            self.assertNotIn(k, rec)
        self.assertEqual(rec["line_name"], "Albury - Melbourne via Seymour")
        self.assertEqual(self.data["trains_in_service"], 1)
        self.assertIn("8607-30", self.data["vehicles"])     # the others stay

    def test_a_live_fix_older_than_the_timetables_time_is_taken(self):
        # Standing, the timetable's time is the poll's own: every live fix is older than that.
        with self.assertLogs(coordinator._LOGGER, "WARNING"):
            self.die(T(11, 4, 50))
            before = self.die(T(12, 0, 0))[FIRST]["latitude"]
        rec = self.poll(T(12, 0, 10), live(-36.1, T(11, 59, 40)))[FIRST]
        self.assertAlmostEqual(before, -36.0, places=3)
        self.assertLess(rec["latitude"], -36.05)
        self.assertIs(rec["position_jump"], True)

    def test_a_live_fix_is_not_joined_to_the_stop_it_was_timed_from(self):
        # A fix published as it is keeps what Fleet remembers: without restart(), an 80 s slide from B, where the
        # timetable's own position stood.
        with self.assertLogs(coordinator._LOGGER, "WARNING"):
            self.die(T(11, 6))
        rec = self.poll(T(11, 6, 30), live(-36.95, T(11, 6, 20)))[FIRST]
        self.assertEqual((rec["position_source"], rec["position_jump"]), ("observed", True))
        self.assertAlmostEqual(rec["latitude"], -36.95, places=4)
        for k in ("previous_latitude", "previous_longitude", "segment_duration_s"):
            self.assertNotIn(k, rec)

    def test_ten_minutes_after_the_feed_is_back_only_live_trains(self):
        with self.assertLogs(coordinator._LOGGER, "WARNING"):
            self.die(T(11, 30))
        for s in range(30, 1000, 30):
            v = self.poll(T(11, 30, s), live(-36.95, T(11, 30, s - 10)))
        self.assertEqual(sorted(v), [FIRST])


class Failing(Case):
    def test_a_failing_feed_is_ridden_out_then_the_timetable(self):
        boom = coordinator.KeyedError("HTTP 500 from x")
        self.poll(T(10, 30), live(-37.4, T(10, 30)))
        self.poll(T(10, 35), boom)                          # the last answer, held
        self.assertEqual(sorted(self.data["vehicles"]), [FIRST])
        with self.assertRaises(_ha_stub.UpdateFailed):
            self.poll(T(10, 45), boom)
        v = self.poll(T(10, 50, 1), boom)
        self.assertEqual(sorted(v), ["8605-30", "8607-30", "8609-30"])
        self.assertEqual(v[FIRST]["marker_status"], "Timetable")

    def test_a_refused_key_is_never_a_dead_feed(self):
        refused = coordinator.VicKeyRefused("HTTP 403 from x")
        for m in range(0, 60, 5):
            with self.assertRaises(_ha_stub.UpdateFailed):
                self.poll(T(11, m), refused)
        self.assertEqual(_ha_stub.ISSUES, {})


if __name__ == "__main__":
    unittest.main()
