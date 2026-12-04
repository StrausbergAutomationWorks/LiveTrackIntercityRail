"""The Netherlands: NS's intercity trains (`ns`) and the regional trains of Arriva (`arriva`) and Keolis (`keolis`), on
NS's vehicle feed through the shared client saw_livetrack.ns. No Home Assistant imports.

Intercity SSOT 8.11. Lee 2026-11-11 ~03:00 CST ("Build, ship, publish and deploy"): IC here, SPR to Live Track Commuter
Rail, the regional ARR trains here as one entry per operator; 03:1x: one entry per COMPANY (Arriva's brands RRReis and
Blauwnet in `arriva`, Keolis's in `keolis`), the brand shown on the train. Which train is whose: saw_livetrack.ns
(NS's DVS `vervoerder`, else the brand's routes).

LATE (Lee: "Use 3/10"; 03:1x "3/10 for all"): NS counts a train on time when it arrives less than 3 minutes late (the
2025-2033 concession's definitions, NS note 4.3) and reports 10 minutes beside it; Arriva's quality reports (2017,
2018) define on time as within 3 minutes; Keolis's rule was not found, so the same. Late from 3, very late from 10.

THE LOOK (from 13 December 2026, backlog 369): the shared table saw_livetrack.ns.train_look, the same one Live Track
Commuter Rail reads. The label is the train's LINE ("IC19", "RS22"), its fill the line's colour on NS's Spoorkaart keyed
on owner and line (NS's IC23 pink, Blauwnet's IC23 red-orange), a ring by shade, the night lines in two versions, a
pill for IC, ICD and RE lines (06_MAP_CONTRACT.md D4a-pill) and a disc for S, RS and RB. The train number moves to the
hover. A train the table does not name: `ns` NS's yellow #FFC917 pill with its blue #003082 ring and the train number;
Arriva's and Keolis's the card's own look and the number. The line rides in the record-only `route_code`
(sources/ns.py); the dashboard draws these pills 28 px tall in a rule of their own. THE SWITCH (saw-livetrack 0.2.45):
before 13 December 2026 on the Dutch calendar every train keeps the look it had until then (Arriva's and Keolis's
the card's), so this ships before the day and switches itself at midnight there; an NS Intercity train is NS's
yellow pill and its number from 0.1.6 (2026-12-04), the look a train with no line keeps after the switch, in
place of the yellow disc.

15 s POLL: NS's positions change every ~10 s (NS note 4.5); the client reads the feed at most once per 9 s for every
consumer, inside NS's documented 300 requests per 5 minutes.

KEYED: each user brings their own NS key (apiportal.ns.nl, product Ns-App; one subscription per account). CREDIT:
saw_livetrack.ns.ATTRIBUTION (NS, and OVapi's CC0 timetable and delays).
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from saw_livetrack import ns as _ns
from saw_livetrack.ns import ATTRIBUTION, INTERCITY, KEY_URL, OP_ARRIVA, OP_KEOLIS, OP_NS, TERMS_URL

from .base import SOURCE_NS, Operator

LATE_MIN = 3
VERY_LATE_MIN = 10
SCAN_S = 15
DISCLAIMER = (". This integration is not sponsored by, affiliated with, or operated by NS, Arriva, Keolis or OVapi.")


def looks_for(train_type: str) -> Callable[[Mapping[str, Any]], dict[str, Any]]:
    """The record styling of one entry: its trains are of `train_type` in NS's feed (IC for `ns`, ARR for Arriva's
    and Keolis's), which picks the look of a train the table does not name (module docstring, THE LOOK)."""

    def ns_look(rec: Mapping[str, Any]) -> dict[str, Any]:
        # No train number: no marker_label here, so Fleet's stands (train_look labels only with a line or a number).
        keys = _ns.train_look({"number": rec.get("train"), "type": train_type, "route_name": rec.get("route_code"),
                               "brand": rec.get("brand"), "lines_live": rec.get("lines_live")})
        if train_type == "IC" and rec.get("lines_live") is False:
            # 0.1.6: before the switch an NS Intercity train is NS's yellow pill, not the yellow disc (THE LOOK).
            pill = _ns.fallback_look("IC")
            if "marker_label" in keys:
                pill["marker_label"] = keys["marker_label"]
            return pill
        return keys

    return ns_look


def _operator(op_id: str, name: str, short: str, record_styling) -> Operator:
    return Operator(
        # ! Permanent (operators/__init__.py). Lee 2026-11-11 03:1x: ns, arriva, keolis.
        id=op_id,
        name=name,
        short=short,
        regions=("NL",),
        source=SOURCE_NS,
        source_options={"consumer": INTERCITY, "operator": op_id},
        attribution=ATTRIBUTION + DISCLAIMER,
        terms_url=TERMS_URL,
        record_styling=record_styling,
        scan_interval_s=SCAN_S,
        late_threshold_min=LATE_MIN,
        very_late_threshold_min=VERY_LATE_MIN,
        needs_key=True,
        key_url=KEY_URL,
    )


NS = _operator(OP_NS, "NS (Intercity)", "NS", looks_for("IC"))
ARRIVA = _operator(OP_ARRIVA, "Arriva (regional trains: Arriva, RRReis, Blauwnet)", "Arriva", looks_for("ARR"))
KEOLIS = _operator(OP_KEOLIS, "Keolis (regional trains: Blauwnet, RRReis)", "Keolis", looks_for("ARR"))
NETHERLANDS: tuple[Operator, ...] = (NS, ARRIVA, KEOLIS)
