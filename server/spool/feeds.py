"""
Feed definitions — what gets spooled, how it's fetched, and when it refreshes.

This is where the fetch bodies that used to live inline in dashboard_server.py
(fetch_and_update_activities, fetch_photos, the nearby-place lookup, ...) now
live. Each feed is a FeedSpec: a fetch function returning the data payload the
API serves, plus a RefreshPolicy deciding when the spool copy is stale.

Policies default to the values below but every one is config-overridable:

    [spool]
    activities = time=1h, distance=1mi, motion=stopped, daily=true
    weather = time=10m, distance=5mi
    ...

Trigger semantics (scheduler.trigger):
    - motion stopped        -> plain trigger: policy still applies (rate limit)
    - significant move      -> forced: regenerate regardless of policy
    - manual /api/refresh   -> forced
    - first GPS fix         -> plain trigger: a same-day envelope from within
                               the distance threshold is served as-is (this is
                               the old "load from disk cache on startup" path)
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from providers.inference import (PROCEDURAL, RECOMMENDED, REQUIRED,
                                 fault as _inference_fault, label as _needs)
from providers.itinerary import get_itinerary
from providers.layout import catalog as _catalog
from providers.public_web import open_public

from . import worked_out
from .policy import RefreshPolicy
from .store import SpoolStore


@dataclass
class FeedSpec:
    """One spooled feed."""
    name: str
    fetch: Callable[[], Any]          # returns data payload, (data, source)
                                      # tuple, or None on failure/skip
    policy: RefreshPolicy
    persist: bool = True              # False: memory-only (gps/motion)
    network_gate: str = ""            # "internet": require general internet;
                                      # "llm": require the LLM endpoint
    serialize_group: Optional[str] = None  # feeds sharing a group never run
                                           # concurrently (location sweep)
    failure_backoff: Optional[int] = None  # seconds before retrying after a
                                           # None/raise; None = scheduler
                                           # default (60s)
    inference: Optional[Dict[str, str]] = None  # whether it needs a model:
                                                # FEED_INFERENCE below
    quiet: bool = False               # its data is new at every reading (it
                                      # counts minutes): not a line in the log
                                      # each time


class NothingFound(Exception):
    """Raised by a fetch that looked and found nothing. What the feed had stays, and
    it is asked again after `again_in` seconds, not every minute as after a failure:
    a search is long, and a service that refuses us is not to be pressed. A refresh
    by hand, or a move, asks at once."""

    def __init__(self, what: str, again_in: int):
        super().__init__(what)
        self.again_in = again_in


#: Whether each of this tree's feeds needs a model (providers/inference.py).
#: build_feeds refuses to register a feed that is not here and brings no label
#: of its own. "layout" stands for every layout.<form factor> feed.
FEED_INFERENCE: Dict[str, Dict[str, str]] = {
    "gps": _needs(PROCEDURAL,
                  "The position is passed on as the location source gives it."),
    "motion": _needs(PROCEDURAL,
                     "Moving or stopped follows from positions over time and limits set once."),
    "itinerary": _needs(PROCEDURAL,
                        "It is read from the trip file, and what is today or next follows from the clock."),
    "peplink": _needs(PROCEDURAL,
                      "The router's own readings, passed on as they are."),
    "tv-input": _needs(PROCEDURAL,
                       "Which input the TV is on is what the TV reports."),
    "tv-cast": _needs(PROCEDURAL,
                      "The TVs and what each is showing are what they report."),
    "victron": _needs(PROCEDURAL,
                      "The power system's own readings, passed on as they are."),
    "weather": _needs(PROCEDURAL,
                      "The forecast for the position, as the weather source gives it."),
    "nearby-place": _needs(RECOMMENDED,
                           "The map gives the neighbourhood and town by itself. A model picks the "
                           "campground or hotel the box is at from the named places close by; "
                           "without one the name is the map's."),
    "activities": _needs(RECOMMENDED,
                         "The map and the encyclopedia list places nearby with no model. One finds "
                         "places they miss, drops what does not suit, and words each place; "
                         "without it the list is shorter and plainer."),
    "area-photos": _needs(PROCEDURAL,
                          "The photos are listed from the library and named from the map. Finding "
                          "them leans on the library's own picture search."),
    "photos": _needs(PROCEDURAL,
                     "Photos are searched for by the place's name and position."),
    "airstream-photos": _needs(PROCEDURAL,
                               "It passes on what its photo sources find. A source may need a "
                               "model of its own: see that provider's label."),
    "canvas": _needs(PROCEDURAL,
                     "Courses, grades and assignments as the school's system gives them."),
    "school-calendar": _needs(PROCEDURAL,
                              "The district's calendar entries, passed on as they are."),
    "llm-status": _needs(PROCEDURAL,
                         "It says whether the model answers, and needs none to say so."),
    "alerts": _needs(PROCEDURAL,
                     "Each alert follows from a reading and a limit set once, in fixed words."),
    "layout": _needs(RECOMMENDED,
                     "A hand-written layout shows as written. With a model the panes are chosen "
                     "from the catalogue for what is happening now."),
}


@dataclass
class FeedContext:
    """Everything feed fetchers need from the host process."""
    providers: Any                    # ProviderFactory
    config: Any                       # ConfigProvider
    secrets: Any                      # SecretsProvider
    store: SpoolStore
    log: Callable[[str], None]
    get_gps: Callable[[], Dict]       # motion_manager.get_gps_dict
    get_motion: Callable[[], Dict]    # motion_manager.get_motion_dict
    get_anchor: Callable[[], Dict]    # motion_manager.get_anchor_dict

    # Manual location overrides (from secrets/config)
    manual_location_name: str = ""
    manual_location_sub: str = ""

    # Set by build_feeds
    _last_known_location_name: str = field(default="", repr=False)

    # ------------------------------------------------------------- helpers

    def anchor_latlon(self):
        anchor = self.get_anchor() or {}
        return anchor.get("latitude"), anchor.get("longitude")

    def get_location_for_predicates(self):
        """Location callback for distance predicates (current anchor)."""
        return self.anchor_latlon()

    def get_motion_for_predicates(self):
        """Motion callback for motion gates."""
        motion = self.get_motion() or {}
        return {
            "is_moving": motion.get("is_moving", False),
            "speed_mps": motion.get("speed_mph", 0) / 2.23694,
        }

    def policy(self, feed_name: str, default_spec: str) -> RefreshPolicy:
        """Build a policy from config ([spool] section) or the default."""
        key = f"spool.{feed_name.replace('-', '_')}"
        spec = self.config.get(key, default_spec)

        def build(text):
            return RefreshPolicy(
                text,
                get_location=self.get_location_for_predicates,
                get_motion_state=self.get_motion_for_predicates,
            )
        try:
            return build(spec)
        except ValueError as e:
            self.log(f"[spool] {key} = {spec!r} is not understood ({e}); "
                     f"using {default_spec!r}")
            return build(default_spec)

    # Probe results are cached briefly: the scheduler consults these gates from
    # its tick loop and per-fetch, and a dead endpoint costs a full timeout per
    # uncached probe.
    _gate_cache: Dict[str, Any] = field(default_factory=dict, repr=False)
    GATE_CACHE_SECONDS = 60

    def _probe(self, kind: str, probe_urls, timeout: int) -> bool:
        """HEAD-probe the first reachable URL, with a shared TTL cache.
        ANY HTTP response means the host answered; only connection/timeout
        errors count as "not ready"."""
        cached = self._gate_cache.get(kind)
        if cached and time.time() < cached[0]:
            return cached[1]
        ready = False
        for probe_url in probe_urls:
            try:
                urllib.request.urlopen(
                    urllib.request.Request(probe_url, method="HEAD"),
                    timeout=timeout)
                ready = True
                break
            except urllib.error.HTTPError:
                ready = True  # server responded with a status -> reachable
                break
            except Exception as e:
                self.log(f"network gate: {kind} probe {probe_url} unreachable "
                         f"({type(e).__name__}: {e})")
        self._gate_cache[kind] = (time.time() + self.GATE_CACHE_SECONDS, ready)
        return ready

    def llm_status(self, timeout: int = 5) -> Dict[str, str]:
        """State of the LLM path: {"state": "ok" | "unreachable" |
        "model-offline", "detail": ...}. Cached like the other gates.

        Two failure layers. "unreachable": the Open WebUI host does not
        answer (VPN down). "model-offline": Open WebUI answers but the
        backend serving the model is gone — its model list then lacks the
        base model behind our alias and every chat call fails fast with HTTP
        400 "Server Connection Error" / "Model not found". A bare HEAD probe
        passes in that state, so the model list is checked too.
        """
        cached = self._gate_cache.get("llm-status")
        if cached and time.time() < cached[0]:
            return cached[1]
        endpoint = self.secrets.get("openwebui.endpoint")
        parsed = urllib.parse.urlparse(endpoint or "")
        base = f"{parsed.scheme}://{parsed.netloc}"
        if not endpoint:
            # No OpenWebUI server is named, so there is none to find down
            status = {"state": "ok", "detail": ""}
        elif not self._probe("llm", [base + "/"], timeout):
            status = {"state": "unreachable",
                      "detail": "AI server unreachable"}
        else:
            status = self._llm_model_status(base, timeout)
        self._gate_cache["llm-status"] = (
            time.time() + self.GATE_CACHE_SECONDS, status)
        return status

    def _llm_model_status(self, base: str, timeout: int) -> Dict[str, str]:
        """Check that the model behind our alias is actually being served.
        Any doubt (no token, no model configured, unexpected payload) reads
        as ok: this must never invent an outage."""
        ok = {"state": "ok", "detail": ""}
        token = self.secrets.get("openwebui.token")
        spec = self.config.get("llm.providers", "") if self.config else ""
        m = re.search(r"model:\s*([^,)\s]+)", spec or "")
        if not token or not m:
            return ok
        alias = m.group(1)
        try:
            req = urllib.request.Request(
                base + "/api/models",
                headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode())
        except Exception as e:
            self.log(f"network gate: model list check failed "
                     f"({type(e).__name__}: {e})")
            return ok
        items = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(items, list) or not items:
            return ok
        by_id = {i.get("id"): i for i in items if isinstance(i, dict)}
        entry = by_id.get(alias)
        if entry is None:
            return {"state": "model-offline",
                    "detail": f"AI model {alias} offline"}
        info = entry.get("info") or {}
        base_model = info.get("base_model_id") or entry.get("base_model_id")
        if base_model and base_model not in by_id:
            self.log(f"network gate: {alias} base model {base_model} is not "
                     f"being served")
            return {"state": "model-offline",
                    "detail": f"AI model offline ({base_model})"}
        return ok

    def llm_ready(self, timeout: int = 5) -> bool:
        """Can the LLM answer? Gates LLM-only feeds and decides whether a
        location sweep runs enriched or degraded.

        In a moving RV the home VPN drops in and out independently of general
        internet; a refresh with no path to the LLM burns 60-120s of timeouts
        per call without this check.
        """
        return self.llm_status(timeout)["state"] == "ok"

    def internet_ready(self, timeout: int = 5) -> bool:
        """Is general internet reachable? Gates the location sweep — the OSM /
        geocoding / photo providers only need internet, not the home LLM box,
        so a sweep must not stay blocked just because the VPN is down."""
        probe = self.config.get("network.probe_url", "") if self.config else ""
        probes = ([probe] if probe else
                  ["http://connectivitycheck.gstatic.com/generate_204",
                   "https://nominatim.openstreetmap.org/status"])
        return self._probe("internet", probes, timeout)

    def reverse_geocode(self, lat, lon) -> str:
        """Location name via geocoding chain, with manual override and
        last-known-good fallback (beats "Your Location" in LLM prompts)."""
        if self.manual_location_name:
            return self.manual_location_name
        try:
            geocoding = self.providers.geocoding()
            if geocoding:
                result = geocoding.reverse_geocode(lat, lon)
                if result:
                    self._last_known_location_name = result
                    return result
        except Exception as e:
            self.log(f"Geocode error: {e}")
        return self._last_known_location_name or "Your Location"

    def moving_too_fast(self, max_speed_ms: float = 3.0) -> bool:
        """Old MAX_SPEED_FOR_UPDATE gate: no location refreshes above ~7 mph."""
        gps = self.get_gps() or {}
        speed = gps.get("speed") or 0
        return speed > max_speed_ms


# =============================================================================
# Location-sweep feeds (activities, photos, nearby-place)
# =============================================================================

def _haversine_miles(lat1, lon1, lat2, lon2):
    import math
    if None in (lat1, lon1, lat2, lon2):
        return float("inf")
    R = 3959
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = (math.sin(dlat / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2)
    return 2 * R * math.asin(math.sqrt(a))


def _anchor_moved_since(ctx: FeedContext, lat, lon) -> Optional[float]:
    """Miles the anchor has moved away from the (lat, lon) a sweep started
    on, or None if it hasn't moved past the significant-move threshold.

    A sweep (and its minutes-long photo-enrichment thread) captures the
    anchor at start. If the anchor re-homes meanwhile — the fallback-fix
    flip-flop, or a real drive — a late write from the old sweep would
    overwrite the newer sweep's data with a stale location."""
    cur_lat, cur_lon = ctx.anchor_latlon()
    if cur_lat is None or cur_lon is None:
        return None
    threshold = ctx.config.get_float("thresholds.significant_move_miles", 1.0)
    moved = _haversine_miles(cur_lat, cur_lon, lat, lon)
    return moved if moved >= threshold else None


def _fetch_activities_data(ctx: FeedContext, lat, lon, on_batch=None):
    """Run the POI pipeline. Returns {location_name, location_sub, activities}."""
    location_name = ctx.reverse_geocode(lat, lon) or ctx.manual_location_name or "Unknown"
    max_radius = ctx.config.get_int("thresholds.max_osm_radius", 40)
    ctx.log(f"=== Fetching activities for {location_name} (within {max_radius} miles) ===")

    poi_provider = ctx.providers.poi()
    if not poi_provider:
        ctx.log("No POI provider configured")
        return None

    if hasattr(poi_provider, "set_location_context"):
        poi_provider.set_location_context(location_name)

    all_activities = []
    if hasattr(poi_provider, "search_all_categories"):
        category_results = poi_provider.search_all_categories(
            lat, lon,
            radius_meters=int(max_radius * 1609.34),
            limit_per_category=10,
        )
        for category, pois in category_results.items():
            ctx.log(f"--- Category {category}: {len(pois)} POIs ---")
            for poi in pois:
                poi["category"] = category
            all_activities.extend(pois)
    else:
        categories = (poi_provider.get_categories()
                      if hasattr(poi_provider, "get_categories")
                      else {"restaurant": {}, "outdoor": {}, "museum": {},
                            "kids": {}, "unique": {}})
        for category in categories:
            pois = poi_provider.search(
                lat, lon, category,
                radius_meters=int(max_radius * 1609.34), limit=10)
            for poi in pois or []:
                poi["category"] = category
            all_activities.extend(pois or [])

    if not all_activities:
        ctx.log("No activities found across all categories")
        return None

    activities = []
    for poi in all_activities:
        activity = {
            "name": poi.get("name", ""),
            "category": poi.get("category", "unique"),
            "lat": poi.get("lat"),
            "lon": poi.get("lon"),
            "distance": poi.get("distance", ""),
            "drive_time": poi.get("drive_time") or poi.get("drive_time_minutes"),
            "driving_distance": (poi.get("driving_distance")
                                 or poi.get("drive_distance_meters")),
            "description": poi.get("description", ""),
            "type": poi.get("source", "unknown"),
        }
        for key in ("stars", "review_count", "price_level", "yelp_id",
                    "yelp_image_url", "address", "description_source",
                    "source_url", "reference_photo_url", "reference_photo_source",
                    "llm_image_url"):
            if key in poi:
                activity[key] = poi[key]
        activities.append(activity)

    ctx.log(f"=== POI pipeline complete: {len(activities)} activities ===")
    if on_batch:
        on_batch(activities)
    return {
        "location_name": location_name,
        "location_sub": ctx.manual_location_sub,
        "activities": activities,
    }


def _filter_by_distance(ctx: FeedContext, activities, lat, lon):
    max_distance = ctx.config.get_float("thresholds.max_activity_distance", 15.0)
    kept = [a for a in activities
            if _haversine_miles(lat, lon, a.get("lat"), a.get("lon")) <= max_distance
            or a.get("lat") is None]
    if len(kept) < len(activities):
        ctx.log(f"Filtered {len(activities) - len(kept)} activities "
                f"beyond {max_distance} miles")
    return kept


def _interleave(primary, secondary, ratio=1):
    """Weave `secondary` items into `primary` roughly every `ratio` primaries.

    ratio=1 → alternate one-for-one (primary, secondary, primary, ...). When one
    list runs out the remainder of the other is appended. Order is preserved.
    """
    if not secondary:
        return list(primary)
    p, s = list(primary), list(secondary)
    out = []
    pi = si = 0
    while pi < len(p) or si < len(s):
        for _ in range(max(1, ratio)):
            if pi < len(p):
                out.append(p[pi])
                pi += 1
        if si < len(s):
            out.append(s[si])
            si += 1
    return out


def _immich_pool(ctx: FeedContext, lat, lon):
    """(provider, candidate_pool, state) for personal photos near (lat, lon), or
    (None, [], None) when disabled/unconfigured. The pool is the full set of
    geotagged personal photos within the search radius — shared by the
    POI-photo matcher and the memory tiles so a photo is used only once."""
    if not ctx.config.get_bool("poi.enable_photo_poi", False):
        return None, [], None

    from providers.registry import instantiate_provider
    provider = instantiate_provider("poi", "immich", ctx.secrets, ctx.config)
    if not provider or not getattr(provider, "configured", False):
        return None, [], None

    max_radius = ctx.config.get_int("thresholds.max_osm_radius", 40)
    # Immich CLIP search ranks globally; scope it to the current state (Immich's
    # own reverse-geocoded value) so local photos actually surface. Geocode the
    # real anchor directly rather than ctx.reverse_geocode(), which honours a
    # manual friendly-name override that wouldn't match Immich's state field.
    state = None
    try:
        geocoder = ctx.providers.geocoding()
        loc = geocoder.reverse_geocode(lat, lon) if geocoder else None
        if loc:
            state = (loc.rsplit(",", 1)[-1] if "," in loc else loc).strip() or None
    except Exception as e:
        ctx.log(f"Immich state scope skipped: {e}")

    try:
        pool = provider.candidates(lat, lon,
                                   radius_meters=int(max_radius * 1609.34), state=state)
    except Exception as e:
        ctx.log(f"Immich candidates failed: {e}")
        return provider, [], state
    return provider, pool, state


# How far (feet) a personal photo can be from a POI and still count as "a photo
# of this place" — by category, because the category implies the size. Point-like
# places stay tight; large outdoor areas are generous, since OSM stores one node
# at the centroid but you shot the photo somewhere inside the park. Override any
# with poi.memory_photo_match_feet.<category>; poi.memory_photo_match_feet=0 off.
CATEGORY_MATCH_FEET = {
    "restaurant": 500,
    "unique": 600,
    "museum": 1200,   # spans galleries (small) to zoos/aquariums (big)
    "kids": 1200,     # playgrounds (small) to theme/water parks (big)
    "outdoor": 2500,  # parks, trailheads, natural areas
}
DEFAULT_MATCH_FEET = 800


def _match_feet_for(ctx: FeedContext, category, global_feet):
    """Match radius (feet) for a POI category: per-category config override, then
    the built-in category default, then the global fallback."""
    override = ctx.config.get_int(f"poi.memory_photo_match_feet.{category}", -1)
    if override >= 0:
        return override
    if category in CATEGORY_MATCH_FEET:
        return CATEGORY_MATCH_FEET[category]
    return global_feet if global_feet > 0 else DEFAULT_MATCH_FEET


def _attach_memory_photos(ctx: FeedContext, activities, pool, used_ids):
    """Use a personal photo as a POI's photo when one was taken at/near it.

    For each standard POI, if the nearest unused pool photo is within the POI
    category's match radius, set it as the POI's photo (personal wins over the
    flickr/wikimedia/reference chain, since photo_url is set before the
    photo-fetch pass runs) and reserve it so it isn't also shown as its own tile.
    Where the pool says who is in a photo (immich.people_ratio), the nearest one
    with people in it goes before a nearer one without.
    """
    global_feet = ctx.config.get_int("poi.memory_photo_match_feet", -1)
    if global_feet == 0 or not pool:   # explicitly disabled, or nothing to match
        return
    matched = 0
    for act in activities:
        alat, alon = act.get("lat"), act.get("lon")
        if alat is None or alon is None:
            continue
        match_mi = _match_feet_for(ctx, act.get("category"), global_feet) / 5280.0
        if match_mi <= 0:
            continue
        best, best_rank = None, None
        for c in pool:
            if c.get("asset_id") in used_ids:
                continue
            d = _haversine_miles(alat, alon, c.get("lat"), c.get("lon"))
            rank = (not c.get("has_people"), d)
            if d <= match_mi and (best is None or rank <= best_rank):
                best, best_rank = c, rank
        if best is not None:
            act["photo_url"] = best["photo_url"]
            act["photo_source"] = best.get("photo_source") or "memory"
            act["memory_photo"] = True
            act["memory_asset_id"] = best.get("asset_id")
            if best.get("video_url"):
                act["video_url"] = best["video_url"]
            used_ids.add(best.get("asset_id"))
            matched += 1
    if matched:
        ctx.log(f"Attached personal photos to {matched} POIs (category-aware radius)")


def _prefer_family_photos(ctx: FeedContext, provider, activities):
    """Order standard POIs so the ones we have family photos of come first.

    A POI that got a personal photo in ``_attach_memory_photos`` is a place
    we've actually been. Immich's face recognition tells which of those
    photos have the family in them (``immich.family_match``); those POIs lead, then POIs
    with any personal photo, then the rest — each group keeping its existing
    (relevance) order. Sets ``family_photo`` on the POIs it could check.
    ``poi.family_photos_first = false`` turns the reordering off.
    """
    if not activities or not ctx.config.get_bool("poi.family_photos_first", True):
        return list(activities)
    with_photo = [a for a in activities if a.get("memory_photo")]
    if not with_photo:
        return list(activities)
    family = 0
    for act in with_photo:
        verdict = None
        if provider is not None and hasattr(provider, "has_family_in"):
            try:
                verdict = provider.has_family_in(act.get("memory_asset_id"))
            except Exception as e:
                ctx.log(f"Immich people lookup failed for {act.get('memory_asset_id')}: {e}")
        if verdict is not None:
            act["family_photo"] = bool(verdict)
            family += int(verdict)

    def tier(a):
        if a.get("family_photo"):
            return 0
        if a.get("memory_photo"):
            return 1
        return 2

    ordered = sorted(activities, key=tier)  # sorted() is stable: ties keep order
    ctx.log(f"Ranked {family} POIs with family photos first, "
            f"{len(with_photo) - family} with other personal photos next")
    return ordered


# OSM tag keys whose named features are worth renaming a memory tile to — a
# business, school, park, campground, museum, etc. Roads and bare addresses
# are deliberately absent (named highways would win almost everywhere).
_MEMORY_NAME_KEYS = ("leisure", "amenity", "tourism", "shop", "historic", "office")

# Named on the map, but nobody's memory of the day: a photo taken next to one
# of these takes the next nearest place, or the park.
_MEMORY_DULL_TAGS = frozenset((
    "amenity=parking", "amenity=parking_space", "amenity=parking_entrance",
    "amenity=parcel_locker", "amenity=luggage_locker", "amenity=locker",
    "amenity=atm", "amenity=bank", "amenity=toilets", "amenity=smoking_area",
    "shop=laundry",
))


def _name_memory_tiles(ctx: FeedContext, pois):
    """Rename memory tiles to the nearest named OSM place near the photo.

    "Juniper Park · 2021" beats "Alder Bend City, Vermont · 2021". For each tile,
    the nearest named business/school/park/etc. within
    poi.memory_name_match_feet (default 1000 ft, 0 disables) of the photo's
    GPS coordinates wins — nearest-within-radius is the expanding-circle
    search. Parking lots, lockers, laundries, signs and the like never win
    (_MEMORY_DULL_TAGS). One batched Overpass query covers every tile; the
    EXIF city/state moves to the description line. A tile with nothing close enough is named
    after its Disney park, or else by our reverse geocoder. When Overpass is
    down, a tile first gets back the name and description it has in the list
    on screen. Returns the tiles renamed from OSM.
    """
    match_feet = ctx.config.get_int("poi.memory_name_match_feet", 1000)
    if match_feet <= 0 or not pois:
        return []
    from providers import overpass
    from providers.poi.parks import park_at
    from providers.poi.photo_caption import place_of

    located = [p for p in pois
               if p.get("lat") is not None and p.get("lon") is not None]
    if not located:
        return []
    radius_m = max(1, int(match_feet * 0.3048))
    key_filter = "|".join(_MEMORY_NAME_KEYS)
    clauses = "".join(
        f'nwr(around:{radius_m},{p["lat"]:.6f},{p["lon"]:.6f})'
        f'["name"][~"^({key_filter})$"~"."];'
        for p in located
    )
    data = overpass.query(f"[out:json][timeout:30];({clauses});out center tags;",
                          log_prefix="memory-name")
    places = []
    for el in (data or {}).get("elements") or []:
        tags = el.get("tags") or {}
        name = tags.get("name")
        el_lat = el.get("lat") or (el.get("center") or {}).get("lat")
        el_lon = el.get("lon") or (el.get("center") or {}).get("lon")
        if name and el_lat is not None and el_lon is not None:
            # Keep the matching tag ("leisure=park") — it is the one hard
            # fact the description expander gets about the place.
            osm_tag = next((f"{k}={tags[k]}" for k in _MEMORY_NAME_KEYS
                            if tags.get(k)), "")
            # A sign or a map on a post; a visitor center is a place.
            sign = (osm_tag == "tourism=information"
                    and tags.get("information") not in ("office", "visitor_centre"))
            if osm_tag not in _MEMORY_DULL_TAGS and not sign:
                places.append((name, el_lat, el_lon, osm_tag))

    # No answer at all (None, not an empty one): what the last list knew about
    # the same photo is better than starting over. Only tiles with a
    # description, because the others were not matched then either, and not the
    # "Family photo" of _quick_memory_tiles, which can have a caption by now.
    known = {}
    if data is None:
        last = (ctx.store.data("activities") or {}).get("activities") or []
        known = {a["photo_url"]: a for a in last
                 if a.get("is_memory") and a.get("photo_url") and a.get("description")
                 and place_of(a.get("name", ""))}

    renamed = []
    unmatched = []
    reused = 0
    for p in located:
        before = known.get(p.get("photo_url"))
        if before:
            p["name"], p["description"] = before["name"], before["description"]
            reused += 1
            continue
        best, best_d, best_tag = None, match_feet / 5280.0, ""
        for name, el_lat, el_lon, osm_tag in places:
            d = _haversine_miles(p["lat"], p["lon"], el_lat, el_lon)
            if d <= best_d:
                best, best_d, best_tag = name, d, osm_tag
        if best:
            exif_place = (p.get("name") or "").rsplit(" · ", 1)[0]
            year = p.get("year")
            p["name"] = f"{best} · {year}" if year else best
            if best_tag:
                p["osm_tag"] = best_tag
            if exif_place and exif_place != best:
                p["description"] = exif_place
            renamed.append(p)
        else:
            unmatched.append(p)
    if renamed:
        ctx.log(f"Named {len(renamed)}/{len(pois)} memory tiles from nearby OSM places")
    if reused:
        ctx.log(f"Map servers down: kept {reused}/{len(pois)} memory tile names from the last list")

    # A geocoder only knows the town around a Disney park ("Bay Lake, Florida").
    elsewhere = []
    for p in unmatched:
        park = park_at(p["lat"], p["lon"])
        if park:
            p["name"] = f"{park} · {p['year']}" if p.get("year") else park
        else:
            elsewhere.append(p)

    # The rest fall back to OUR reverse geocoder instead of Immich's
    # EXIF city — Immich snaps to the nearest GeoNames populated place, which
    # mislabels whole neighborhoods with the name of a town miles away.
    if elsewhere:
        try:
            geocoder = ctx.providers.geocoding()
            fixed = 0
            for p in elsewhere:
                place = geocoder.reverse_geocode(p["lat"], p["lon"]) if geocoder else None
                if place and place != (p.get("name") or "").rsplit(" · ", 1)[0]:
                    year = p.get("year")
                    p["name"] = f"{place} · {year}" if year else place
                    fixed += 1
            if fixed:
                ctx.log(f"Re-geocoded {fixed} memory tile names (EXIF city untrusted)")
        except Exception as e:
            ctx.log(f"Memory tile re-geocode skipped: {e}")
    return renamed


def _describe_named_memory_tiles(ctx: FeedContext, named):
    """Give OSM-named memory tiles a real description of the place.

    Reuses the POI pipeline's LLM description expander (same prompt, batching,
    web-search grounding, and refusal detection) via the cached configurable
    provider. Expansion runs on proxy dicts — bare place name (no " · year"
    suffix) and a neutral category — so the prompt reads like any other POI;
    only clean AI descriptions are copied back. A refusal just leaves the
    tile's existing description (it's still a valid personal photo).
    """
    if not named:
        return
    provider = ctx.providers.poi()
    expand = getattr(provider, "_expand_descriptions_with_llm", None)
    if not callable(expand):
        # The configured provider may be a wrapper (e.g. family-friendly)
        # around the configurable pipeline — the expander lives on the inner.
        inner = getattr(provider, "_inner", None)
        expand = getattr(inner, "_expand_descriptions_with_llm", None)
    if not callable(expand):
        ctx.log("Memory tile description skipped: POI provider has no expander")
        return
    # No description seed: the EXIF place is untrustworthy (Immich's GeoNames
    # reverse geocode mislabels neighborhoods) and the LLM parrots it into the
    # text. Instead each proxy carries the facts we do trust — the OSM tag
    # the tile was named from and the town from OUR reverse geocoder — so
    # the expander has something besides a bare name to go on (a bare
    # lake resort came back "near" a town 30 miles off, with "a chairlift").
    # lat/lon ride along for the expander's town post-check.
    geocoder = None
    try:
        geocoder = ctx.providers.geocoding()
    except Exception as e:
        ctx.log(f"Memory tile town lookup unavailable: {e}")
    proxies = []
    for p in named:
        proxy = {"name": (p.get("name") or "").rsplit(" · ", 1)[0],
                 "category": "place",
                 "description": "",
                 "lat": p.get("lat"), "lon": p.get("lon")}
        if p.get("osm_tag"):
            proxy["osm_tag"] = p["osm_tag"]
        if geocoder and p.get("lat") is not None and p.get("lon") is not None:
            try:
                town = geocoder.reverse_geocode(p["lat"], p["lon"])
                if town:
                    proxy["town"] = town
            except Exception as e:
                ctx.log(f"Memory tile town lookup failed for {proxy['name']}: {e}")
        proxies.append(proxy)
    expand(proxies)
    described = 0
    for p, proxy in zip(named, proxies):
        if proxy.get("description_source") == "ai" and proxy.get("description"):
            p["description"] = proxy["description"]
            p["description_source"] = "ai"
            described += 1
    ctx.log(f"Described {described}/{len(named)} named memory tiles via LLM")


_PHOTO_CAPTIONS: Dict[str, Any] = {}


def _photo_captions(ctx: FeedContext):
    """The store of photo captions, or None when poi.caption_photos is off."""
    if not ctx.config.get_bool("poi.caption_photos", False):
        return None
    from providers.poi.photo_caption import PhotoCaptions
    cache_dir = ctx.config.get("paths.cache_dir", "/var/cache/dashboard")
    path = os.path.join(cache_dir, "photo-captions.json")
    if path not in _PHOTO_CAPTIONS:
        _PHOTO_CAPTIONS[path] = PhotoCaptions(path, ctx.log)
    return _PHOTO_CAPTIONS[path]


def _caption_memory_tiles(ctx: FeedContext, provider, pois):
    """Give each personal photo a caption of the photo and its place in one.

    The photo goes to the [photo-caption] LLM together with what the steps
    before found out about its place (the OSM name and tag, the park, the
    expander's description), and the answer replaces the tile's description
    (providers/poi/photo_caption.py). A photo is captioned once and the text
    kept in photo-captions.json in the cache directory, so only photos not
    seen before cost a call: about 8 s each on the house LLM, a few at a time,
    for at most poi.photo_caption_budget_seconds per search. A photo that gets
    no caption keeps the description it had and is tried again next search.
    """
    store = _photo_captions(ctx)
    if store is None or not pois:
        return
    if not ctx.config.get("photo-caption.llms"):
        ctx.log("Photo captions skipped: no [photo-caption] llms line")
        return
    from concurrent.futures import ThreadPoolExecutor
    from providers.poi.parks import park_at
    from providers.poi.photo_caption import caption_photo, place_of

    todo = []
    for p in pois:
        asset_id = p.get("asset_id")
        if not asset_id:
            continue
        kept = store.get(asset_id, place_of(p.get("name", "")))
        if kept:
            p["description"] = kept
            p["description_source"] = "ai-photo"
        else:
            todo.append(p)
    reused = len(pois) - len(todo)
    if not todo:
        ctx.log(f"Photo captions: all {reused} already written")
        return

    llm = ctx.providers.llm("photo-caption")
    budget = ctx.config.get_int("poi.photo_caption_budget_seconds", 300)
    workers = max(1, ctx.config.get_int("poi.photo_caption_workers", 2))
    deadline = time.time() + budget

    def work(p):
        # Past the budget nothing new starts; a call under way finishes.
        if time.time() > deadline:
            return None
        try:
            image = provider.preview(p["asset_id"])
            if not image:
                return None
            return caption_photo(llm, image, p,
                                 park_at(p.get("lat"), p.get("lon")))
        except Exception as e:
            ctx.log(f"Photo caption failed for {p.get('name', '?')}: {e}")
            return None

    with ThreadPoolExecutor(max_workers=min(workers, len(todo)),
                            thread_name_prefix="photo-caption") as pool:
        results = list(pool.map(work, todo))
    written = 0
    for p, result in zip(todo, results):
        text, place = result or (None, "")
        if text:
            p["description"] = text
            p["description_source"] = "ai-photo"
            store.put(p["asset_id"], place, text)
            written += 1
    if written:
        store.save()
    ctx.log(f"Photo captions: {written} written, {reused} already written, "
            f"{len(todo) - written} left for the next search")


def _in_fixed_photo_area(provider, lat, lon):
    """Is the dashboard inside its configured fixed photo area (immich.area_*)?"""
    check = getattr(provider, "in_fixed_area", None)
    return bool(check and check(lat, lon))


# Share of the memory tiles given to today's park(s) when the itinerary names
# one. The spotlight steps through the list by the clock, so being first is not
# enough: the share is what makes today's park show up more often.
TODAYS_PARK_SHARE = 0.6


def _todays_parks(ctx: FeedContext, provider, lat, lon):
    """Parks to favour now, in visiting order; [] outside the fixed photo area."""
    if not _in_fixed_photo_area(provider, lat, lon):
        return []
    from providers.poi.parks import todays_parks
    return todays_parks(ctx.config.get("itinerary.file", ""))


def _todays_park_photos_first(activities, parks):
    """Move POIs in today's park(s) that carry a personal photo to the front,
    in visiting order. Everything else keeps its order."""
    if not parks:
        return activities
    from providers.poi.parks import park_at

    def rank(a):
        park = park_at(a.get("lat"), a.get("lon")) if a.get("memory_photo") else None
        return parks.index(park) if park in parks else len(parks)
    return sorted(activities, key=rank)


def _select_todays_parks_first(provider, pool, limit, parks):
    """Pick `limit` photos: today's park(s) first, the rest of the pool after.

    Today's parks share TODAYS_PARK_SHARE of the tiles, each getting half as
    many as the one before it (two parks: 2 to 1). A group with too few photos passes its unused tiles on, the parks before the rest.
    Within each group the provider's usual selection applies.
    """
    if not parks:
        return provider.select(pool, limit)
    from providers.poi.parks import park_at

    groups = {park: [] for park in parks}
    rest = []
    for photo in pool:
        groups.get(park_at(photo.get("lat"), photo.get("lon")), rest).append(photo)

    # Everything each group could offer, after de-clustering.
    ordered = [*groups.values(), rest]
    available = [len(provider.select(g, 0)) for g in ordered]
    if not limit:
        limit = sum(available)
    park_slots = round(limit * TODAYS_PARK_SHARE)
    weights = [0.5 ** i for i in range(len(parks))]
    wanted = [int(park_slots * w / sum(weights)) for w in weights]
    wanted[0] += park_slots - sum(wanted)  # rounding goes to the first park
    wanted.append(limit - park_slots)
    counts = [min(w, a) for w, a in zip(wanted, available)]
    for i, a in enumerate(available):
        counts[i] += min(a - counts[i], limit - sum(counts))
    return [p for g, n in zip(ordered, counts) if n for p in provider.select(g, n)]


def _with_drive_times(routing, lat, lon, pois):
    """`pois` with drive times added where routing has one; drops none."""
    timed = routing.filter_by_drive_time(lat, lon, pois, max_minutes=float("inf"))
    by_id = {p.get("asset_id"): p for p in timed}
    return [by_id.get(p.get("asset_id"), p) for p in pois]


def _memory_activity(poi):
    """One personal photo as an entry of the activities list."""
    activity = {
        "name": poi.get("name", ""),
        "category": poi.get("category", "memory"),
        "lat": poi.get("lat"),
        "lon": poi.get("lon"),
        "distance": poi.get("distance") or poi.get("distance_miles"),
        "drive_time": poi.get("drive_time") or poi.get("drive_time_minutes"),
        "driving_distance": (poi.get("driving_distance")
                             or poi.get("drive_distance_meters")),
        "description": poi.get("description", ""),
        "type": poi.get("source", "immich"),
        "photo_url": poi.get("photo_url"),
        "photo_source": poi.get("photo_source", "immich"),
        "is_memory": True,
    }
    if poi.get("video_url"):
        activity["video_url"] = poi["video_url"]
    return activity


def _quick_memory_tiles(ctx: FeedContext, provider, pool, lat, lon):
    """Family photos to show while the first search of a place runs.

    The same pick as _memory_tiles without its lookups (drive times, OSM names,
    descriptions), which take minutes: a photo from a Disney park is named after
    the park, any other just "Family photo", because Immich's own place names
    are often wrong. A photo captioned on an earlier search shows its caption
    (poi.caption_photos); none is written here."""
    if not provider or not pool:
        return []
    from providers.poi.parks import park_at

    limit = ctx.config.get_int("poi.photo_poi_limit", 40)
    if _in_fixed_photo_area(provider, lat, lon):
        parks = _todays_parks(ctx, provider, lat, lon)
        picked = _select_todays_parks_first(provider, pool, limit, parks)
    else:
        picked = provider.select(_filter_by_distance(ctx, pool, lat, lon), limit)
    tiles = []
    captions = _photo_captions(ctx)
    for poi in picked:
        tile = _memory_activity(poi)
        if captions is not None:
            tile["description"] = (captions.get(poi.get("asset_id"))
                                   or tile["description"])
        place = park_at(poi.get("lat"), poi.get("lon")) or "Family photo"
        tile["name"] = f"{place} · {poi['year']}" if poi.get("year") else place
        tiles.append(tile)
    return tiles


def _memory_tiles(ctx: FeedContext, provider, pool, used_ids, lat, lon, parks=()):
    """Remaining personal photos as memory-POI activity envelopes.

    Recency-selected from the pool (minus any already used as a POI's photo),
    drive-time filtered like the standard POIs. photo_url is pre-set (the
    /api/immich-photo proxy) so they bypass the photo-fetch pass and the LLM.
    Inside a fixed photo area no photo is dropped for its drive time or
    distance; the drive time is only looked up for display. Photos from
    `parks` (today's, see _todays_parks) come first.
    """
    if not provider or not pool:
        return []
    limit = ctx.config.get_int("poi.photo_poi_limit", 40)
    max_drive = ctx.config.get_int("thresholds.max_drive_time", 30)
    remaining = [c for c in pool if c.get("asset_id") not in used_ids]

    # Drive-time filter BEFORE selection. The candidate pool spans the
    # straight-line radius, which can include the home metro (close as the
    # crow flies, 45+ min by road) — filtering after selection let those
    # photos claim nearly every selection slot and then be discarded, leaving
    # a near-empty rotation at the campsite.
    # In a fixed photo area nothing is filtered, so only the selected photos
    # are routed (the pool can be thousands).
    fixed_area = _in_fixed_photo_area(provider, lat, lon)
    if fixed_area:
        remaining = _select_todays_parks_first(provider, remaining, limit, parks)
    try:
        routing = ctx.providers.routing()
        if routing and fixed_area:
            remaining = _with_drive_times(routing, lat, lon, remaining)
        elif routing:
            remaining = routing.filter_by_drive_time(
                lat, lon, remaining, max_minutes=max_drive)
    except Exception as e:
        ctx.log(f"Immich drive-time filter skipped: {e}")

    pois = remaining if fixed_area else provider.select(remaining, limit)
    if not pois:
        return []

    try:
        named = _name_memory_tiles(ctx, pois)
    except Exception as e:
        ctx.log(f"Memory tile naming skipped: {e}")
        named = []
    try:
        _describe_named_memory_tiles(ctx, named)
    except Exception as e:
        ctx.log(f"Memory tile description skipped: {e}")
    try:
        _caption_memory_tiles(ctx, provider, pois)
    except Exception as e:
        ctx.log(f"Photo captions skipped: {e}")

    activities = [_memory_activity(poi) for poi in pois]
    ctx.log(f"Immich memory POIs: {len(activities)} within range")
    return activities


def _validate_image_url(url, timeout=6):
    """True only if the URL actually resolves to an image — so we never store
    a link that renders as a broken <img> (esp. LLM-suggested URLs)."""
    if not url or not url.startswith("http"):
        return False
    ua = "AirstreamDashboard/1.0"
    try:
        req = urllib.request.Request(url, method="HEAD")
        req.add_header("User-Agent", ua)
        with open_public(req, timeout=timeout) as resp:
            return resp.headers.get("Content-Type", "").lower().startswith("image/")
    except Exception:
        # Some hosts reject HEAD — try a 1-byte ranged GET
        try:
            req = urllib.request.Request(url)
            req.add_header("User-Agent", ua)
            req.add_header("Range", "bytes=0-0")
            with open_public(req, timeout=timeout) as resp:
                return resp.headers.get("Content-Type", "").lower().startswith("image/")
        except Exception:
            return False


_OG_IMAGE_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\'](?:og:image(?::url)?|twitter:image)["\']'
    r'[^>]*content=["\']([^"\']+)["\']', re.IGNORECASE)
_OG_IMAGE_RE_REV = re.compile(
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*'
    r'(?:property|name)=["\'](?:og:image(?::url)?|twitter:image)["\']', re.IGNORECASE)


def _fetch_og_image(page_url, timeout=8):
    """Scrape the og:image / twitter:image from a page — the actual photo the
    reference site chose to represent the place. Returns an absolute URL."""
    if not page_url or not page_url.startswith("http"):
        return None
    try:
        req = urllib.request.Request(page_url)
        req.add_header("User-Agent", "Mozilla/5.0 (AirstreamDashboard)")
        with open_public(req, timeout=timeout) as resp:
            if "html" not in resp.headers.get("Content-Type", "").lower():
                return None
            html = resp.read(200_000).decode("utf-8", "ignore")  # first ~200KB
    except Exception:
        return None
    m = _OG_IMAGE_RE.search(html) or _OG_IMAGE_RE_REV.search(html)
    if not m:
        return None
    img = m.group(1).strip()
    if img.startswith("//"):
        img = "https:" + img
    elif img.startswith("/"):
        img = urllib.parse.urljoin(page_url, img)
    return img if img.startswith("http") else None


def fetch_photo_for_activity(ctx: FeedContext, activity):
    """(photo_url, photo_source) for one activity, or (None, None).

    Priority — real images from the POI's own reference first, a name search
    next, and an LLM-suggested image only as a validated last resort:
      1. reference_photo_url  (Wikipedia lead image / OSM image tag)
      2. og:image scraped from the POI's source_url page (the actual site)
      3. geo-constrained name search (flickr/wikimedia)
      4. an image URL the LLM suggested — used only if it resolves to an image
    """
    # 1. Reference image straight from the source. Anybody can write a map
    # entry's image tag, and the display's own browser would open it.
    if activity.get("reference_photo_url") and (
            activity.get("reference_photo_source") != "osm"
            or _validate_image_url(activity["reference_photo_url"])):
        return (activity["reference_photo_url"],
                activity.get("reference_photo_source", "reference"))

    if activity.get("yelp_image_url"):
        return (activity["yelp_image_url"], "yelp")

    # 2. og:image from the POI's own reference page.
    source_url = activity.get("source_url")
    if source_url:
        og = _fetch_og_image(source_url)
        if og and _validate_image_url(og):
            return (og, "website")

    # 3. Geo-constrained name search (photo.poi_sources): Unsplash excluded —
    # no geo filter, surfaces similarly-named places elsewhere.
    search_term = activity.get("photo_search") or activity.get("name", "")
    photo_chain = ctx.providers.photo("poi_sources")
    result = photo_chain.search_with_source(
        search_term,
        lat=activity.get("lat"), lon=activity.get("lon"),
        category=activity.get("category", ""))
    if result:
        return (result["url"], result["source"])

    # 4. Last resort: an image URL the discovery LLM suggested — an image is
    # better than none, but only if it actually resolves (LLM URLs are often
    # hallucinated, and a broken image is worse than a clean placeholder).
    llm_img = activity.get("llm_image_url")
    if llm_img and _validate_image_url(llm_img):
        return (llm_img, "ai")

    return (None, None)


def fetch_photos_for_activities(ctx: FeedContext, activities):
    """Fill in photo_url/photo_source for a list of activities (slow)."""
    ctx.log(f"Fetching photos for {len(activities)} activities...")
    found = errors = 0
    for i, activity in enumerate(activities):
        try:
            if activity.get("photo_url"):
                continue
            url, source = fetch_photo_for_activity(ctx, activity)
            if url:
                activity["photo_url"] = url
                activity["photo_source"] = source
                found += 1
            time.sleep(0.5 if (i % 10 == 0 and i > 0) else 0.1)
        except Exception as e:
            errors += 1
            ctx.log(f"Error fetching photo for {activity.get('name', '?')}: {e}")
    ctx.log(f"Activity photos complete: {found}/{len(activities)} found "
            f"({errors} errors)")
    return activities


def _listed_here(ctx: FeedContext, lat, lon):
    """The spooled activities envelope if it has entries for this place."""
    envelope = ctx.store.read("activities") or {}
    source = envelope.get("source") or {}
    if not (envelope.get("data") or {}).get("activities"):
        return None
    miles = _haversine_miles(lat, lon, source.get("lat"), source.get("lon"))
    threshold = ctx.config.get_float("thresholds.significant_move_miles", 1.0)
    return envelope if miles < threshold else None


def _make_activities_fetch(ctx: FeedContext):
    # A first search takes about 15 minutes, and the list it writes on the way has
    # no photos yet. With poi.fill_during_search the screen shows family photos
    # meanwhile, and a later search leaves the list on screen until the new one
    # is complete.
    fill = ctx.config.get_bool("poi.fill_during_search", False)
    # With poi.family_photos_only a place is listed only where one of our own
    # photos pictures it, and no picture is fetched from outside. The list is
    # then written once, when it is complete: before that it has places that
    # will not stay.
    family_only = ctx.config.get_bool("poi.family_photos_only", False)

    def show_family_photos(lat, lon, source):
        """Spool family photos for a place that has no list yet. Returns what
        _immich_pool found, for the enrichment to use again."""
        found = _immich_pool(ctx, lat, lon)
        tiles = _quick_memory_tiles(ctx, found[0], found[1], lat, lon)
        if tiles and _anchor_moved_since(ctx, lat, lon) is None:
            ctx.log(f"First search here: showing {len(tiles)} family photos meanwhile")
            # Memory only and marked partial: after a restart or a failed
            # search the feed is due again at once.
            ctx.store.write("activities", {
                "location_name": (ctx.reverse_geocode(lat, lon)
                                  or ctx.manual_location_name or ""),
                "location_sub": ctx.manual_location_sub,
                "activities": tiles,
            }, source={**source, "partial": True}, persist=False)
        return found

    def fetch():
        lat, lon = ctx.anchor_latlon()
        if lat is None:
            return None
        if ctx.moving_too_fast():
            ctx.log("Activities refresh skipped: moving too fast")
            return None

        source = {"provider": "poi", "lat": lat, "lon": lon}
        # Internet without the home LLM box: run anyway. Every LLM call fails
        # soft (blocklist filter, no descriptions/discovery), and the envelope
        # is marked degraded so the scheduler re-runs it when the LLM returns.
        if not ctx.llm_ready():
            ctx.log("LLM unreachable — running degraded sweep (no LLM enrichment)")
            source["degraded"] = "llm"

        personal = None  # (provider, pool, state) from _immich_pool
        if fill and not _listed_here(ctx, lat, lon):
            personal = show_family_photos(lat, lon, source)

        # Progressive spool writes as categories complete, so the UI fills in
        # while the pipeline is still running.
        def on_batch(activities_so_far):
            if family_only or (fill and _listed_here(ctx, lat, lon)):
                return
            moved = _anchor_moved_since(ctx, lat, lon)
            if moved is not None:
                ctx.log(f"Skipping progressive activities write: anchor moved "
                        f"{moved:.1f} mi since this sweep started")
                return
            ctx.store.write("activities", {
                "location_name": ctx._last_known_location_name or "",
                "location_sub": ctx.manual_location_sub,
                "activities": _filter_by_distance(ctx, activities_so_far, lat, lon),
            }, source={**source, "partial": True} if fill else source,
                persist=not fill)

        data = _fetch_activities_data(ctx, lat, lon, on_batch=on_batch)
        if not data:
            # The places of the last stop are not shown at this one
            if not _listed_here(ctx, lat, lon) and _anchor_moved_since(ctx, lat, lon) is None:
                ctx.store.write("activities", {
                    "location_name": (ctx.reverse_geocode(lat, lon)
                                      or ctx.manual_location_name or ""),
                    "location_sub": ctx.manual_location_sub,
                    "activities": [],
                }, source={**source, "partial": True}, persist=False)
            raise NothingFound("no places found", again_in=900)

        data["activities"] = _filter_by_distance(ctx, data["activities"], lat, lon)
        source["location_name"] = data["location_name"]

        # Photo enrichment runs in its own thread (it takes minutes) and
        # re-spools the envelope when done — same shape, photos filled in.
        activities = data["activities"]

        # A POI with no photo from ANY source (reference image, the page's
        # og:image, geo photo search, or an LLM-suggested image) is dropped
        # rather than shown photoless. Config-tunable in case a photo-scarce
        # area leaves too few.
        require_photo = ctx.config.get_bool("poi.require_photo", True)

        def enrich():
            """Fill in the photos. True unless the anchor moved meanwhile."""
            # Personal photos near a POI become that POI's photo (personal wins,
            # since this sets photo_url before the photo-fetch pass). The pool is
            # shared with the memory tiles so a photo is used only once.
            provider, pool, _ = personal or _immich_pool(ctx, lat, lon)
            used_ids = set()
            _attach_memory_photos(ctx, activities, pool, used_ids)

            if family_only:
                base = [a for a in activities if a.get("memory_photo")]
                ctx.log(f"Family photos only: {len(base)} of {len(activities)} "
                        f"places have one of ours; no picture fetched")
            else:
                fetch_photos_for_activities(ctx, activities)
                base = activities
                if require_photo:
                    base = [a for a in activities if a.get("photo_url")]
                    dropped = len(activities) - len(base)
                    if dropped:
                        ctx.log(f"Dropping {dropped} POIs with no photo "
                                f"(require_photo); {len(base)} remain")
            # Places we have photographed the family at lead the list.
            base = _prefer_family_photos(ctx, provider, base)
            parks = _todays_parks(ctx, provider, lat, lon)
            if parks:
                ctx.log(f"Photos from today's park first: {', '.join(parks)}")
                base = _todays_park_photos_first(base, parks)
            # Remaining personal photos (photo_url pre-set, so they survive
            # require_photo) woven ~every-other into the standard POIs.
            memory = _memory_tiles(ctx, provider, pool, used_ids, lat, lon, parks)
            if memory and not _in_fixed_photo_area(provider, lat, lon):
                memory = _filter_by_distance(ctx, memory, lat, lon)
            data["activities"] = _interleave(base, memory) if memory else base
            moved = _anchor_moved_since(ctx, lat, lon)
            if moved is not None:
                ctx.log(f"Discarding stale activities enrichment for "
                        f"{data.get('location_name', '?')}: anchor moved "
                        f"{moved:.1f} mi since this sweep started")
                return False
            return True

        if fill or family_only:
            return (data, source) if enrich() else None

        def enrich_and_respool():
            if enrich():
                ctx.store.write("activities", data, source=source)
        threading.Thread(target=enrich_and_respool, daemon=True).start()

        return (data, source)
    return fetch


def _make_photos_fetch(ctx: FeedContext):
    def fetch():
        lat, lon = ctx.anchor_latlon()
        if lat is None:
            return None
        if ctx.moving_too_fast():
            ctx.log("Photos refresh skipped: moving too fast")
            return None

        activities_data = ctx.store.data("activities") or {}
        location_name = activities_data.get("location_name", "")
        if not location_name or location_name == "Your Location":
            location_name = ctx.reverse_geocode(lat, lon)

        try:
            photo_chain = ctx.providers.photo()
            photos = photo_chain.search_multiple(
                location_name, lat=lat, lon=lon, limit=30)
            ctx.log(f"Fetched {len(photos)} photos via {photo_chain.name}")
        except Exception as e:
            ctx.log(f"Photos fetch error: {e}")
            return None
        # The photo providers return [] when rate-limited (Wikimedia 429s on
        # shared Wi-Fi). Keep the last good photos and look again soon instead
        # of spooling an empty carousel for a full interval.
        if not photos:
            raise NothingFound("no photos found", again_in=300)

        data = {"photos": photos, "location_name": location_name}
        return (data, {"provider": "photo", "lat": lat, "lon": lon})
    return fetch


def _make_nearby_place_fetch(ctx: FeedContext):
    def fetch():
        lat, lon = ctx.anchor_latlon()
        if lat is None:
            return None

        source = {"provider": "nearby-place", "lat": lat, "lon": lon}
        # When the trip itinerary places us, it also knows the hotel's name.
        itinerary = get_itinerary(ctx.config.get("itinerary.file", ""))
        if itinerary and (ctx.get_gps() or {}).get("source") == "itinerary":
            hotel = (itinerary.hotel() or {}).get("name")
            if hotel:
                place = {"name": hotel, "address": "", "types": []}
                return ({"place": place, "lat": lat, "lon": lon}, source)

        nearby_place = None
        # Step 1: lodging lookup — named Overpass features within 500m,
        # LLM-filtered to "where the RV is staying" (catches a resort or a
        # named house that reverse geocoding can't see). Without
        # the LLM this degrades to the geocode fallback; the envelope is
        # marked so the scheduler retries once the LLM is back.
        if not ctx.llm_ready():
            ctx.log("[nearby-place] LLM unreachable — skipping lodging lookup")
            source["degraded"] = "llm"
        else:
            try:
                from providers.geocoding import lodging as _lodging
                llm = ctx.providers.llm()
                lodging_name = _lodging.find_lodging(lat, lon, llm=llm)
                if lodging_name:
                    nearby_place = {"name": lodging_name, "address": "", "types": []}
                    ctx.log(f"[nearby-place] lodging -> {lodging_name!r}")
            except Exception as e:
                ctx.log(f"[nearby-place] lodging ERROR {type(e).__name__}: {e}")

        # Step 2: neighbourhood-level reverse geocode, then city/state.
        if not nearby_place:
            try:
                geocoding = ctx.providers.geocoding()
                if geocoding:
                    result = None
                    if hasattr(geocoding, "reverse_geocode_neighbourhood"):
                        result = geocoding.reverse_geocode_neighbourhood(lat, lon)
                    if not result:
                        result = geocoding.reverse_geocode(lat, lon)
                    if result:
                        if isinstance(result, str):
                            nearby_place = {"name": result, "address": "", "types": []}
                        else:
                            nearby_place = {
                                "name": result.get("name", ""),
                                "address": result.get("formatted_address", ""),
                                "types": result.get("types", []),
                            }
            except Exception as e:
                ctx.log(f"[nearby-place] geocode ERROR {type(e).__name__}: {e}")

        if nearby_place is None:
            return None
        data = {"place": nearby_place, "lat": lat, "lon": lon}
        return (data, source)
    return fetch


# =============================================================================
# Simple interval feeds
# =============================================================================

def _read_at(provider: str, stamp) -> Dict[str, str]:
    """The source of a feed that hands on what something else read earlier and
    keeps while it cannot read again: `read` is when that was (store.py)."""
    return {"provider": provider, **({"read": str(stamp)[:19]} if stamp else {})}


def _make_gps_fetch(ctx: FeedContext):
    def fetch():
        gps = ctx.get_gps() or {}
        lat, lon = gps.get("latitude"), gps.get("longitude")
        if lat is None:
            return None
        # No per-poll timestamps in the payload: the envelope's source
        # carries freshness, so a parked RV hashes to the same version and
        # the manifest stays quiet.
        return ({
            "latitude": round(lat, 5),
            "longitude": round(lon, 5),
            "speed": round(gps.get("speed") or 0, 2),
            "speed_mph": round(gps.get("speed_mph") or 0, 1),
            "source": gps.get("source", "unknown"),
        }, _read_at("location", gps.get("updated")))
    return fetch


def _make_itinerary_fetch(ctx: FeedContext, itinerary):
    """Today's plan from the trip itinerary file (agenda pane)."""
    logged = [""]

    def fetch():
        view = itinerary.view()
        if itinerary.error != logged[0]:
            logged[0] = itinerary.error
            ctx.log(f"[itinerary] {itinerary.path}: {itinerary.error or 'readable again'}")
        view["unreadable"] = bool(itinerary.error)
        return worked_out.plan(view)
    return fetch


def _make_motion_fetch(ctx: FeedContext):
    def fetch():
        motion = ctx.get_motion() or {}
        if motion.get("updated") is None:
            return None
        # As old as the position it follows from: looking again at a speed
        # that nobody has read since is no new reading
        return ({
            "is_moving": motion.get("is_moving", False),
            "speed_mph": round(motion.get("speed_mph") or 0, 1),
            "last_stopped": motion.get("last_stopped"),
            "last_started_moving": motion.get("last_started_moving"),
        }, _read_at("motion", (ctx.get_gps() or {}).get("updated")))
    return fetch


def _make_peplink_fetch(get_peplink_provider):
    def fetch():
        provider = get_peplink_provider()
        if not provider:
            return None
        data = dict(provider.get_status_dict() or {})
        # Poll timestamp lives in the envelope, not the payload (version
        # stability — see gps). The provider keeps its last status while the
        # router does not answer. With none ever read it hands out an empty
        # one, which would show as a router with no links and no devices.
        read = data.pop("updated", None)
        return (data, _read_at("peplink", read)) if read else None
    return fetch


def _make_weather_fetch(ctx: FeedContext):
    def fetch():
        gps = ctx.get_gps() or {}
        lat, lon = gps.get("latitude"), gps.get("longitude")
        anchor_lat, anchor_lon = ctx.anchor_latlon()
        lat = lat if lat is not None else anchor_lat
        lon = lon if lon is not None else anchor_lon
        try:
            weather_chain = ctx.providers.weather()
            result = weather_chain.get_all(lat, lon)
        except Exception as e:
            ctx.log(f"Weather fetch error: {e}")
            return None
        if not result:
            return None
        return (worked_out.weather(result), {"provider": "weather", "lat": lat, "lon": lon})
    return fetch


def _make_victron_fetch(ctx: FeedContext):
    def fetch():
        try:
            victron = ctx.providers.hardware("victron")
            if not victron:
                return None
            data = victron.get_status()
        except Exception as e:
            ctx.log(f"Victron fetch error: {e}")
            return None
        if not data:
            return None
        data = dict(data)  # the provider's cache keeps the one it handed out
        meta = data.pop("_meta", None) or {}
        source = _read_at("victron", meta.get("read"))
        if meta.get("stand_in"):
            # A reading of the trailer's own, however old, says more than the
            # fixed copy from the configuration: keep it, and let it age. (The
            # same figures without the mark were spooled by an older version.)
            kept = ctx.store.read("victron")
            if (kept and not (kept.get("source") or {}).get("stand_in")
                    and {k: v for k, v in (kept.get("data") or {}).items() if k != "worked_out"} != data):
                return None
            source["stand_in"] = True
        return (worked_out.power(data), source)
    return fetch


def _make_airstream_photos_fetch(ctx: FeedContext):
    def fetch():
        try:
            photo_chain = ctx.providers.photo("airstream_sources")
            photos = photo_chain.search_multiple("Airstream trailer", limit=20)
            ctx.log(f"Fetched {len(photos)} Airstream photos via {photo_chain.name}")
        except Exception as e:
            ctx.log(f"Airstream photos fetch error: {e}")
            return None
        if not photos:
            raise NothingFound("no photos found", again_in=300)
        return {"photos": photos}
    return fetch


# =============================================================================
# Education feeds (Canvas dashboard)
# =============================================================================

def _make_canvas_fetch(ctx: FeedContext):
    def fetch():
        try:
            canvas = ctx.providers.education("canvas")
            if not canvas:
                return None
            data = canvas.get_dashboard_data() or None
            # user=None means the API calls failed (expired token, outage) —
            # the dict still looks like data. Spooling it would replace
            # last-good content with blanks for a full poll interval; return
            # None so the scheduler keeps last-good and retries on backoff.
            # A token that was refused is no better in a minute; it was sent
            # 1,440 times a day.
            if data and data.get("user") is None:
                if "user" not in (data.get("unanswered") or ()):
                    raise NothingFound("Canvas does not accept the token (a new one counts after a restart)",
                                       again_in=900)
                ctx.log("Canvas fetch returned no user (API failure?) — keeping last-good")
                return None
            # A part that timed out may neither say that nothing is overdue nor hold up
            # the others: what was read of it last stands in, with the time it was read,
            # and as after any failure all of it is asked for again in a minute.
            unanswered = data.pop("unanswered", None) if data else None
            if unanswered:
                ctx.log(f"Canvas did not answer for {', '.join(unanswered)} — keeping last-good")
                last = ctx.store.read("canvas") or {}
                kept = {part: last["data"][part] for part in unanswered if part in (last.get("data") or {})}
                if len(kept) == len(unanswered):
                    before = (last.get("source") or {}).get("parts") or {}
                    parts = {part: before.get(part) or last["updated"] for part in unanswered}
                    read = min(parts.values(), key=lambda at: datetime.fromisoformat(at).timestamp())
                    ctx.store.write("canvas", {**data, **kept},
                                    source={"read": read, "partial": True, "parts": parts})
                return None
            return data
        except NothingFound:
            raise
        except Exception as e:
            ctx.log(f"Canvas fetch error: {e}")
            return None
    return fetch


def _make_school_calendar_fetch(ctx: FeedContext):
    def fetch():
        try:
            calendar = ctx.providers.education("school-calendar")
            if not calendar:
                return None
            data = calendar.get_dashboard_data() or None
            # The provider reports fetch failure as {"error": ...} — spooling
            # that would replace last-good data and pin the failure for a full
            # poll interval. Return None so the scheduler keeps the last good
            # envelope and retries on its short failure backoff instead.
            if data and data.get("error"):
                ctx.log(f"School calendar fetch failed: {data['error']}")
                return None
            return data
        except Exception as e:
            ctx.log(f"School calendar fetch error: {e}")
            return None
    return fetch


# =============================================================================
# Layout feeds
# =============================================================================

_VIEWPORTS = {
    "landscape": {"width": 1920, "height": 1080},
    "portrait": {"width": 1080, "height": 1920},
}


def _load_pane_catalog(ctx: FeedContext) -> list:
    """This tree's panes and the deployment's (providers/layout/catalog.py)."""
    path = ctx.config.get("layout.pane_catalog", "")
    try:
        return _catalog.load(path if isinstance(path, str) else "", log=ctx.log)
    except (OSError, ValueError) as e:
        ctx.log(f"[layout] pane catalog unreadable: {e}")
        return []


def _load_looks(ctx: FeedContext):
    """The catalogue's looks, or None when it names none (then a layout's
    look is not checked)."""
    path = ctx.config.get("layout.pane_catalog", "")
    return _catalog.load_looks(path if isinstance(path, str) else "", log=ctx.log)


def _catalog_hash(catalog: list) -> str:
    """Changes when a pane's layout facts change. The model label is left
    out: it is not a layout fact, and adding it must not send every layout
    back to the model."""
    from .store import content_version
    return content_version([{k: v for k, v in pane.items() if k != "inference"}
                            if isinstance(pane, dict) else pane
                            for pane in catalog])


def _alerts_hash(ctx: FeedContext) -> str:
    """Which panes warn, and how loudly. Not the words: they carry figures,
    and a fridge a degree warmer is no reason for a new layout."""
    from .store import content_version
    panes = (ctx.store.data("alerts") or {}).get("panes") or {}
    return content_version({pane: sorted(str(a.get("severity")) for a in said)
                            for pane, said in panes.items()})


class _LayoutPolicy(RefreshPolicy):
    """Layouts are stable: regenerate when the pane catalog changes, when a
    hand-written layout is shown and its file says something else (a deploy
    brought another), when the alert set changes (with a 10-minute cooldown so
    flapping alerts can't churn LLM calls), or hourly while only the static
    fallback has succeeded and an LLM backend is configured. An envelope pinned
    via /api/refresh?...&source=static is auto-regenerated for the first two
    only."""

    ALERT_COOLDOWN_SECONDS = 600

    def __init__(self, ctx: FeedContext, wants_llm: bool, dashboard: str, form_factor: str):
        super().__init__("")
        self._ctx = ctx
        self._wants_llm = wants_llm
        self._dashboard = dashboard
        self._form_factor = form_factor
        self._stamp_seen = None   # of the file, when it was last found to say what is shown

    def file_says_otherwise(self, envelope) -> bool:
        """Is a hand-written layout shown that is no longer what its file says?

        A file that is missing or does not hold changes nothing: what is shown
        stays, and the log says why once, not at every look."""
        if not str((envelope.get("source") or {}).get("provider", "")).startswith("static"):
            return False
        static = _layout_backend(self._ctx, "static")
        if static is None:
            return False
        stamp = static.stamp(self._dashboard, self._form_factor)
        if stamp == self._stamp_seen:
            return False
        doc = static.get_layout(self._dashboard, self._form_factor,
                                {"pane_catalog": _load_pane_catalog(self._ctx),
                                 "looks": _load_looks(self._ctx)})
        if doc:
            doc.pop("_meta", None)
            from .store import content_version
            if content_version(doc) != envelope.get("version"):
                return True   # and again at the next look, until the new one is written
        self._stamp_seen = stamp
        return False

    def needs_refresh(self, envelope) -> bool:
        if envelope is None:
            return True
        source = envelope.get("source") or {}
        current_hash = _catalog_hash(_load_pane_catalog(self._ctx))
        if source.get("catalog_hash") != current_hash:
            return True
        if self.file_says_otherwise(envelope):
            return True
        if source.get("pinned"):
            return False

        from providers.cache.predicates import TimePredicate
        entry = self._entry_from_envelope(envelope)

        # Alert set changed: regenerate so alerting panes get promoted
        # (cooldown guards against flapping)
        if (source.get("alerts_hash") is not None
                and source.get("alerts_hash") != _alerts_hash(self._ctx)
                and TimePredicate(
                    seconds=self.ALERT_COOLDOWN_SECONDS).is_expired(entry)):
            return True

        if self._wants_llm and not str(source.get("provider", "")).startswith("llm"):
            return TimePredicate(seconds=3600).is_expired(entry)
        return False


def _layout_backend(ctx: FeedContext, source: str):
    """The backend of that name ("static", "llm") in the configured chain, or None."""
    try:
        provider = ctx.providers.layout()
    except Exception as e:
        ctx.log(f"[layout] provider unavailable: {e}")
        return None
    # Chain exposes .providers; backend names are "static-layout"/"llm-layout"
    candidates = getattr(provider, "providers", [provider]) if provider else []
    return next((p for p in candidates if p.name.startswith(source)), None)


def _generate_layout(ctx: FeedContext, dashboard: str, form_factor: str,
                     source: Optional[str] = None):
    """Produce (doc, source_dict) for one form factor, or None.

    source=None uses the configured chain (LLM first, static fallback);
    source="static"/"llm" forces that backend. An explicitly requested
    static layout is pinned so the LLM-retry policy leaves it alone.
    """
    if source:
        provider = _layout_backend(ctx, source)
        if not provider:
            ctx.log(f"[layout] no '{source}' backend configured")
            return None
    else:
        try:
            provider = ctx.providers.layout()
        except Exception as e:
            ctx.log(f"[layout] provider unavailable: {e}")
            return None
        if not provider:
            return None

    catalog = _load_pane_catalog(ctx)
    internal = {"scheduler", "config", "alerts"}
    context = {
        "pane_catalog": catalog,
        "looks": _load_looks(ctx),
        "available_feeds": [f for f in ctx.store.feeds()
                            if f not in internal
                            and not f.startswith("layout.")],
        "viewport": _VIEWPORTS.get(form_factor, {}),
        "alerts": (ctx.store.data("alerts") or {}).get("panes", {}),
    }
    doc = provider.get_layout(dashboard, form_factor, context)
    if not doc:
        return None
    meta = doc.pop("_meta", {})
    source_dict = {
        "provider": meta.get("provider", getattr(provider, "name", "layout")),
        "catalog_hash": _catalog_hash(catalog),
        "alerts_hash": _alerts_hash(ctx),
    }
    if source == "static":
        source_dict["pinned"] = True
    return (doc, source_dict)


def layout_form_factors(config) -> List[str]:
    """``[layout] form_factors``: the shapes of screen this dashboard is laid out for."""
    return [name.strip() for name in
            config.get("layout.form_factors", "landscape, portrait").split(",") if name.strip()]


def respool_layout(ctx: FeedContext, form_factor: Optional[str] = None,
                   source: Optional[str] = None):
    """Regenerate layout feed(s) immediately, optionally from one backend.

    Backs /api/refresh?feed=layout[.formfactor]&source=static|llm.
    Returns the list of form factors that respooled.
    """
    dashboard = ctx.config.get("dashboard.name", "dashboard")
    form_factors = [form_factor] if form_factor else layout_form_factors(ctx.config)
    done = []
    for ff in form_factors:
        result = _generate_layout(ctx, dashboard, ff, source)
        if result:
            doc, source_dict = result
            ctx.store.write(f"layout.{ff}", doc, source=source_dict)
            done.append(ff)
    ctx.log(f"[layout] respool source={source or 'chain'}: "
            f"{', '.join(done) or 'nothing produced'}")
    return done


def _make_layout_fetch(ctx: FeedContext, dashboard: str, form_factor: str, policy: _LayoutPolicy):
    def fetch():
        # A pinned layout whose file was written again is pinned as the file has it now
        shown = ctx.store.read(f"layout.{form_factor}") or {}
        again = (shown.get("source") or {}).get("pinned") and policy.file_says_otherwise(shown)
        return _generate_layout(ctx, dashboard, form_factor, "static" if again else None)
    return fetch


# =============================================================================
# Feed table
# =============================================================================

def _provider_available(getter) -> bool:
    try:
        return getter() is not None
    except Exception:
        return False


#: The names of the feeds deployment modules have added. The server answers
#: each at /api/<name> with its bare data, as it does for its own older feeds.
DEPLOYMENT_FEEDS = set()


def _add_deployment_feeds(ctx: FeedContext, add) -> None:
    """Feeds that are not part of this tree: ``[feeds] modules`` names Python
    modules, each with ``register_feeds(ctx, add)``.

    ``add`` is build_feeds' own: ``add(name, fetch, default_policy,
    inference=label(level, why), card=<its card's file>, **FeedSpec fields)``.
    A feed with no inference label, or with the name of one already registered,
    is refused. One with no card (docs/FEED_CARDS.md) is taken, and the log says so.
    A module that cannot be loaded or that raises is logged and left out: a
    deployment's fault must not take the dashboard's own feeds down with it.
    """
    import importlib

    listed = ctx.config.get("feeds.modules", "")
    names = ([m.strip() for m in listed.split(",") if m.strip()]
             if isinstance(listed, str) else [])
    def add_and_note(name, *args, **kwargs):
        add(name, *args, **kwargs)
        DEPLOYMENT_FEEDS.add(name)

    for module_name in names:
        try:
            module = importlib.import_module(module_name)
            module.register_feeds(ctx, add_and_note)
        except Exception as e:
            ctx.log(f"[spool] feeds module {module_name} left out: "
                    f"{type(e).__name__}: {e}")


def build_feeds(ctx: FeedContext, get_peplink_provider=None, tv_input=None,
                cast_mirror=None) -> List[FeedSpec]:
    """Build the feed table for this dashboard's configuration.

    Registration is gated on the *config*, not on whether a provider can be
    instantiated: the factory happily builds default chains for anything
    (education on the Airstream, location on the Canvas box), and a feed
    that isn't in the dashboard's config must not create background fetch
    traffic that the old per-request endpoints never generated.
    """
    feeds: List[FeedSpec] = []

    def configured(key: str) -> bool:
        return bool(ctx.config.get(key, ""))

    cards = getattr(ctx.store, "cards", None)

    def add(name, fetch, default_policy, inference=None, card=None, **kwargs):
        """Register a feed. ``inference`` says whether it needs a model
        (providers/inference.py); this tree's feeds take theirs from
        FEED_INFERENCE. A feed with neither is refused. ``card`` is the file of a
        deployment's own feed's card (providers/cards.py)."""
        inference = inference or FEED_INFERENCE.get(name)
        problem = (_inference_fault(inference.get("level"), inference.get("why"))
                   if isinstance(inference, dict) else "inference label missing")
        if problem:
            raise ValueError(f"feed {name!r}: {problem}")
        if any(f.name == name for f in feeds):
            raise ValueError(f"feed {name!r} is already registered")
        if card and cards:
            cards.add(card, feed=name)
            ctx.store.describe_again(name)
        feeds.append(FeedSpec(
            name=name,
            fetch=fetch,
            policy=ctx.policy(name, default_policy),
            inference=inference,
            **kwargs,
        ))

    # --- identity feed: written once at startup, not scheduled -------------
    dashboard_name = ctx.config.get("dashboard.name", "dashboard")
    family_name = ctx.config.get("dashboard.family_name", "")
    wall_default = ctx.config.get("camera-wall.default_cameras", "")
    itinerary = get_itinerary(ctx.config.get("itinerary.file", ""))
    ctx.store.write("config", {
        "dashboard": dashboard_name,
        "location_name": ctx.manual_location_name,
        "location_sub": ctx.manual_location_sub,
        # The welcome pane's greeting; a deployment's own, with no default
        "family_name": family_name if isinstance(family_name, str) else "",
        # Whether there is ever a trip plan (the itinerary feed): without one a
        # second display gives the plan's place to the weather
        "trip_plan": bool(itinerary),
        # The camera wall's cameras while nobody is moving; none by default
        "camera_wall_default": [name.strip() for name in wall_default.split(",") if name.strip()]
                               if isinstance(wall_default, str) else [],
    }, source={"provider": "config"})

    # --- motion/location (volatile, fast) -----------------------------------
    has_location = (configured("location.provider")
                    and _provider_available(ctx.providers.location))
    if has_location:
        # The first look comes before the first fix: look again soon
        add("gps", _make_gps_fetch(ctx), "time=5s", persist=False, failure_backoff=5)
        add("motion", _make_motion_fetch(ctx), "time=5s", persist=False, failure_backoff=5)

    # --- trip itinerary (a local file: cheap to look at every minute) --------
    if itinerary:
        add("itinerary", _make_itinerary_fetch(ctx, itinerary), "time=1m",
            persist=False, quiet=True)

    # --- hardware ------------------------------------------------------------
    if get_peplink_provider and get_peplink_provider():
        add("peplink", _make_peplink_fetch(get_peplink_provider),
            "time=15s", persist=False, failure_backoff=15)

    # The TV on the second display and its input (providers/hardware/cec)
    if tv_input:
        add("tv-input", tv_input.state, "time=10s", persist=False)

    # The Cast TVs that can mirror the second display (providers/hardware/cast)
    if cast_mirror:
        add("tv-cast", cast_mirror.look, "time=30s", persist=False)

    if configured("hardware.victron_provider"):
        add("victron", _make_victron_fetch(ctx), "time=5m")

    # --- weather (follows GPS, so gated on location being configured) --------
    if has_location and _provider_available(ctx.providers.weather):
        add("weather", _make_weather_fetch(ctx), "time=10m, distance=5mi")

    # --- location sweep (serialized: never two LLM-heavy fetches at once) ---
    # Gated on general internet, NOT the LLM box: after a travel day the home
    # VPN can lag Starlink/cellular by hours, and the sweep must not stay
    # pinned to the previous location. LLM-dependent steps degrade soft and
    # the scheduler re-runs a degraded envelope when the LLM comes back.
    def add_nearby_place(**kwargs):
        if has_location and configured("geocoding.provider"):
            add("nearby-place", _make_nearby_place_fetch(ctx),
                "time=12h, distance=0.25mi, motion=stopped",
                serialize_group="location", **kwargs)

    # The itinerary knows the hotel's name, no internet needed: get it before
    # the long activities search, or the welcome pane says "Loading..." until
    # that ends.
    if itinerary:
        add_nearby_place()

    if has_location and configured("poi.provider"):
        add("activities", _make_activities_fetch(ctx),
            "time=1h, distance=1mi, motion=stopped, daily=true",
            network_gate="internet", serialize_group="location")

    # --- the photo wall: up to poi.photo_wall_limit family photos, streamed --
    # Not in the location group: its fetch only lists the photos, and the
    # naming and captioning go on in a thread of its own (spool/area_photos).
    if (has_location and ctx.config.get_bool("poi.enable_photo_poi", False)
            and ctx.config.get_int("poi.photo_wall_limit", 0) > 0):
        from .area_photos import AreaPhotos, DEFAULT_POLICY, FEED
        wall = AreaPhotos(ctx)
        feeds.append(FeedSpec(
            name=FEED,
            fetch=wall.fetch,
            policy=wall.policy(ctx.policy(FEED, DEFAULT_POLICY)),
            network_gate="internet",
            failure_backoff=300,
            inference=FEED_INFERENCE[FEED],
        ))

    if has_location and configured("photo.provider"):
        add("photos", _make_photos_fetch(ctx),
            "time=30m, distance=1mi, motion=stopped, daily=true",
            network_gate="internet", serialize_group="location")

    if not itinerary:
        add_nearby_place(network_gate="internet")

    # --- airstream banner photos --------------------------------------------
    if configured("photo.airstream_sources"):
        add("airstream-photos", _make_airstream_photos_fetch(ctx), "time=24h")

    # --- education (Canvas dashboard) ----------------------------------------
    if configured("education.provider"):
        add("canvas", _make_canvas_fetch(ctx), "time=15m")
        add("school-calendar", _make_school_calendar_fetch(ctx), "time=6h")

    # --- feeds the deployment brings ([feeds] modules) ------------------------
    _add_deployment_feeds(ctx, add)

    # --- alerts (descriptive per-pane alerts derived from spooled data) ------
    # --- LLM path status (shown in the network pane when it is down) --------
    if ctx.secrets.get("openwebui.endpoint"):
        add("llm-status", lambda: dict(ctx.llm_status()),
            "time=1m", persist=False)

    from .alerts import evaluate_alerts, say_old_settings
    from providers.cards import Cards
    say_old_settings(ctx.config, ctx.log)
    alert_cards = None if cards else Cards(ctx.config, ctx.log)
    add("alerts",
        lambda: {"panes": evaluate_alerts(ctx.store, cards or alert_cards)},
        "time=1m", persist=False)

    # --- layouts (one feed per form factor) -----------------------------------
    layout_sources = ctx.config.get("layout.sources", "llm, static")
    wants_llm = "llm" in [s.strip() for s in layout_sources.split(",")]
    for form_factor in layout_form_factors(ctx.config):
        policy = _LayoutPolicy(ctx, wants_llm, dashboard_name, form_factor)
        feeds.append(FeedSpec(
            name=f"layout.{form_factor}",
            fetch=_make_layout_fetch(ctx, dashboard_name, form_factor, policy),
            policy=policy,
            inference=FEED_INFERENCE["layout"],
            # A model takes minutes over one: two at once and the location
            # sweep would hold every worker, and the position would stand still
            serialize_group="layout",
        ))

    _warm_providers(ctx, feeds)

    ctx.log(f"[spool] feeds registered: {', '.join(f.name for f in feeds)}")
    return feeds


def _warm_providers(ctx: FeedContext, feeds: List[FeedSpec]) -> None:
    """Instantiate the providers these feeds will use, on the main thread.

    Provider modules import lazily; letting the first imports happen inside
    concurrent scheduler workers can deadlock on Python's per-module import
    locks (seen with providers.education.* at startup). Warming here means
    fetch threads only ever touch already-imported, factory-cached instances.

    What no feed here uses is left alone: the factory would build a default
    chain for it, and say in the log what that lacks.
    """
    names = {feed.name for feed in feeds}
    warmups = {"layout": ctx.providers.layout, "llm": ctx.providers.llm}
    if "gps" in names:   # and with it every feed that follows the position
        for kind in ("location", "weather", "poi", "photo", "geocoding"):
            warmups[kind] = getattr(ctx.providers, kind)
    if "airstream-photos" in names:
        warmups["photo"] = ctx.providers.photo
    if "victron" in names:
        warmups["victron"] = lambda: ctx.providers.hardware("victron")
    if "canvas" in names:
        warmups["canvas"] = lambda: ctx.providers.education("canvas")
        warmups["school-calendar"] = lambda: ctx.providers.education("school-calendar")
    for name, getter in warmups.items():
        try:
            getter()
        except Exception as e:
            ctx.log(f"[spool] provider warmup {name}: {type(e).__name__}: {e}")
