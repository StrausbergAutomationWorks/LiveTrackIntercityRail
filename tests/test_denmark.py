"""sources/denmark.py, sources/denmark_lines.py and operators/denmark.py (Intercity SSOT section 2, Denmark; backlog 395),
the account form, and Oresundstag across the bridge. Offline: LiveTrackCore's fixtures, copied (Rejseplanen, CC BY 4.0):
14 trips of the timetable of 2026-12-14 and messages of the evening peak of 2026-12-21.
Run from the repo root: python -m unittest tests.test_denmark
"""

import asyncio
import datetime as dt
import gzip
import json
import math
import os
import pathlib
import shutil
import sys
import tempfile
import types
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _ha_stub  # noqa: E402
_ha_stub.install()
from _load import COMP, load  # noqa: E402

from saw_livetrack import rejseplan as rp  # noqa: E402
from saw_livetrack.gtfs import Fleet  # noqa: E402
from saw_livetrack.gtfs.realtime import Obs  # noqa: E402

src = load("sources.denmark")
lines = load("sources.denmark_lines")
base = load("sources.base")
geometry = load("geometry")
projection = load("projection")
attributes = load("attributes")
operators = load("operators")
look = load("operators.denmark")
flow = load("config_flow")
const = load("const")
coordinator = load("coordinator")
diagnostics = load("diagnostics")
FIX = pathlib.Path(__file__).resolve().parent / "fixtures"
MSGS = json.loads(gzip.decompress((FIX / "siri_et_20261221.json.gz").read_bytes()))
MONDAY = dt.date(2026, 12, 21)
DIR = tempfile.mkdtemp()
CACHE = os.path.join(DIR, rp.CACHE_NAME)
rp.build_cache(str(FIX / "rejseplan_cut_20261214.zip"), CACHE, "v1")
ACCOUNT = {"tenant_id": "00000001-1111-4111-8111-111111111111", "service_account_id": "00000002-1111-4111-8111-111111111111",
           "service_account_password": "pw", "subscription": "00000003-1111-4111-8111-111111111111"}


def tearDownModule():
    shutil.rmtree(DIR, ignore_errors=True)


def at(h, m, s=0):
    return rp.service_base(MONDAY) + h * 3600 + m * 60 + s


class Client:
    def path(self):
        return CACHE

    def version(self):
        return "v1"


def geo(feed):
    return src.StaticView(Client(), feed, clock=lambda: at(12, 0)).distill_geometry()


def km(a, b):
    p = math.pi / 180
    h = (math.sin((b[0] - a[0]) * p / 2) ** 2
         + math.cos(a[0] * p) * math.cos(b[0] * p) * math.sin((b[1] - a[1]) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(h))


class Drive:
    """The coordinator's own steps, without Home Assistant."""

    def __init__(self, op_id, key=None):
        self.op = operators.OPERATORS[op_id]
        self.projector = geometry.Projector(geo(self.op.source_options["feed"]))
        self.msgs = list(MSGS.get(key, ()))
        self.live = src.LiveFeed(self.op.source_options["dataset"], None)
        self.source, self.fleet = src.DenmarkTimetable(self.live), Fleet(**dict(self.op.fleet))

    def poll(self, now):
        while self.msgs and self.msgs[0][0] <= now:
            self.live.inbox.append(self.msgs.pop(0)[1].encode())
        snap = self.source.parse(now, self.projector.geometry)
        out = self.fleet.update(snap.observations, now, next_stops=snap.next_stops, trip_delays=snap.trip_delays)
        for vid, rec in out["vehicles"].items():
            rec.update({k: v for k, v in snap.extras.get(vid, {}).items() if k in base.EXTRA_KEYS})
            rec.update(self.op.marker_keys(rec))
            rec.update(self.op.lateness_for(rec))
        projection.apply(self.projector, snap, out, now, self.op.derive_speed, self.op.timed_without_fix,
                         self.op.timed_after_s)
        return {vid: attributes.to_attributes(rec, self.op.id) | {"at": (rec["latitude"], rec["longitude"])}
                for vid, rec in out["vehicles"].items()}


class OnTheMap(unittest.TestCase):
    def test_a_late_train_as_the_map_gets_it(self):
        d = Drive("vores_tog", "789")
        a = None
        for t in range(int(at(16, 58)), int(at(17, 6)), 30):
            a = d.poll(float(t))["5365-21"]
        self.assertEqual((a["marker_label"], a["line_name"], a["operator"]), ("5365", "Vores Tog 5365 · Aarhus H–Herning", "vores_tog"))
        self.assertEqual((a["position_source"], a["next_stop"]), ("estimated", "Hørning"))
        self.assertIn(a["delay_min"], (34, 35))
        self.assertEqual(a["late_threshold_min"], 3)
        self.assertNotIn("very_late_threshold_min", a)
        for gone in ("fix_latitude", "previous_latitude", "route_code", "service_family", "credit"):
            self.assertNotIn(gone, a)

    def test_no_delay_is_said_without_live_times(self):
        a = Drive("vores_tog").poll(at(17, 0))["5365-21"]
        self.assertNotIn("delay_min", a)
        self.assertIn("next_stop", a)

    def test_it_stays_on_its_line_and_moves_forward(self):
        d = Drive("dsb", "785")
        line = None
        last = None
        for t in range(int(at(17, 0)), int(at(17, 30)), 30):
            a = d.poll(float(t)).get("859-21")
            if a is None:
                continue
            if line is None:
                rid = next(r for r, x in d.projector.geometry["dk_table"]["runs"].items() if x["number"] == "859")
                line = d.projector._route(d.projector.geometry["trains"][rid][0])
            along, off = line.project(*a["at"])
            self.assertLess(off, 5)
            if last is not None:
                self.assertGreaterEqual(along, last - 5000)
            last = along
        self.assertIsNotNone(last)

    def test_red_to_green_at_herning(self):
        d = Drive("vores_tog")
        seen = []
        # 5357 runs Aarhus H-Skjern: timetable 53, then 51.
        for t in range(int(at(0, 0) + 51840), int(at(0, 0) + 59760), 60):
            a = d.poll(float(t)).get("5357-21")
            if a and (not seen or seen[-1][0] != a["marker_color"]):
                seen.append((a["marker_color"], a["next_stop"]))
        self.assertEqual([c for c, _ in seen], ["#CC334D", "#025F57"])
        self.assertEqual(seen[1][1], "Herning Messecenter")

    def test_a_replacement_bus_wears_the_line_it_replaces(self):
        d = Drive("dsb")
        run = next(x for x in d.projector.geometry["dk_table"]["runs"].values() if x["kind"] == "bus")
        a = d.poll(rp.service_base(MONDAY) + run["calls"][0][2] + 60)["10128-21"]
        self.assertTrue(a["line_name"].startswith("Togbus 10128 · "), a["line_name"])
        # No train of the cut timetable calls where it does, so DSB's own red; the rule itself: Lines.test_replaced.
        self.assertEqual(a["marker_color"], look.DSB_RED)
        self.assertEqual(a["marker_shape"], "bus")
        self.assertNotIn("replacement_bus", a)
        self.assertNotIn("marker_shape", look.dsb_styling({"service_family": "RE"}))
        rec = {"service_family": "RØD", "route_code": "RE"}
        self.assertEqual(look.dsb_styling(rec)["marker_color"], look.DSB_PRODUCTS["RE"])

    def test_before_the_timetable_is_there(self):
        snap = src.DenmarkTimetable().parse(at(12, 0), {})
        self.assertEqual((snap.observations, snap.skipped), ([], {"no_timetable": 1}))

    def test_a_new_day_distills_again(self):
        now = [at(23, 59)]
        v = src.StaticView(Client(), "dsb", clock=lambda: now[0])
        a = v.static_version()
        now[0] += 120
        self.assertNotEqual(a, v.static_version())


class Restart(unittest.TestCase):
    def test_what_was_heard_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            a = src.LiveFeed("789", d)
            a.inbox.extend(b.encode() for _, b in MSGS["789"])
            now = MSGS["789"][-1][0]
            times = a.take(now)
            a.save(now)
            self.assertEqual(os.listdir(d), ["saw_rejseplan_live_789.json"])
            b = src.LiveFeed("789", d)
            self.assertEqual(b.take(now + 60).journeys, times.journeys)

    def test_a_spoiled_file_and_a_bad_message_cost_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            pathlib.Path(d, "saw_rejseplan_live_789.json").write_text("{", encoding="utf-8")
            a = src.LiveFeed("789", d)
            a.inbox.extend([b"junk", MSGS["789"][0][1].encode()])
            self.assertEqual((len(a.take(1.0).journeys), a.bad), (1, 1))


class Lines(unittest.TestCase):
    def test_signatures(self):
        for station, want in (("Skjern", "51"), ("Herning", None), ("Varde", None), ("Varde Nord", "51"), ("Ry", "53"),
                              ("Rybjerg", None), ("Ringe", "61"), ("Vejle", "90")):
            self.assertEqual(lines.signature(station), want, station)

    def test_by_number_where_no_station_says(self):
        learnt = lines.hundreds([("5163", ["Oksbøl", "Varde"]), ("5201", ["Skjern", "Varde"]), ("5203", ["Skjern"]),
                                 ("5203", ["Skjern", "Skive"])])
        self.assertEqual(learnt, {51: "84", 52: "51"})
        self.assertEqual(lines.timetables(["Varde", "Esbjerg"], "5111", learnt), ["84"])
        self.assertEqual(lines.timetables(["Varde", "Esbjerg"], "9911", learnt), [None])

    def test_the_change(self):
        self.assertEqual(lines.timetables(["Ikast", "Herning", "Studsgård", "Kibæk"], "1", {}), ["53", "51", "51"])
        self.assertEqual(lines.timetables(["Kibæk", "Studsgård", "Herning", "Ikast"], "1", {}), ["51", "51", "53"])

    def test_replaced(self):
        trains = {"IC": [frozenset("ABE")], "RE": [frozenset("ABCDE")], "ICL": [frozenset("AE")]}
        self.assertEqual(lines.replaced_product(list("ABCD"), trains), "RE")
        self.assertEqual(lines.replaced_product(list("AE"), trains), "RE")      # a tie: the one that stops most often
        self.assertIsNone(lines.replaced_product(list("AZ"), trains))


class Look(unittest.TestCase):
    def test_text_as_computed_on_2026_12_21(self):
        # DK note, 11e: black on these fills, white on those.
        for black in ("#E63511", "#50AE30", "#FAB45C", "#94CC33", "#FAD905", "#FA6007", "#6D779A"):
            self.assertEqual(look.best_text(black), "#000000", black)
        for white in ("#3D6077", "#B41730", "#11255B", "#CC334D", "#80238B", "#025F57", "#051EFA", "#00214C", "#AF1114"):
            self.assertEqual(look.best_text(white), "#FFFFFF", white)

    def test_the_four(self):
        dk = operators.operators_in("DK")
        self.assertEqual({o.id: o.source_options["dataset"] for o in dk},
                         {"dsb": "785", "vores_tog": "789", "nordjyske_jernbaner": "787", "midtjyske_jernbaner": "783"})
        for o in dk:
            self.assertEqual((o.needs_account, o.needs_key, o.lateness_keys()), (True, False, {"late_threshold_min": 3}))
            self.assertIn("CC BY 4.0", o.attribution)
        self.assertEqual([o.id for o in operators.OPERATORS.values() if o.optional_dataset], ["oresundstag"])


def swede(number, lon, age, now, delay=None):
    snap = base.Snapshot()
    key = f"{number}-21"
    snap.observations.append(Obs(vehicle_id=key, lat=55.57, lon=lon, observed_at=dt.datetime.fromtimestamp(now - age, dt.timezone.utc),
                                 in_service=True, train=number, line=None, reported_course=None, trip_id=key))
    snap.extras[key] = {"line_name": f"Öresundståg {number} · x–Hyllie"}
    snap.next_stops[key] = ("Hyllie", now)
    if delay is not None:
        snap.trip_delays[key] = delay
    return snap


class Oresund(unittest.TestCase):
    """1149 runs to Denmark, 1152 from it (Monday 21 December 2026)."""

    def setUp(self):
        ends = {"a": {"name": "Hyllie", "population": 339316}, "b": {"name": "Göteborg C", "population": 674529},
                "c": {"name": "Karlskrona C", "population": 36423}}
        self.dk = src.OresundDenmark(src.OresundView(Client(), clock=lambda: at(12, 0)), None, ends)
        self.geo = {"stops": {"Hie": [55.56, 12.97]}, "shapes": {}, "trains": {}}
        view = self.dk._view.refresh()
        self.runs = {x["number"]: x for x in view["dk_table"]["runs"].values()}
        self.names = view["stop_names"]

    def when(self, number, station, arrive=False):
        return rp.service_base(MONDAY) + next(c[1 if arrive else 2] for c in self.runs[number]["calls"]
                                              if self.names[c[0]] == station)

    def merge(self, snap, now):
        return self.dk.merge(snap, now, self.geo)

    def test_the_danish_part_alone(self):
        self.assertEqual([self.names[c[0]] for c in self.runs["1149"]["calls"]][:2], ["Hyllie", "Københavns Lufthavn"])
        self.assertEqual(self.names[self.runs["1152"]["calls"][-1][0]], "Hyllie")
        view = self.dk._view.geo
        self.assertTrue(all(12.5 < p[1] < 13.0 for pts in view["shapes"].values() for p in pts))

    def test_in_sweden_it_is_trafikverkets(self):
        now = self.when("1149", "Hyllie") + 60
        snap = self.merge(swede("1149", 12.95, 10, now), now)
        self.assertEqual([o.lon for o in snap.observations if o.train == "1149"], [12.95])
        self.assertNotIn("credit", snap.extras["1149-21"])

    def test_across_the_bridge_one_train_stays_one(self):
        now = self.when("1149", "Københavns Lufthavn", arrive=True) - 120
        snap = self.merge(swede("1149", 12.7386, 30, now), now)       # Trafikverket's last fix, at Peberholm
        self.assertEqual([o.vehicle_id for o in snap.observations].count("1149-21"), 1)
        x = snap.extras["1149-21"]
        self.assertEqual((x["credit"], x["no_fix"], snap.next_stops["1149-21"][0]), (rp.ATTRIBUTION, True, "Københavns Lufthavn"))
        self.assertIn(snap.route_keys["1149-21"], self.geo["trains"])
        self.assertIn("Hie", self.geo["stops"])

    def test_after_trafikverket_lets_go(self):
        now = self.when("1149", "København H") - 30
        snap = self.merge(base.Snapshot(), now)
        self.assertIn("1149-21", [o.vehicle_id for o in snap.observations])

    def test_as_late_as_sweden_said(self):
        early = self.when("1149", "Hyllie") - 300
        self.merge(swede("1149", 12.98, 5, early, delay=600), early)
        now = self.when("1149", "Københavns Lufthavn", arrive=True) + 60
        snap = self.merge(base.Snapshot(), now)
        self.assertEqual(snap.next_stops["1149-21"], ("Københavns Lufthavn", self.when("1149", "Københavns Lufthavn", arrive=True) + 600))

    def test_out_of_denmark_until_sweden_has_it(self):
        now = self.when("1152", "Københavns Lufthavn") + 60
        self.assertIn("1152-21", [o.vehicle_id for o in self.merge(base.Snapshot(), now).observations])
        now += 420
        snap = self.merge(swede("1152", 12.90, 10, now), now)
        self.assertEqual([o.lon for o in snap.observations if o.vehicle_id == "1152-21"], [12.90])

    def test_no_answer_from_sweden_is_still_no_answer(self):
        self.assertIsNone(self.merge(None, at(12, 0)))

    def test_the_look_is_kept(self):
        run = {"ends": ["Göteborg C", "Østerport"]}
        self.assertIs(self.dk._toward_hub(run, True), False)          # out of Göteborg, the larger city
        self.assertIs(self.dk._toward_hub({"ends": ["Karlskrona C", "Østerport"]}, True), True)
        self.assertIs(self.dk._toward_hub({"ends": ["Østerport", "Göteborg C"]}, False), True)
        self.assertIs(self.dk._toward_hub({"ends": ["Østerport", "Karlskrona C"]}, False), False)
        self.assertIsNone(self.dk._toward_hub({"ends": ["Østerport", "Nowhere"]}, False))


class Form(unittest.TestCase):
    def setUp(self):
        self.real, self.calls, self.answer = flow.dataudveksleren.check, [], None

        async def check(session, *args):
            self.calls.append(args)
            return self.answer
        flow.dataudveksleren.check = check
        self.addCleanup(setattr, flow.dataudveksleren, "check", self.real)

    def new(self, entries=()):
        f = flow.IntercityRailConfigFlow()
        f._entries, f.hass = entries, _ha_stub.Hass(DIR)
        asyncio.run(f.async_step_user({"region": "DK"}))
        return f, asyncio.run(f.async_step_operator({"operator": "dsb"}))

    def test_the_account_step(self):
        f, form = self.new()
        self.assertEqual((form["step_id"], form["placeholders"]["dataset"]), ("account", "785"))
        done = asyncio.run(f.async_step_account({k: f" {v} " for k, v in ACCOUNT.items()}))
        self.assertEqual((done["title"], done["data"]), ("DSB", {"operator": "dsb", **ACCOUNT}))
        self.assertEqual(self.calls[0][3], "785")

    def test_a_refusal_is_said_and_the_values_stay(self):
        f, _ = self.new()
        self.answer = "invalid_subscription"
        form = asyncio.run(f.async_step_account(dict(ACCOUNT)))
        self.assertEqual((form["errors"], form["schema"]["suggested"]), ({"base": "invalid_subscription"}, ACCOUNT))

    def test_the_account_is_offered_again_the_subscription_is_not(self):
        held = types.SimpleNamespace(data={"operator": "vores_tog", **ACCOUNT}, options={})
        _, form = self.new([held])
        self.assertEqual(form["schema"]["suggested"], {k: v for k, v in ACCOUNT.items() if k != "subscription"})
        held = types.SimpleNamespace(data={"operator": "oresundstag", "api_key": "k"}, options={"scan_interval": 30, **ACCOUNT})
        _, form = self.new([held])
        self.assertEqual(form["schema"]["suggested"]["tenant_id"], ACCOUNT["tenant_id"])

    def test_new_values_when_they_are_refused(self):
        f, _ = self.new()
        f._reauth = types.SimpleNamespace(data={"operator": "dsb", **ACCOUNT})
        form = asyncio.run(f.async_step_reauth(f._reauth.data))
        self.assertEqual(form["step_id"], "reauth_account")
        self.assertNotIn("service_account_password", form["schema"]["suggested"])
        asyncio.run(f.async_step_reauth_account({**ACCOUNT, "service_account_password": "new"}))
        self.assertEqual(f._reauth.data["service_account_password"], "new")

    def test_the_texts_have_every_step_and_error(self):
        for name in ("strings.json", "translations/en.json"):
            d = json.loads((COMP / name).read_text(encoding="utf-8"))
            for step in ("account", "reauth_account"):
                self.assertEqual(set(d["config"]["step"][step]["data"]), set(const.ACCOUNT_KEYS))
            self.assertLessEqual({"invalid_auth", "invalid_subscription", "cannot_connect"}, set(d["config"]["error"]))
            self.assertLessEqual(set(const.ACCOUNT_KEYS), set(d["options"]["step"]["init_oresundstag"]["data"]))
            self.assertLessEqual({"invalid_auth", "invalid_subscription", "cannot_connect"}, set(d["options"]["error"]))

    def test_the_download_hides_the_account(self):
        entry = types.SimpleNamespace(entry_id="e", data={"operator": "dsb", **ACCOUNT}, options=dict(ACCOUNT))
        co = types.SimpleNamespace(data={}, operator=operators.OPERATORS["dsb"], skipped={}, placement={},
                                   fleet=types.SimpleNamespace(stats=dict), routes=types.SimpleNamespace(info=None),
                                   live_feed_status=lambda: {"dataset": "785"}, vline_fallback_status=lambda: None)
        out = asyncio.run(diagnostics.async_get_config_entry_diagnostics(
            types.SimpleNamespace(data={const.DOMAIN: {"e": co}}), entry))
        for v in ACCOUNT.values():
            self.assertNotIn(v, json.dumps(out))


class Coordinator(unittest.TestCase):
    def make(self, op_id, data=None, options=None):
        hass = _ha_stub.Hass(DIR)
        started, asked = [], []
        entry = types.SimpleNamespace(domain="x", data={"operator": op_id, **(data or {})}, options=options or {},
                                      async_start_reauth=lambda h: asked.append(1),
                                      async_create_background_task=lambda h, coro, name: started.append(coro.close() or name) or
                                      types.SimpleNamespace(done=lambda: False, cancel=lambda: started.append("cancelled")))
        co = coordinator.IntercityRailCoordinator(hass, entry, operators.OPERATORS[op_id])
        self.addCleanup(co.async_release)
        return co, hass, started, asked

    def test_the_feed_runs_beside_the_trains(self):
        co, hass, started, asked = self.make("dsb", ACCOUNT)
        co._rp_client.path = lambda: CACHE
        co._rp_client.version = lambda: "v1"
        snap = asyncio.run(co._fetch())
        self.assertEqual((snap.skipped, started), ({"no_timetable": 1}, ["dsb live times"]))
        asyncio.run(co._fetch())
        self.assertEqual(len(started), 1)
        # Refused for ten minutes: asked once, and the poll goes on.
        co._dk_reader.refused, co._dk_reader.refused_since = "invalid_auth", 0.0
        self.assertIsNotNone(asyncio.run(co._fetch()))
        asyncio.run(co._fetch())
        self.assertEqual(asked, [1])
        self.assertNotIn("pw", json.dumps(co.live_feed_status()))
        co.async_release()
        self.assertEqual((started[-1], rp.SHARED_KEY in hass.data), ("cancelled", False))

    def test_oresundstag_with_and_without_an_account(self):
        co, _, _, _ = self.make("oresundstag", {"api_key": "k"})
        self.assertIsNotNone(co._dk_oresund)
        self.assertIsNone(co.live_feed_status())
        co, _, _, _ = self.make("oresundstag", {"api_key": "k"}, ACCOUNT)
        self.assertEqual(co.live_feed_status()["dataset"], "800")
        co, _, _, _ = self.make("sj", {"api_key": "k"})
        self.assertIsNone(co._dk_oresund)


class Copies(unittest.TestCase):
    def test_shared_registration_is_the_reference(self):
        import saw_livetrack
        ref = pathlib.Path(saw_livetrack.__file__).resolve().parents[2] / "reference" / "shared_rejseplan.py"
        if not ref.exists():
            self.skipTest("the library is installed, not cloned")
        self.assertEqual(ref.read_bytes().replace(b"\r\n", b"\n"), (COMP / "shared_rejseplan.py").read_bytes().replace(b"\r\n", b"\n"))


if __name__ == "__main__":
    unittest.main()
