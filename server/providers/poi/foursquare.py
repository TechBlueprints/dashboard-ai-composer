"""
Foursquare Places API v3 Provider.

Discovery and enrichment for local businesses and attractions.
Free tier: 1,000 API calls/day.
API key: https://foursquare.com/developer (free, create a Places project)
"""

import json
import urllib.request
import urllib.parse
from typing import Optional, List, Dict

from .base import BasePOIProvider


# Foursquare v3 category IDs — currently DISABLED for all categories.
#
# After migrating to the new Places API endpoint (places-api.foursquare.com),
# the category filter appears to be non-functional: searches return nearby places
# regardless of the category parameter, mixing restaurants, grocery stores,
# hardware stores, and hiking trails into every category.
#
# Until the correct category IDs / filter behavior for the new API are verified,
# Foursquare is disabled so it doesn't contaminate OSM + Yelp + LLM results.
# To re-enable: add the verified category IDs back and set supports_category()
# to return True for those categories again.
FSQ_CATEGORIES: dict = {}  # empty = no categories supported

# Fields to request on every search/lookup (new API uses fsq_place_id, top-level lat/lon)
# Note: "description" not available in new Places API; category names serve as fallback
_FIELDS = "fsq_place_id,name,latitude,longitude,location,categories"


class FoursquareProvider(BasePOIProvider):
    """Foursquare Places API v3 provider.

    Used for both discovery (search) and enrichment (verify + describe).
    Particularly strong for restaurants and local businesses.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Places from a listing service, by category and distance."
        ),
    }

    # New FSQ Places API (migrated from api.foursquare.com/v3 which was deprecated 2026-05-15)
    SEARCH_URL = "https://places-api.foursquare.com/places/search"

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key

    @property
    def name(self) -> str:
        return "foursquare"

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "X-Places-Api-Version": "2025-06-17",
        }

    def _fetch(self, params: dict) -> Optional[dict]:
        """GET the Places search endpoint with given params."""
        try:
            qs = urllib.parse.urlencode(params)
            req = urllib.request.Request(
                f"{self.SEARCH_URL}?{qs}",
                headers=self._headers()
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode())
        except Exception as e:
            print(f"[foursquare] _get failed: {type(e).__name__}: {e}", flush=True)
            return None

    def supports_category(self, category: str) -> bool:
        return bool(self.api_key) and category in FSQ_CATEGORIES

    def search(self, lat: float, lon: float, category: str,
               radius_meters: int = 40000, limit: int = 20) -> List[Dict]:
        """Search for places by category near a location."""
        if not self.api_key:
            return []

        data = self._fetch({
            "ll": f"{lat},{lon}",
            "radius": min(radius_meters, 100000),
            "categories": FSQ_CATEGORIES.get(category, ""),
            "limit": min(limit, 50),
            "fields": _FIELDS,
            "sort": "DISTANCE",
        })
        if not data:
            return []

        pois = []
        for place in data.get("results", []):
            # New API: lat/lon at top level; location{} has address only
            venue_lat = place.get("latitude")
            venue_lon = place.get("longitude")
            if not venue_lat or not venue_lon:
                continue

            loc = place.get("location", {})
            cats_str = ", ".join(c.get("name", "") for c in place.get("categories", []))
            address = loc.get("formatted_address") or ", ".join(filter(None, [
                loc.get("address", ""),
                loc.get("locality", ""),
                loc.get("region", ""),
            ]))

            poi = self._make_poi(
                name=place.get("name", ""),
                lat=venue_lat,
                lon=venue_lon,
                category=category,
                center_lat=lat,
                center_lon=lon,
                foursquare_id=place.get("fsq_place_id"),  # renamed in new API
                description=place.get("description") or cats_str,
                address=address,
                coords_ai_generated=False,
                geocoded=True,
            )
            # Store raw Foursquare category names for downstream filtering
            poi["foursquare_categories"] = [c.get("name", "") for c in place.get("categories", [])]
            pois.append(poi)

        return pois

    def enrich(self, poi: Dict, lat: Optional[float] = None,
               lon: Optional[float] = None) -> Dict:
        """Search Foursquare by name near the POI's coordinates.

        If a match is found within 5 km:
        - Overwrites coordinates with the verified position
        - Adds description, address, foursquare_id
        - Sets foursquare_verified = True (or False if no match)

        This acts as a light existence check: if Foursquare can't find it,
        the place probably doesn't exist or the LLM got the name wrong.
        """
        if not self.api_key:
            return poi

        # Skip if already verified by Foursquare or has a rich description
        if poi.get("foursquare_id") or poi.get("foursquare_verified") is not None:
            return poi

        name = poi.get("name", "")
        poi_lat = poi.get("lat") or lat
        poi_lon = poi.get("lon") or lon
        if not name or not poi_lat or not poi_lon:
            return poi

        data = self._fetch({
            "query": name,
            "ll": f"{poi_lat},{poi_lon}",
            "radius": 5000,   # 5 km — if it's not here it's wrong
            "limit": 1,
            "fields": _FIELDS,
        })

        if not data:
            return poi

        results = data.get("results", [])
        if not results:
            poi["foursquare_verified"] = False
            return poi

        place = results[0]
        loc = place.get("location", {})

        poi["foursquare_id"] = place.get("fsq_place_id")  # renamed in new API
        poi["foursquare_verified"] = True

        # Overwrite with Foursquare-verified coordinates (now at top level)
        fsq_lat = place.get("latitude")
        fsq_lon = place.get("longitude")
        if fsq_lat and fsq_lon:
            poi["lat"] = fsq_lat
            poi["lon"] = fsq_lon
            poi["coords_ai_generated"] = False
            poi["geocoded"] = True

        if place.get("description"):
            poi["description"] = place["description"]

        if not poi.get("address"):
            addr = loc.get("formatted_address") or ", ".join(filter(None, [
                loc.get("address", ""),
                loc.get("locality", ""),
                loc.get("region", ""),
            ]))
            if addr:
                poi["address"] = addr

        return poi
