"""
Lodging / "where am I parked" lookup.

Reverse geocoding answers "what administrative boundary is this point in?"
That's the wrong question when you want to label *where the RV is parked*.
A point on a state highway 200 ft from a lake resort reverse-geocodes to
"SR 12, Example County" — geographically correct, but useless as a
welcome-slide headline.

This module asks a different question: of all the *named* OSM features within
~500m of the GPS, which one best describes "where you are staying / sleeping"?
We pull candidates from Overpass and let a small LLM classify them.

Result types we want to pick (in rough priority order):
  - tourism=hotel/motel/resort/chalet/guest_house/hostel/alpine_hut
  - tourism=camp_site/caravan_site
  - tourism=apartment
  - leisure=resort/marina
  - place=neighbourhood/suburb/quarter/hamlet/village
  - landuse=residential (named subdivisions)
  - building=house/residential/cabin/dormitory (when named)

Result types we want to reject:
  - highway=* (you're parked NEAR a road, not "at" the road)
  - amenity=restaurant/cafe/fast_food/bar/pub/fuel (incidental)
  - shop=*, office=*, healthcare=* (likewise)
  - boundary=administrative at county/state level (too coarse)

The LLM's job is exactly this kind of "pick the right one from this list"
classification — small task, well-suited to a local model.

Logging:
  All log lines are tagged [lodging] so `journalctl | grep '\\[lodging\\]'`
  gives a clean trace of each call: cache check, Overpass query (with timing
  and candidate list), LLM call (with timing), final result, cache write.
"""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.request
from typing import Optional, Dict, List

from .. import overpass

#: Whether it needs a model (providers/inference.py)
INFERENCE = {
    "level": "required",
    "why": (
        "It picks the campground or hotel the box is at from the named places close "
        "by. That is a judgement, and it gives no answer without a model."
    ),
}


def _log(msg: str) -> None:
    """Tagged, flushed stdout log line. (Provider files can't import
    dashboard_server.log without a circular import, so we inline it.)"""
    print(f"[lodging] {msg}", flush=True)


# Tag patterns that *might* be where you're parked. Cast a wide net here;
# the LLM is responsible for picking the best one (and rejecting if none fit).
_LODGING_TAG_QUERIES = [
    # Lodging proper
    '"tourism"~"hotel|motel|resort|chalet|guest_house|hostel|alpine_hut|apartment|wilderness_hut"',
    '"tourism"~"camp_site|caravan_site|camp_pitch"',
    # Resorts / large named recreation areas
    '"leisure"~"resort|marina|nature_reserve|park"',
    # Named admin/locality areas (a neighbourhood, a village, a town)
    '"place"~"neighbourhood|suburb|quarter|hamlet|village|locality|town|city"',
    # Named residential subdivisions
    '"landuse"~"residential|recreation_ground"',
    # Named buildings that are plausible "places you stay"
    '"building"~"house|residential|cabin|dormitory|hotel|bungalow|farm"',
]

# Module-level cache. Key is (lat_round, lon_round) at 3 decimals (~100m).
# Value is (name_or_None, expires_at_epoch).
#
# We TTL-cache "no result" / None so transient failures (Overpass timeout,
# LLM hiccup, brief network drop) don't poison the cache and leave the slide
# stuck on the fallback for hours. Positive results are cached for a long
# time since the OSM data at a given GPS doesn't change frequently.
_cache: Dict[tuple, tuple] = {}
_cache_lock = threading.Lock()

_HIT_TTL_SECONDS = 24 * 60 * 60     # 1 day for successful name lookups
_MISS_TTL_SECONDS = 5 * 60          # 5 min for None — transient failures retry

# Rate-limit Overpass: only one request at a time, and not faster than once every
# 2 seconds, to stay well clear of Overpass's per-IP soft caps.
_overpass_lock = threading.Lock()
_last_overpass_call = 0.0
_OVERPASS_MIN_INTERVAL = 2.0


def _haversine_meters(lat1, lon1, lat2, lon2) -> float:
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def _fetch_candidates(lat: float, lon: float, radius_m: int = 500) -> List[Dict]:
    """Overpass query for named features within radius_m of the GPS.

    Returns a deduped list of dicts: {name, type_tag, distance_m, tags}.
    """
    global _last_overpass_call

    with _overpass_lock:
        elapsed = time.time() - _last_overpass_call
        if elapsed < _OVERPASS_MIN_INTERVAL:
            wait = _OVERPASS_MIN_INTERVAL - elapsed
            _log(f"overpass: rate-limit sleep {wait:.1f}s")
            time.sleep(wait)

        # Require [name] on every selector. We only care about *named* features —
        # a place to label like "Example House" or "Example Lake Resort". Unnamed
        # houses, parks, hamlets etc. can't help us. The `[name]` filter is
        # critical in dense neighborhoods: without it, `building=house` matches
        # every single house, blows through the result cap, and the one named
        # house gets cut off the response.
        tag_queries = []
        for tag in _LODGING_TAG_QUERIES:
            tag_queries.append(f"node[{tag}][name](around:{radius_m},{lat},{lon});")
            tag_queries.append(f"way[{tag}][name](around:{radius_m},{lat},{lon});")
            tag_queries.append(f"relation[{tag}][name](around:{radius_m},{lat},{lon});")

        # Bump cap to 500 too — defense in depth, in case a future neighborhood
        # has hundreds of legitimately named features.
        query = f"""
        [out:json][timeout:30];
        (
          {chr(10).join(tag_queries)}
        );
        out center tags 500;
        """

        t0 = time.time()
        try:
            req = urllib.request.Request(
                overpass.OVERPASS_ENDPOINTS[0],
                data=query.encode("utf-8"),
                method="POST",
            )
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
            req.add_header("User-Agent", "AirstreamDashboard/1.0 (lodging lookup)")
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode())
            _last_overpass_call = time.time()
            elapsed = time.time() - t0
            _log(f"overpass: HTTP 200 in {elapsed:.1f}s "
                 f"(radius={radius_m}m, {len(data.get('elements', []))} raw elements)")
        except Exception as e:
            elapsed = time.time() - t0
            _log(f"overpass: FAILED in {elapsed:.1f}s — {type(e).__name__}: {e}")
            return []

    seen = set()
    candidates: List[Dict] = []
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        name = tags.get("name") or tags.get("official_name") or tags.get("alt_name")
        if not name:
            continue
        key = (name.strip().lower(), tags.get("tourism") or tags.get("leisure") or tags.get("place") or tags.get("landuse") or tags.get("building"))
        if key in seen:
            continue
        seen.add(key)

        if el.get("type") == "node":
            el_lat = el.get("lat")
            el_lon = el.get("lon")
        else:
            center = el.get("center") or {}
            el_lat = center.get("lat")
            el_lon = center.get("lon")
        if el_lat is None or el_lon is None:
            continue

        # Pick the most descriptive type tag for the prompt
        type_tag = (
            ("tourism", tags.get("tourism"))
            if tags.get("tourism")
            else ("leisure", tags.get("leisure"))
            if tags.get("leisure")
            else ("place", tags.get("place"))
            if tags.get("place")
            else ("landuse", tags.get("landuse"))
            if tags.get("landuse")
            else ("building", tags.get("building"))
            if tags.get("building")
            else ("type", "unknown")
        )

        candidates.append({
            "name": name.strip(),
            "type_tag": f"{type_tag[0]}={type_tag[1]}",
            "distance_m": int(_haversine_meters(lat, lon, el_lat, el_lon)),
            "lat": el_lat,
            "lon": el_lon,
        })

    # Sort by distance ascending — LLM sees nearest first
    candidates.sort(key=lambda c: c["distance_m"])
    return candidates


def _heuristic_pick(candidates: List[Dict]) -> Optional[str]:
    """Pick the most plausible "place to stay" by tag priority + distance.

    Used when no LLM is configured, the LLM call fails, or the LLM returns
    nothing usable. Tourism beats leisure beats place beats landuse beats
    building; ties broken by distance ascending.
    """
    if not candidates:
        return None
    priority = {"tourism": 0, "leisure": 1, "place": 2, "landuse": 3, "building": 4}
    scored = sorted(
        candidates,
        key=lambda c: (priority.get(c["type_tag"].split("=")[0], 9), c["distance_m"]),
    )
    pick = scored[0]
    _log(f"heuristic pick: {pick['name']!r} ({pick['type_tag']}, {pick['distance_m']}m)")
    return pick["name"]


def _ask_llm(llm, lat: float, lon: float, candidates: List[Dict]) -> Optional[str]:
    """Ask the LLM to pick the best candidate; fall back to heuristic on failure.

    Uses whatever model the LLM provider is configured with — no override here,
    so the dashboard.conf [llm] / [poi-ai] model choice covers this too.
    """
    if not candidates:
        return None
    if llm is None:
        _log("no LLM configured; using heuristic pick")
        return _heuristic_pick(candidates)

    candidate_lines = "\n".join(
        f"{i+1}. {c['name']} ({c['type_tag']}, {c['distance_m']}m away)"
        for i, c in enumerate(candidates)
    )
    prompt = f"""You are labelling where an RV is currently parked.

GPS position: {lat:.5f}, {lon:.5f}

Nearby named OpenStreetMap features within 500m, sorted by distance:
{candidate_lines}

Pick exactly ONE of these features as the label for "where the RV is parked tonight".
Prefer the kind of place a person would say they are *staying* or *sleeping at* or *living at*:
  - hotels, motels, resorts, lodges, chalets, hostels, guest houses
  - campgrounds, RV parks, caravan sites
  - houses, residential subdivisions, named cabins
  - named neighbourhoods, suburbs, hamlets, villages
Reject features that are merely nearby coincidences:
  - roads, highways
  - restaurants, cafes, bars, fuel stations, shops
  - generic parks unless that IS the destination (e.g. a state/national park campground)
If NONE of the candidates is a plausible "place to stay", return null.

Reply with ONLY a JSON object, no prose:
{{"name": "<exact name from list>", "reason": "<short>"}}
or
{{"name": null, "reason": "<short>"}}
"""

    t0 = time.time()
    try:
        result = llm.complete_json(prompt, timeout=15)
    except Exception as e:
        elapsed = time.time() - t0
        _log(f"LLM call FAILED in {elapsed:.1f}s — {type(e).__name__}: {e}; using heuristic")
        return _heuristic_pick(candidates)
    elapsed = time.time() - t0

    if not isinstance(result, dict):
        _log(f"LLM returned non-dict {result!r} in {elapsed:.1f}s; using heuristic")
        return _heuristic_pick(candidates)
    name = result.get("name")
    reason = result.get("reason", "")
    if not name:
        # LLM explicitly said no candidate fits — respect that and return None
        # (caller falls through to reverse_geocode).
        _log(f"LLM picked nothing in {elapsed:.1f}s (reason: {reason!r}); returning None")
        return None

    # Hallucination guard: LLM must have picked a name that was actually in
    # the candidate list.
    valid_names = {c["name"].lower() for c in candidates}
    if name.strip().lower() not in valid_names:
        _log(f"LLM returned non-candidate name {name!r} in {elapsed:.1f}s; using heuristic")
        return _heuristic_pick(candidates)
    _log(f"LLM pick: {name!r} in {elapsed:.1f}s (reason: {reason!r})")
    return name.strip()


def _cache_get(cache_key) -> tuple:
    """Return (hit_flag, value). Expired entries are treated as misses."""
    with _cache_lock:
        entry = _cache.get(cache_key)
        if entry is None:
            return False, None
        value, expires_at = entry
        if time.time() >= expires_at:
            # Don't bother deleting; the next write will overwrite.
            age = time.time() - (expires_at - (_HIT_TTL_SECONDS if value else _MISS_TTL_SECONDS))
            _log(f"cache EXPIRED key={cache_key} (was={value!r}, age={age:.0f}s)")
            return False, None
        ttl_left = expires_at - time.time()
        kind = "pos" if value else "neg"
        _log(f"cache HIT ({kind}) key={cache_key} → {value!r} (TTL left {ttl_left:.0f}s)")
        return True, value


def _cache_put(cache_key, value):
    """Store value with TTL. Negative results expire fast; positive ones slow."""
    ttl = _HIT_TTL_SECONDS if value else _MISS_TTL_SECONDS
    with _cache_lock:
        _cache[cache_key] = (value, time.time() + ttl)
    kind = "pos" if value else "neg"
    _log(f"cache PUT ({kind}) key={cache_key} → {value!r} (TTL {ttl}s)")


def find_lodging(
    lat: float,
    lon: float,
    llm=None,
    radius_m: int = 500,
) -> Optional[str]:
    """Return the best name for "where the RV is parked", or None.

    Cached by lat/lon rounded to 3 decimals (~100m). Move farther than that
    and a fresh lookup happens. Negative results (None) are cached briefly
    (_MISS_TTL_SECONDS) so transient Overpass/LLM failures self-heal instead
    of pinning the welcome slide to the reverse-geocode fallback for hours.
    """
    cache_key = (round(lat, 3), round(lon, 3))
    t0 = time.time()
    _log(f"find_lodging lat={lat:.5f},lon={lon:.5f} (key={cache_key})")
    hit, cached = _cache_get(cache_key)
    if hit:
        return cached

    candidates = _fetch_candidates(lat, lon, radius_m=radius_m)
    if not candidates:
        _log(f"no candidates within {radius_m}m; returning None "
             f"(total {time.time()-t0:.1f}s)")
        _cache_put(cache_key, None)
        return None

    _log(f"{len(candidates)} candidates within {radius_m}m: " +
         ", ".join(f"{c['name']!r}({c['type_tag']},{c['distance_m']}m)"
                   for c in candidates[:8]) +
         ("..." if len(candidates) > 8 else ""))

    result = _ask_llm(llm, lat, lon, candidates)
    _cache_put(cache_key, result)
    _log(f"find_lodging → {result!r} (total {time.time()-t0:.1f}s)")
    return result


def clear_cache():
    """Force a re-lookup on next call. Used after deploys / config changes."""
    with _cache_lock:
        n = len(_cache)
        _cache.clear()
    _log(f"cache CLEARED ({n} entries dropped)")
