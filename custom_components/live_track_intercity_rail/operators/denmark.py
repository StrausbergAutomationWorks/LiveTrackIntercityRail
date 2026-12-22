"""Denmark's intercity and regional railroads, one config entry each, on Rejseplanen's timetable and live times. No Home
Assistant imports.

Decided 2026-12-21 (Intercity SSOT section 2, Denmark; backlog 395): DSB, DSB Vores Tog, Nordjyske Jernbaner and Midtjyske
Jernbaner here; S-tog and Lokaltog to Live Track Commuter Rail; Oresundstag's Danish stretch on its Swedish entry
(operators/sweden.py). Midtjyske Jernbaner is in the timetable under Midttrafik, lines 92 and 93. Each user's own free
Dataudveksleren account. Placement: sources/denmark.py.

THE LOOK ("Use the colors as you found them", 15:17): DSB by product, from its own line maps; Vores Tog by timetable, from
its own route map; the other two their brand's one colour, having no line colours. A replacement bus takes the colour of
the line it replaces (15:23). The number is black or white, whichever has the better WCAG contrast with the fill (15:23),
computed, so a colour added later follows. The ring takes the number's colour. The same both ways: no second look was
decided.

LATE (D4c, "a settled matter"): DSB's published standard, on time within three minutes: late from 3, no second tier.
INFERRED for the other three.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from saw_livetrack.dataudveksleren import PORTAL_URL
from saw_livetrack.rejseplan import ATTRIBUTION, FEEDS, TERMS_URL

from .base import SOURCE_REJSEPLAN, Operator

BLACK = "#000000"
WHITE = "#FFFFFF"
RING_WIDTH = 3
LATE_MIN = 3

DSB_RED = "#B41730"
DSB_PRODUCTS = {"ICL": "#FAB45C", "IC": "#E63511", "RE": "#50AE30", "ECE": "#3D6077", "RJ": "#3D6077"}
VORES_TOG_OTHER = "#6D779A"
VORES_TOG_TIMETABLES = {"50": "#051EFA", "51": "#025F57", "53": "#CC334D", "54": "#94CC33", "55": "#11255B",
                        "61": "#FA6007", "84": "#FAD905", "90": "#80238B"}
NORDJYSKE = "#00214C"
MIDTJYSKE = "#AF1114"


def luminance(colour: str) -> float:
    """WCAG 2 relative luminance of "#RRGGBB"."""
    def channel(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(int(colour[i:i + 2], 16)) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def best_text(fill: str) -> str:
    """Black or white, whichever contrasts more with the fill."""
    lum = luminance(fill)
    return BLACK if (lum + 0.05) / 0.05 >= 1.05 / (lum + 0.05) else WHITE


def look(fill: str) -> dict[str, Any]:
    text = best_text(fill)
    return {"marker_color": fill, "marker_ring_color": text, "marker_ring_width": RING_WIDTH, "marker_label_color": text,
            "marker_label_outline_color": "none", "marker_arrow_color": fill, "marker_arrow_outline_color": text}


def dsb_styling(rec: Mapping[str, Any]) -> dict[str, Any]:
    # A bus's `route_code` is the product it replaces; a train's product is its own. A bus is drawn as one (contract
    # D4a-bus, LiveTrackMapCard 0.1.21); an older card draws its disc.
    keys = look(DSB_PRODUCTS.get(rec.get("route_code") or rec.get("service_family"), DSB_RED))
    return {**keys, "marker_shape": "bus"} if rec.get("replacement_bus") else keys


def vores_tog_styling(rec: Mapping[str, Any]) -> dict[str, Any]:
    return look(VORES_TOG_TIMETABLES.get(rec.get("route_code"), VORES_TOG_OTHER))


def one_colour(fill: str) -> Callable[[Mapping[str, Any]], dict[str, Any]]:
    keys = look(fill)
    return lambda rec: dict(keys)


def _operator(op_id: str, name: str, feed: str, styling: Callable[[Mapping[str, Any]], dict[str, Any]]) -> Operator:
    return Operator(
        # ! Permanent once released (operators/__init__.py).
        id=op_id,
        name=name,
        short=name,
        regions=("DK",),
        source=SOURCE_REJSEPLAN,
        source_options={"feed": feed, "dataset": FEEDS[feed][3]},
        attribution=ATTRIBUTION,
        terms_url=TERMS_URL,
        record_styling=styling,
        late_threshold_min=LATE_MIN,
        # Nothing is asked for per poll: the timetable is on disk, the live times are pushed.
        scan_interval_s=30,
        timed_without_fix=True,
        gtfs_from_source=True,
        needs_account=True,
        key_url=PORTAL_URL,
    )


DENMARK: tuple[Operator, ...] = (
    _operator("dsb", "DSB", "dsb", dsb_styling),
    _operator("vores_tog", "DSB Vores Tog", "vores_tog", vores_tog_styling),
    _operator("nordjyske_jernbaner", "Nordjyske Jernbaner", "nordjyske", one_colour(NORDJYSKE)),
    _operator("midtjyske_jernbaner", "Midtjyske Jernbaner", "midtjyske", one_colour(MIDTJYSKE)),
)
