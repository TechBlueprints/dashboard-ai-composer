"""
Google Places Geocoding Provider

Provides geocoding using Google Places API (New).
More accurate for business/POI names than standard geocoding.

Requires:
    - Google Cloud API key with Places API enabled
"""

import json
import time
import urllib.request
import urllib.parse
from typing import Optional, Dict
from ..interfaces import GeocodingProvider


def _log(msg: str) -> None:
    print(f"[google-places] {msg}", flush=True)


class GooglePlacesGeocodingProvider(GeocodingProvider):
    """Google Places API geocoding provider."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "A position's address, or a name's position, from a listing service."
        ),
    }

    def __init__(self, api_key: str = None):
        self.api_key = api_key
        self._base_url = "https://places.googleapis.com/v1"

    @property
    def name(self) -> str:
        return "google-places"

    def geocode(self, query: str, near_lat: Optional[float] = None,
                near_lon: Optional[float] = None) -> Optional[Dict]:
        """Convert place name to coordinates using Google Places Text Search.
        
        Args:
            query: Place name or address
            near_lat, near_lon: Optional coordinates to bias results
            
        Returns:
            Dict with lat, lon, formatted_address, place_id, additional details
        """
        if not self.api_key:
            _log(f"geocode {query!r} skipped — no api_key configured")
            return None

        url = f"{self._base_url}/places:searchText"
        
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": self.api_key,
            "X-Goog-FieldMask": (
                "places.id,places.displayName,places.formattedAddress,"
                "places.location,places.rating,places.userRatingCount,"
                "places.priceLevel,places.types,places.primaryType,"
                "places.nationalPhoneNumber,places.websiteUri"
            )
        }
        
        body = {
            "textQuery": query,
            "maxResultCount": 1,
        }
        
        # Add location bias if provided
        if near_lat is not None and near_lon is not None:
            body["locationBias"] = {
                "circle": {
                    "center": {"latitude": near_lat, "longitude": near_lon},
                    "radius": 50000.0  # 50km bias radius
                }
            }
        
        t0 = time.time()
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode(),
                headers=headers,
                method="POST"
            )

            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode())
            elapsed = time.time() - t0

            places = data.get("places", [])
            if not places:
                _log(f"geocode {query!r} → no results in {elapsed:.1f}s")
                return None

            place = places[0]
            location = place.get("location", {})
            result = {
                "lat": location.get("latitude"),
                "lon": location.get("longitude"),
                "formatted_address": place.get("formattedAddress", ""),
                "place_id": place.get("id"),
                "name": place.get("displayName", {}).get("text", ""),
                "rating": place.get("rating"),
                "user_rating_count": place.get("userRatingCount"),
                "price_level": place.get("priceLevel"),
                "types": place.get("types", []),
                "primary_type": place.get("primaryType"),
                "phone": place.get("nationalPhoneNumber"),
                "website": place.get("websiteUri"),
            }
            _log(f"geocode {query!r} → {result['name']!r} "
                 f"({result['lat']},{result['lon']}) "
                 f"[primary_type={result['primary_type']}] in {elapsed:.1f}s")
            return result

        except Exception as e:
            elapsed = time.time() - t0
            _log(f"geocode {query!r} FAILED in {elapsed:.1f}s — {type(e).__name__}: {e}")
            return None
    
    def reverse_geocode(self, lat: float, lon: float) -> Optional[str]:
        """Convert coordinates to location name using Google Geocoding API.

        Note: Uses the standard Geocoding API, not Places, for reverse geocoding.
        """
        if not self.api_key:
            _log(f"reverse_geocode {lat},{lon} skipped — no api_key")
            return None

        url = (
            f"https://maps.googleapis.com/maps/api/geocode/json"
            f"?latlng={lat},{lon}&key={self.api_key}"
        )

        t0 = time.time()
        try:
            req = urllib.request.Request(url)

            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode())
            elapsed = time.time() - t0

            if data.get("status") != "OK" or not data.get("results"):
                _log(f"reverse_geocode {lat:.5f},{lon:.5f} → "
                     f"status={data.get('status')!r} in {elapsed:.1f}s "
                     f"(error_message={data.get('error_message','')!r})")
                return None

            # Scan all results for the finest-grained name available.
            # Priority: neighborhood > sublocality > locality (city).
            # Google returns multiple results at different granularities;
            # the neighborhood component is often in a result further down the list.
            neighborhood = None
            city = None
            state = None

            for result in data["results"]:
                for comp in result.get("address_components", []):
                    types = comp.get("types", [])
                    if not neighborhood and "neighborhood" in types:
                        neighborhood = comp.get("long_name")
                    if not neighborhood and "sublocality_level_1" in types:
                        neighborhood = comp.get("long_name")
                    if not city and "locality" in types:
                        city = comp.get("long_name")
                    if not state and "administrative_area_level_1" in types:
                        state = comp.get("short_name")
                if neighborhood and city and state:
                    break

            # Return neighborhood as the primary name; caller gets city/state as fallback
            if neighborhood:
                _log(f"reverse_geocode {lat:.5f},{lon:.5f} → {neighborhood!r} "
                     f"(neighborhood, {elapsed:.1f}s)")
                return neighborhood
            if city and state:
                result = f"{city}, {state}"
                _log(f"reverse_geocode {lat:.5f},{lon:.5f} → {result!r} "
                     f"(city+state, {elapsed:.1f}s)")
                return result
            elif city:
                _log(f"reverse_geocode {lat:.5f},{lon:.5f} → {city!r} "
                     f"(city only, {elapsed:.1f}s)")
                return city

            # Fall back to formatted address
            fallback = data["results"][0].get("formatted_address", "").split(",")[0]
            _log(f"reverse_geocode {lat:.5f},{lon:.5f} → {fallback!r} "
                 f"(formatted_address fallback, {elapsed:.1f}s)")
            return fallback

        except Exception as e:
            elapsed = time.time() - t0
            _log(f"reverse_geocode {lat:.5f},{lon:.5f} FAILED in {elapsed:.1f}s — "
                 f"{type(e).__name__}: {e}")
            return None
