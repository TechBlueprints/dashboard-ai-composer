"""
OpenTripMap POI Provider.

Discovery and enrichment for tourist attractions, natural features,
historic sites, and cultural places.

Free API key: https://opentripmap.com/product
Not suited for restaurants — use Foursquare for businesses.
"""

import json
import urllib.request
import urllib.parse
from typing import Optional, List, Dict

from .base import BasePOIProvider


# OpenTripMap "kinds" per POI category.
# Full taxonomy: https://opentripmap.com/catalog
OTM_KINDS = {
    "outdoor":  "natural,parks,nature_reserves,water,beaches",
    "museum":   "museums,cultural,historic,interesting_places",
    "unique":   "interesting_places,historic,natural,cultural",
    "kids":     "amusements,cultural,zoos",
    # restaurants intentionally omitted — OTM has poor restaurant coverage
}

# Minimum OTM rating to include (0–3 stars; 2 = notable)
_MIN_RATE = 1


class OpenTripMapProvider(BasePOIProvider):
    """OpenTripMap POI provider.

    Best for outdoor, museum, and unique categories in areas where OSM
    coverage is sparse. Each place returned has a stable `xid` identifier
    that can be used later to fetch a Wikipedia-sourced description.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Places from a listing service, by kind and distance."
        ),
    }

    BASE_URL = "https://api.opentripmap.com/0.1/en/places"

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key

    @property
    def name(self) -> str:
        return "opentripmap"

    def supports_category(self, category: str) -> bool:
        return bool(self.api_key) and category in OTM_KINDS

    def _get(self, path: str, params: dict) -> Optional[any]:
        """GET an OTM endpoint, appending the API key."""
        try:
            params["apikey"] = self.api_key
            qs = urllib.parse.urlencode(params)
            req = urllib.request.Request(
                f"{self.BASE_URL}/{path}?{qs}",
                headers={"Accept": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode())
        except Exception as e:
            print(f"[opentripmap] _get({path}) failed: "
                  f"{type(e).__name__}: {e}", flush=True)
            return None

    def search(self, lat: float, lon: float, category: str,
               radius_meters: int = 40000, limit: int = 20) -> List[Dict]:
        """Search for places by category near a location."""
        if not self.api_key:
            return []

        kinds = OTM_KINDS.get(category, "")
        if not kinds:
            return []

        places = self._get("radius", {
            "radius": min(radius_meters, 200000),
            "lon": lon,
            "lat": lat,
            "kinds": kinds,
            "limit": min(limit, 500),
            "rate": _MIN_RATE,
            "format": "json",
        })
        if not places:
            return []

        pois = []
        for place in places[:limit]:
            point = place.get("point", {})
            venue_lat = point.get("lat")
            venue_lon = point.get("lon")
            name = (place.get("name") or "").strip()

            if not venue_lat or not venue_lon or not name:
                continue

            poi = self._make_poi(
                name=name,
                lat=venue_lat,
                lon=venue_lon,
                category=category,
                center_lat=lat,
                center_lon=lon,
                opentripmap_xid=place.get("xid"),
                opentripmap_kinds=place.get("kinds", ""),
                coords_ai_generated=False,
                geocoded=True,
            )
            pois.append(poi)

        return pois

    def enrich(self, poi: Dict, lat: Optional[float] = None,
               lon: Optional[float] = None) -> Dict:
        """Fetch a Wikipedia-sourced description for POIs that have an xid."""
        if not self.api_key:
            return poi

        xid = poi.get("opentripmap_xid")
        if not xid:
            return poi

        # Don't overwrite a good description already present
        if poi.get("description") and len(poi.get("description", "")) > 80:
            return poi

        details = self._get(f"xid/{xid}", {})
        if not details:
            return poi

        # OTM details can have wikipedia extracts or an info.descr field
        text = None
        wp = details.get("wikipedia_extracts") or {}
        if isinstance(wp, dict):
            text = wp.get("text") or wp.get("html")
        if not text:
            info = details.get("info") or {}
            text = info.get("descr")

        if text and len(text.strip()) > 20:
            # Strip HTML tags if present
            import re
            text = re.sub(r"<[^>]+>", "", text).strip()
            # Trim to a reasonable description length
            if len(text) > 500:
                text = text[:500].rsplit(" ", 1)[0] + "…"
            poi["description"] = text
            poi["description_source"] = "opentripmap"

        return poi
