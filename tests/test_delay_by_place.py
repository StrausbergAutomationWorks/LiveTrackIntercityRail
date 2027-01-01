"""sources/delay_by_place.py: how late a train is from where it is (backlog 422), alone and through Renfe (Spain).
Run from the repo root:  python tests/test_delay_by_place.py
"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from _load import load  # noqa: E402

from saw_livetrack.gtfs.place import Place, TripLine  # noqa: E402

dbp = load("sources.delay_by_place")

# Four stops 100 km apart on a line running north, an hour between them, five minutes at each.
H = 3600.0
ROWS = [(n, "S%d" % n, (n - 1) * H, (n - 1) * H + 300) for n in (1, 2, 3, 4)]
KM = 1 / 111.19493
LINE = TripLine([(40.0, -3.0), (40.0 + 300 * KM, -3.0)], [(n, (40.0 + 100 * (n - 1) * KM, -3.0)) for n in (1, 2, 3, 4)])


class Case(unittest.TestCase):
    def setUp(self):
        self.runs = dbp.RunDelays()

    def at(self, km, now, still=0.0, way=True, key="k", trip="t"):
        """The delay, in minutes, of a train `km` along at `now`."""
        d = km * 1000.0
        got = self.runs.late(key, trip, ROWS, LINE.place(d, now), now, still, (d, dict(LINE.stops)) if way else None)
        return None if got is None else got / 60


class AtAStop(Case):
    def test_nothing_at_the_first_stop(self):
        self.assertIsNone(self.at(0, 200))
        self.assertIsNone(self.at(0, 3000, still=600))

    def test_the_arrival_it_is_seen_to_make(self):
        self.at(90, H + 400)
        self.assertEqual(self.at(100, H + 600), 10)
        # Standing, still inside its stop: the arrival's.
        self.runs = dbp.RunDelays()
        self.at(90, H - 400)
        self.assertEqual(self.at(100, H - 120), -2)
        self.assertEqual(self.at(100, H + 60, still=180), -2)

    def test_standing_past_its_departure(self):
        self.at(90, H - 400)
        self.at(100, H)
        self.assertEqual(self.at(100, H + 300 + 480, still=780), 8)

    def test_first_seen_standing_there(self):
        self.assertIsNone(self.at(100, H + 100))
        self.assertEqual(self.at(100, H + 600, still=500), 5)

    def test_a_position_that_stays_for_a_quarter_of_an_hour(self):
        self.at(90, H)
        self.at(100, H + 300)
        self.assertEqual(self.at(100, H + 1200, still=900), 15)
        self.assertIsNone(self.at(100, H + 1230, still=930))
        # Its last stop: it has arrived, and keeps the delay it arrived with.
        self.runs = dbp.RunDelays()
        self.at(290, 3 * H)
        self.at(300, 3 * H + 120)
        for s in range(600, 4200, 600):
            self.assertEqual(self.at(300, 3 * H + 120 + s, still=s), 2)


class OnTheWay(Case):
    def leave(self, late):
        """Past stop 2, `late` seconds after its departure."""
        self.at(90, H + late)
        self.at(100, H + 300 + late)

    def run_to(self, km, late=60):
        """On to `km`, `late` seconds behind its timetable, reporting every five minutes."""
        for k in range(105, km, 9):
            self.at(k, H + 300 + (k - 100) * 33 + late)

    def test_the_delay_it_left_with(self):
        self.leave(600)
        self.assertEqual(self.at(105, H + 300 + 720), 10)

    def test_it_leaves_when_it_moves_not_when_it_is_clear_of_the_stop(self):
        self.at(90, H)
        self.at(100, H + 300)
        self.at(100, H + 360, still=60)
        self.at(100.2, H + 400)
        self.assertEqual(self.at(101, H + 420), 1)

    def test_time_made_up(self):
        self.leave(600)
        # Half way 27.5 min after the timetable's departure, 4 late of the 10.
        self.assertAlmostEqual(self.at(150, H + 300 + 1650 + 240), 4)
        # Not before a fifth of the way.
        self.leave(600)
        self.assertEqual(self.at(115, H + 300 + 495 + 240), 10)
        # Never early on the way: it leaves no stop before its time.
        self.assertEqual(self.at(180, H + 300 + 600), 0)

    def test_time_lost_is_known_when_the_next_stop_is_due(self):
        self.leave(60)
        # Half way, where its timetable has it at H + 1950.
        self.run_to(150)
        self.assertEqual(self.at(150, H + 1950 + 300), 1)
        # Held there: behind by more than five minutes counts, past the five.
        self.assertAlmostEqual(self.at(150, H + 1950 + 900, still=600), 10)
        # And the next stop's own time, whatever its place says.
        self.runs = dbp.RunDelays()
        self.leave(60)
        self.run_to(198)
        self.assertEqual(self.at(198, 2 * H + 420, still=300), 7)

    def test_a_train_that_does_not_move_on_the_line(self):
        self.leave(60)
        self.run_to(195)
        for s in (0, 600, 1100):
            self.at(195, 2 * H + s, still=s)
        self.assertEqual(self.at(195, 2 * H + 1200, still=1200), 20)
        self.assertIsNone(self.at(195, 2 * H + 1230, still=1230))

    def test_first_seen_on_the_way(self):
        self.assertIsNone(self.at(103, H + 900))
        self.assertAlmostEqual(self.at(150, H + 300 + 1650 + 300), 5)
        self.runs = dbp.RunDelays()
        self.assertIsNone(self.at(150, H + 300 + 1650 + 300, way=False))

    def test_a_stop_gone_by_between_two_polls(self):
        self.at(98, H + 600)
        self.assertEqual(self.at(103, H + 900), 10)

    def test_over_three_hours_is_another_run(self):
        self.assertAlmostEqual(self.at(150, H + 1950 + 3 * H), 180)
        self.assertIsNone(self.at(150, H + 1950 + 3 * H + 60))

    def test_another_trip_and_a_long_silence_begin_again(self):
        self.leave(600)
        self.assertIsNone(self.at(103, H + 1000, trip="other"))
        self.leave(600)
        self.assertIsNone(self.at(150, H + 300 + 600 + 901, way=False))
        self.at(103, H + 9000, key="another")
        self.assertEqual(set(self.runs._runs), {"another"})

    def test_no_place_no_answer(self):
        self.assertIsNone(self.runs.late("k", "t", ROWS, None, H))
        self.assertIsNone(self.runs.late("k", "t", [], Place(2, None, H), H))


class Places(unittest.TestCase):
    def test_how_far_along_a_train_is(self):
        p = dbp.TrainPlaces(lambda table, trip: ([(40.0, -3.0), (40.0 + 300 * KM, -3.0)],
                                                 {r[1]: (40.0 + 100 * (r[0] - 1) * KM, -3.0) for r in ROWS}))
        self.assertIsNone(p.way("k", "t"))
        p.place({}, "k", "t", 40.0 + 150 * KM, -3.0, H, H, ROWS, {})
        d, stops = p.way("k", "t")
        self.assertAlmostEqual(d, 150000, delta=50)
        self.assertEqual([round(v / 1000) for v in stops.values()], [0, 100, 200, 300])


if __name__ == "__main__":
    unittest.main()
