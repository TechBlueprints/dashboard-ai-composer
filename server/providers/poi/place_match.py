"""
Same-place and containment helpers for the POI pipeline.

Two problems seen on the kiosk board (Alder Bend City, 2026-11-17):

* The same building listed twice under two names ("Hale Home Museum Of
  Vermont Quilt Arts" / "Museum of Vermont Quilt Art", "Fenwick Zoo" / "Vermont's Fenwick
  Zoo"). Exact-name dedup can't see it; ``same_place`` does — two POIs a
  few dozen metres apart whose names share most of their significant words.

* Minor features inside a venue that is itself a tile: zoo enclosures
  ("Grizzly Bear", "Amur Leopard"), artworks and playgrounds within a zoo,
  museum or named park. ``is_minor_feature`` / ``venue_radius_m`` decide
  which POIs are venues, which are minor, and how far a venue reaches.

Pure functions, no I/O — shared by configurable.py and family_friendly.py.
"""

import re
from math import radians, sin, cos, sqrt, atan2
from typing import Dict, Iterable, Optional, Set

# Words that say nothing about WHICH place a name refers to.
_STOP_TOKENS = frozenset({
    "the", "of", "and", "at", "in", "a", "an", "for", "to", "on", "by",
    "museum", "park", "center", "centre", "gallery", "garden", "gardens",
    "building", "house", "hall", "site", "area", "place", "inc", "llc",
    "restaurant", "cafe", "coffee", "shop", "store",
})

SAME_PLACE_MAX_M = 75
SAME_PLACE_MIN_JACCARD = 0.5


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres."""
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 6371000 * 2 * atan2(sqrt(a), sqrt(1 - a))


def _stem(token: str) -> str:
    # arts → art, gardens → garden; leave short words and "ss" endings alone.
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def significant_tokens(name: str, extra_stop: Iterable[str] = ()) -> Set[str]:
    """Lower-cased, lightly stemmed words of a name minus generic ones.

    ``extra_stop`` takes the sweep's locality words ("stone", "lake", "city",
    "vermont") so two different places that merely share the town's name
    ("Alder Bend City Library" / "Alder Bend City Hall") don't look alike.
    """
    stop = _STOP_TOKENS | {_stem(t.lower()) for t in extra_stop}
    text = re.sub(r"['’]s\b", "", (name or "").lower())
    out = set()
    for raw in re.findall(r"[a-z0-9]+", text):
        tok = _stem(raw)
        if tok and raw not in stop and tok not in stop:
            out.add(tok)
    return out


def locality_tokens(location_context: Optional[str]) -> Set[str]:
    """Words of "Alder Bend City, Vermont" to treat as non-distinguishing."""
    return set(re.findall(r"[a-z]+", (location_context or "").lower()))


def _coords(poi: Dict):
    lat, lon = poi.get("lat"), poi.get("lon")
    if lat is None or lon is None or poi.get("coords_ai_generated"):
        return None
    try:
        return float(lat), float(lon)
    except (TypeError, ValueError):
        return None


def same_place(a: Dict, b: Dict, extra_stop: Iterable[str] = (),
               max_m: float = SAME_PLACE_MAX_M,
               min_jaccard: float = SAME_PLACE_MIN_JACCARD) -> bool:
    """True when two POIs are almost certainly one place under two names:
    within ``max_m`` of each other AND their significant name words overlap
    by at least ``min_jaccard``. Needs real coordinates on both."""
    ca, cb = _coords(a), _coords(b)
    if ca is None or cb is None:
        return False
    if haversine_m(ca[0], ca[1], cb[0], cb[1]) > max_m:
        return False
    ta = significant_tokens(a.get("name", ""), extra_stop)
    tb = significant_tokens(b.get("name", ""), extra_stop)
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= min_jaccard


def prefer(a: Dict, b: Dict) -> Dict:
    """Which of two same-place POIs to keep: the one carrying an LLM
    description or a source URL, else the longer (more specific) name.
    Ties keep ``a`` (the earlier one)."""
    def score(p):
        curated = bool(p.get("source") == "llm" or p.get("llm_pick")
                       or p.get("llm_source_url") or p.get("source_url"))
        return (curated, len(p.get("name", "")))
    return b if score(b) > score(a) else a


def absorb(kept: Dict, dropped: Dict) -> None:
    """Carry over what the dropped duplicate knew and the kept one lacks."""
    for field in ("reference_photo_url", "reference_photo_source", "source_url",
                  "llm_source_url", "llm_image_url", "website", "wikipedia_tag",
                  "llm_address"):
        if not kept.get(field) and dropped.get(field):
            kept[field] = dropped[field]
    if dropped.get("source") == "llm" and kept.get("source") != "llm":
        kept["llm_pick"] = True
    d_desc = (dropped.get("description") or "").strip()
    if len(d_desc) > len((kept.get("description") or "").strip()):
        kept["description"] = d_desc
        if dropped.get("description_source"):
            kept["description_source"] = dropped["description_source"]


# ---------------------------------------------------------------- containment

# OSM type (amenity/tourism/leisure value) → how far the venue "reaches"
# from its centroid. Zoos and theme parks have large grounds; a museum or a
# city park only swallows what is practically on its doorstep. Without
# polygons this is an approximation — deliberately tighter for venues that
# sit among unrelated downtown features.
_VENUE_RADIUS_M = {
    "zoo": 400, "theme_park": 400, "water_park": 400, "aquarium": 300,
    "park": 250, "garden": 250, "nature_reserve": 250,
    "museum": 150,
}

# Features that are part of a venue rather than destinations themselves.
_MINOR_TYPES = frozenset({"attraction", "artwork", "playground", "enclosure"})


def venue_radius_m(poi: Dict) -> int:
    """Containment radius if this POI is a venue, else 0."""
    if _coords(poi) is None or not poi.get("name"):
        return 0
    return _VENUE_RADIUS_M.get(str(poi.get("osm_type") or "").lower(), 0)


def is_enclosure_tags(tags) -> bool:
    """zoo=enclosure / attraction=animal — a zoo exhibit, never a tile."""
    if isinstance(tags, dict):
        return tags.get("zoo") == "enclosure" or tags.get("attraction") == "animal"
    blob = str(tags or "").lower()
    return "zoo=enclosure" in blob or "attraction=animal" in blob


def is_minor_feature(poi: Dict) -> bool:
    """A structured attraction/artwork/playground/enclosure with no website
    or Wikipedia article of its own, and not an LLM pick."""
    if poi.get("source") == "llm" or poi.get("llm_pick"):
        return False
    if str(poi.get("osm_type") or "").lower() not in _MINOR_TYPES:
        return False
    return not (poi.get("website") or poi.get("wikipedia_tag"))
