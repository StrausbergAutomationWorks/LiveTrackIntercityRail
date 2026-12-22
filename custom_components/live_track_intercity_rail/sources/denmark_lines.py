"""Which Danish line a train or a replacement bus is on, from the stations it calls at. No Home Assistant imports.

DSB VORES TOG (decided 2026-12-21 15:17 and 16:01 CST; Intercity SSOT section 2, Denmark). Its trains have one colour per
TIMETABLE, eight of them (vorestog.dk), and the GTFS does not say which: one route holds 10,224 of its 14,665 trips. A
train is on the timetable whose SIGNATURE stations it calls at, stations on that timetable alone. One that calls at none
(the shared stretches Esbjerg-Varde and Struer-Holstebro-Herning) goes by the hundred of its train number, learnt from
the trains that have a signature (hundreds()). MEASURED against the numbers printed in the eight timetables: 12,844 trips
agree, 3 do not.

A train that runs through two timetables wears each one's colour on its own stretch: Aarhus-Herning-Skjern is red to
Herning and green from there (decided: "should change from red to green at Herning").

DSB'S REPLACEMENT BUSES (decided 15:23: "Replacement buses take the color of the line they replace"). The timetable names them
by a colour of their own (RØD, GRØN, ...), never by what they replace. So: the product whose trains call at the most of the
bus's stations on one run; where products tie, the one that stops most often, Regionaltog before InterCity before
InterCityLyn (replaced_product()). INFERRED: no source says it.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Mapping, Sequence

# Vores Tog's timetables: number -> the stations on it alone.
SIGNATURES: dict[str, tuple[str, ...]] = {
    "50": ("Ribe", "Tønder", "Niebüll", "Skærbæk", "Gredstedbro", "Hviding", "Rejsby", "Bredebro", "Visby", "Døstrup",
           "Süderlügum", "Bramming"),
    "51": ("Skjern", "Tarm", "Ølgod", "Gårde", "Tistrup", "Sig", "Varde Nord", "Borris", "Sønder Felding", "Troldhede",
           "Kibæk"),
    "53": ("Silkeborg", "Skanderborg", "Ry", "Ikast", "Bording", "Laven", "Svejbæk", "Hørning", "Engesvang", "Funder"),
    "54": ("Skive", "Viborg", "Langå", "Bjerringbro", "Rødkærsbro", "Højslev", "Hjerk", "Mønsted", "Stoholm", "Ulstrup",
           "Vinderup", "Sahl"),
    "55": ("Thisted", "Hurup", "Bedsted", "Ydby", "Lyngs", "Hvidbjerg", "Uglev", "Oddesund", "Sjørring", "Snedsted",
           "Hørdum"),
    "61": ("Svendborg", "Ringe", "Kværndrup", "Stenstrup", "Rudme", "Pederstrup", "Årslev", "Højby", "Hjallese",
           "Fruens Bøge", "Odense Sygehus"),
    "84": ("Nørre Nebel", "Oksbøl", "Lunde", "Outrup", "Henne", "Ovtrup", "Børsmose"),
    "90": ("Vejle", "Jelling", "Give", "Brande", "Thyregod", "Bredsten", "Grejsdal", "Kollemorten"),
}
# Where a train passes from one timetable to the other, when it calls there between the two.
CHANGE_AT = "Herning"
# DSB's products by how often they stop, the most first: what breaks a tie.
PRODUCT_ORDER = ("RE", "IC", "ICL", "ECE", "RJ")


def signature(station: str) -> str | None:
    """The one timetable a station is on, or None for a shared one."""
    for line, names in SIGNATURES.items():
        if any(station == n or station.startswith(n + " ") for n in names):
            return line
    return None


def _hundred(number: Any) -> int | None:
    s = str(number or "")
    return int(s) // 100 if s.isdigit() else None


def hundreds(trips: Iterable[tuple[str, Sequence[str]]]) -> dict[int, str]:
    """{hundred of the train number: the timetable most of its trains are on}, from the (number, stations) of every trip
    that is on one timetable."""
    seen: dict[int, Counter] = {}
    for number, stations in trips:
        lines = {s for s in map(signature, stations) if s}
        h = _hundred(number)
        if len(lines) == 1 and h is not None:
            seen.setdefault(h, Counter()).update(lines)
    return {h: c.most_common(1)[0][0] for h, c in seen.items()}


def timetables(stations: Sequence[str], number: Any, learnt: Mapping[int, str]) -> list[str | None]:
    """For each stretch of a train's run (station i to i+1), its timetable's number, or None when nothing says."""
    legs = max(0, len(stations) - 1)
    marks = [(i, s) for i, s in ((i, signature(n)) for i, n in enumerate(stations)) if s]
    if not marks:
        return [learnt.get(_hundred(number))] * legs
    out: list[str | None] = [marks[0][1]] * legs
    for (i, a), (k, b) in zip(marks, marks[1:]):
        if a == b:
            continue
        # From the change station when the train calls there between the two, else from the last station of the first.
        between = [m for m in range(i, k + 1) if stations[m] == CHANGE_AT]
        at = between[0] if between else i
        out[at:] = [b] * (legs - at)
    return out


def replaced_product(stations: Sequence[str], trains: Mapping[str, Sequence[frozenset]]) -> str | None:
    """The product a bus stands in for: `trains` is {product: the stations of each of its runs}. None when no train calls
    at two of the bus's stations."""
    mine = frozenset(stations)
    best, score = None, 1
    for product in sorted(trains, key=lambda p: PRODUCT_ORDER.index(p) if p in PRODUCT_ORDER else len(PRODUCT_ORDER)):
        n = max((len(mine & run) for run in trains[product]), default=0)
        if n > score:
            best, score = product, n
    return best
