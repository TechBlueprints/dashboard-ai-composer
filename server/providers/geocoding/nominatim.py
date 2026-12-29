"""
Nominatim Geocoding Provider

Provides geocoding and reverse geocoding using OpenStreetMap's Nominatim API.
Free, no API key required, but has usage limits.

API Docs: https://nominatim.org/release-docs/latest/api/Overview/

Rate limit: Nominatim ToS requires max 1 request/second from a single IP.
This provider enforces that with a module-level rate limiter and caches
results in memory to avoid redundant calls.

Logging: all log lines are tagged [nominatim] (queries, cache, latency,
errors) so `journalctl | grep '\\[nominatim\\]'` shows the full trace.
"""

import json
import time
import threading
import urllib.request
import urllib.parse
from typing import Optional, Dict, Tuple
from ..interfaces import GeocodingProvider


def _log(msg: str) -> None:
    print(f"[nominatim] {msg}", flush=True)


# Module-level rate limiter — shared across all NominatimProvider instances
# so concurrent POI pipeline fetches don't race each other.
_rate_lock = threading.Lock()
_last_request_time: float = 0.0
_MIN_INTERVAL = 1.1  # seconds between requests (slightly over 1s to be safe)

# Module-level result cache — avoids re-geocoding the same place name.
# Value is (result, expires_at_epoch). TTL means a transient None result
# doesn't poison the cache forever — at most _MISS_TTL_SECONDS until retry.
_geocode_cache: Dict[str, Tuple[Optional[Dict], float]] = {}
_reverse_cache: Dict[str, Tuple[Optional[str], float]] = {}
_cache_lock = threading.Lock()

_HIT_TTL_SECONDS = 24 * 60 * 60     # 1 day — names at a given coord don't change often
_MISS_TTL_SECONDS = 5 * 60          # 5 min — transient failures self-heal


def _rate_limited_sleep():
    """Block until it's safe to make the next Nominatim request."""
    global _last_request_time
    with _rate_lock:
        now = time.time()
        elapsed = now - _last_request_time
        if elapsed < _MIN_INTERVAL:
            wait = _MIN_INTERVAL - elapsed
            _log(f"rate-limit sleep {wait:.1f}s (1 req/s ToS)")
            time.sleep(wait)
        _last_request_time = time.time()


def _cache_get(cache: dict, key: str) -> Tuple[bool, object]:
    """(hit, value) — expired entries return (False, None)."""
    with _cache_lock:
        entry = cache.get(key)
        if entry is None:
            return False, None
        value, expires_at = entry
        if time.time() >= expires_at:
            _log(f"cache EXPIRED key={key!r} (was={value!r})")
            return False, None
        ttl_left = expires_at - time.time()
        kind = "pos" if value else "neg"
        _log(f"cache HIT ({kind}) key={key!r} → {value!r} (TTL left {ttl_left:.0f}s)")
        return True, value


def _cache_put(cache: dict, key: str, value) -> None:
    ttl = _HIT_TTL_SECONDS if value else _MISS_TTL_SECONDS
    with _cache_lock:
        cache[key] = (value, time.time() + ttl)
    kind = "pos" if value else "neg"
    _log(f"cache PUT ({kind}) key={key!r} → {value!r} (TTL {ttl}s)")


class NominatimProvider(GeocodingProvider):
    """OpenStreetMap Nominatim geocoding provider (free, no API key).

    Enforces the Nominatim ToS rate limit (1 req/sec) and caches results
    in memory to avoid hammering the API during multi-category POI fetches.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "A position's address, or a name's position, from the map."
        ),
    }

    def __init__(self, base_url: str = None, user_agent: str = None):
        """Initialize Nominatim provider.

        Args:
            base_url: Nominatim server URL. Defaults to public server.
            user_agent: Required by Nominatim TOS.
        """
        self._base_url = base_url or "https://nominatim.openstreetmap.org"
        self._user_agent = user_agent or "AirstreamDashboard/1.0 (family travel dashboard)"

    @property
    def name(self) -> str:
        return "nominatim"

    def _fetch(self, endpoint: str, params: Dict, timeout: int = 10) -> Optional[Dict]:
        """Fetch from Nominatim API with rate limiting."""
        _rate_limited_sleep()

        query = urllib.parse.urlencode(params)
        url = f"{self._base_url}/{endpoint}?{query}"

        t0 = time.time()
        try:
            req = urllib.request.Request(url)
            req.add_header("User-Agent", self._user_agent)

            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode()
                elapsed = time.time() - t0
                _log(f"{endpoint}: HTTP {resp.status} in {elapsed:.1f}s "
                     f"({len(body)} bytes)")
                return json.loads(body)
        except Exception as e:
            elapsed = time.time() - t0
            _log(f"{endpoint}: FAILED in {elapsed:.1f}s — {type(e).__name__}: {e}")
            return None

    def geocode(self, query: str, near_lat: Optional[float] = None,
                near_lon: Optional[float] = None) -> Optional[Dict]:
        """Convert address/place name to coordinates.

        Results are cached in memory to avoid re-geocoding the same place.

        Args:
            query: Address or place name
            near_lat, near_lon: Optional coordinates to bias results

        Returns:
            Dict with lat, lon, formatted_address, place_id
        """
        cache_key = f"{query}|{near_lat:.3f},{near_lon:.3f}" if near_lat else query
        hit, cached = _cache_get(_geocode_cache, cache_key)
        if hit:
            return cached

        _log(f"geocode {query!r} (near={near_lat},{near_lon})")
        params = {
            "q": query,
            "format": "json",
            "limit": 1,
            "addressdetails": 1,
        }

        # Add location bias if provided
        if near_lat is not None and near_lon is not None:
            params["viewbox"] = f"{near_lon - 0.5},{near_lat + 0.5},{near_lon + 0.5},{near_lat - 0.5}"
            params["bounded"] = 0  # Prefer but don't require results in viewbox

        result = self._fetch("search", params)

        if not result or not isinstance(result, list) or len(result) == 0:
            _log(f"geocode {query!r} → no results")
            _cache_put(_geocode_cache, cache_key, None)
            return None

        place = result[0]

        geocoded = {
            "lat": float(place.get("lat", 0)),
            "lon": float(place.get("lon", 0)),
            "formatted_address": place.get("display_name", ""),
            "place_id": place.get("osm_id"),
            "type": place.get("type"),
            "class": place.get("class"),
        }
        _log(f"geocode {query!r} → "
             f"({geocoded['lat']:.5f},{geocoded['lon']:.5f}) "
             f"[{geocoded.get('class')}/{geocoded.get('type')}]")
        _cache_put(_geocode_cache, cache_key, geocoded)
        return geocoded

    def reverse_geocode(self, lat: float, lon: float) -> Optional[str]:
        """Convert coordinates to location name.

        Returns a formatted location string like "Quarry City, Vermont"
        """
        cache_key = f"{lat:.4f},{lon:.4f}"
        hit, cached = _cache_get(_reverse_cache, cache_key)
        if hit:
            return cached

        _log(f"reverse_geocode {lat:.5f},{lon:.5f} (zoom=10/city)")
        params = {
            "lat": lat,
            "lon": lon,
            "format": "json",
            "zoom": 10,  # City-level detail
        }

        result = self._fetch("reverse", params)

        if not result or "error" in result:
            err = result.get("error") if isinstance(result, dict) else "no response"
            _log(f"reverse_geocode → None ({err})")
            _cache_put(_reverse_cache, cache_key, None)
            return None

        address = result.get("address", {})

        # Try different address components for a nice location name
        city = (
            address.get("city") or
            address.get("town") or
            address.get("village") or
            address.get("hamlet") or
            address.get("municipality") or
            address.get("county")
        )
        state = address.get("state")

        if city and state:
            location = f"{city}, {state}"
        elif city:
            location = city
        elif state:
            location = state
        else:
            location = result.get("display_name", "").split(",")[0]

        _log(f"reverse_geocode → {location!r} (city={city!r} state={state!r})")
        _cache_put(_reverse_cache, cache_key, location)
        return location

    def reverse_geocode_neighbourhood(self, lat: float, lon: float) -> Optional[str]:
        """Convert coordinates to the finest-grained named area (neighbourhood).

        Uses zoom=15 to get neighbourhood-level detail. Returns the
        neighbourhood/suburb/quarter name if Nominatim has one for the
        location, otherwise falls back to the city-level reverse_geocode.

        Separate from reverse_geocode() because the activities pipeline
        wants city+state ("Alder Bend City, Vermont") while the welcome slide
        wants the most specific local name (the neighbourhood).
        """
        cache_key = f"nbhd|{lat:.4f},{lon:.4f}"
        hit, cached = _cache_get(_reverse_cache, cache_key)
        if hit:
            return cached

        _log(f"reverse_geocode_neighbourhood {lat:.5f},{lon:.5f} (zoom=15)")
        params = {
            "lat": lat,
            "lon": lon,
            "format": "json",
            "addressdetails": 1,
            "zoom": 15,
        }

        result = self._fetch("reverse", params)
        if not result or "error" in result:
            err = result.get("error") if isinstance(result, dict) else "no response"
            _log(f"reverse_geocode_neighbourhood → fallback to city-level ({err})")
            location = self.reverse_geocode(lat, lon)
            _cache_put(_reverse_cache, cache_key, location)
            return location

        address = result.get("address", {})
        neighbourhood = (
            address.get("neighbourhood")
            or address.get("suburb")
            or address.get("quarter")
        )

        if neighbourhood:
            _log(f"reverse_geocode_neighbourhood → {neighbourhood!r}")
            location = neighbourhood
        else:
            _log("reverse_geocode_neighbourhood → no nbhd tag; "
                 "falling back to city-level")
            location = self.reverse_geocode(lat, lon)
        _cache_put(_reverse_cache, cache_key, location)
        return location
