"""A marker that goes leaves no record in Home Assistant's list of exposed entities (saw_livetrack.exposed).

geo_location.py runs here with stand-ins for Home Assistant and for the modules beside it: what is tested is what this
integration does when a marker comes, goes, and was left by the last run.
"""

import asyncio
import importlib
import importlib.abc
import importlib.machinery
import pathlib
import re
import sys
import types
import unittest

from saw_livetrack import exposed

COMP = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "live_track_intercity_rail"
PKG = "_exposed_test"
NO = {"should_expose": False}


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


class Marker:
    """The part of Home Assistant's entity that the platform uses."""

    hass = None
    entity_id = None

    async def async_remove(self, force_remove=False):
        del self.hass.states[self.entity_id]


class StandIn(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return type(name, (), {})


class Finder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, name, path=None, target=None):
        ours = name.startswith(PKG + ".") and name not in (PKG + ".geo_location", PKG + ".const")
        if ours or name.split(".")[0] == "homeassistant":
            return importlib.machinery.ModuleSpec(name, self, is_package=True)
        return None

    def create_module(self, spec):
        m = StandIn(spec.name)
        m.__path__ = []
        m.callback, m.slugify, m.GeolocationEvent = (lambda f: f), slug, Marker
        return m

    def exec_module(self, module):
        pass


def load():
    """geo_location, loaded and then taken out of sys.modules with the stand-ins."""
    mine = lambda n: n.split(".")[0] in ("homeassistant", PKG)  # noqa: E731
    before = {n: sys.modules.pop(n) for n in list(sys.modules) if mine(n)}
    package, finder = types.ModuleType(PKG), Finder()
    package.__path__ = [str(COMP)]
    sys.modules[PKG] = package
    sys.meta_path.insert(0, finder)
    try:
        return importlib.import_module(PKG + ".geo_location"), importlib.import_module(PKG + ".const")
    finally:
        sys.meta_path.remove(finder)
        for n in [n for n in sys.modules if mine(n)]:
            del sys.modules[n]
        sys.modules.update(before)


class Coordinator:
    operator = types.SimpleNamespace(short="Blue Line", attribution="")
    data = None

    def async_add_listener(self, heard):
        self.heard = heard
        return lambda: None


    def show(self, ids, gone):
        self.data = {"vehicles": {i: {} for i in ids}, "departed": list(gone)}


class Home:
    def __init__(self):
        self.records, self.states, self.tasks = {}, {}, []
        self.coordinator = Coordinator()
        self.data = {
            exposed.KEY: types.SimpleNamespace(entities=self.records),
            CONST.DOMAIN: {"e": self.coordinator},
        }

    def async_create_task(self, task):
        self.tasks.append(task)

    def add(self, entities):
        """As Home Assistant does: the id, the state, and the record its voice assistant asks for."""
        for e in entities:
            name = getattr(e, "suggested_object_id", None) or slug(e._attr_name)
            e.hass, e.entity_id = self, "geo_location." + name
            self.states[e.entity_id] = "1"
            self.records.setdefault(e.entity_id, types.SimpleNamespace(assistants={"conversation": dict(NO)}))

    def start(self):
        entry = types.SimpleNamespace(entry_id="e", data={}, options={}, async_on_unload=lambda f: None)
        asyncio.run(GEO.async_setup_entry(self, entry, self.add))

    def show(self, *ids, gone=()):
        self.coordinator.show(ids, gone)
        self.coordinator.heard()
        tasks, self.tasks = self.tasks, []
        for t in tasks:
            asyncio.run(t)


GEO, CONST = load()
ONE, TWO = "5-17", "6-18"
ONE_ID, TWO_ID = "geo_location.blue_line_train_5_17", "geo_location.blue_line_train_6_18"


class Exposed(unittest.TestCase):
    def setUp(self):
        self.home = Home()
        self.home.coordinator.show((), ())

    def test_the_record_goes_with_the_marker(self):
        self.home.start()
        self.home.show(ONE, TWO)
        self.assertEqual(set(self.home.records), {ONE_ID, TWO_ID})
        self.home.show(TWO, gone=(ONE,))
        self.assertEqual(set(self.home.states), {TWO_ID})
        self.assertEqual(set(self.home.records), {TWO_ID})

    def test_what_the_user_exposed_stays(self):
        self.home.start()
        self.home.show(ONE)
        self.home.records[ONE_ID].assistants["conversation"] = {"should_expose": True}
        self.home.show(gone=(ONE,))
        self.assertEqual(set(self.home.states), set())
        self.assertEqual(set(self.home.records), {ONE_ID})

    def test_setup_clears_what_the_last_run_left_and_nothing_else(self):
        other = "geo_location.lightning_strike_1"
        for i in (ONE_ID, other):
            self.home.records[i] = types.SimpleNamespace(assistants={"conversation": dict(NO)})
        self.home.start()
        self.assertEqual(set(self.home.records), {other})

    def test_without_the_list_the_marker_still_goes(self):
        self.home.start()
        self.home.show(ONE)
        del self.home.data[exposed.KEY]
        self.home.show(gone=(ONE,))
        self.assertEqual(self.home.states, {})


if __name__ == "__main__":
    unittest.main()
