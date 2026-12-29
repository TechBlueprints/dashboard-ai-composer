"""
Google Places POI Provider.

Uses the Google Places API (New) for POI discovery and enrichment.
Provides both search and enrich capabilities.
"""

import json
import urllib.request
from typing import Optional, List, Dict

from .base import BasePOIProvider


class GooglePlacesProvider(BasePOIProvider):
    """Google Places API POI provider.
    
    Provides POI discovery via Nearby Search and Text Search,
    plus enrichment with ratings, reviews, photos, and details.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Places from a listing service, by type and distance."
        ),
    }
    
    BASE_URL = "https://places.googleapis.com/v1"
    
    # Map our categories to Google place types
    CATEGORY_TYPES = {
        "restaurant": ["restaurant", "cafe", "bakery", "bar"],
        "outdoor": ["park", "hiking_area", "campground", "national_park"],
        "museum": ["museum", "art_gallery", "library"],
        "kids": ["amusement_park", "zoo", "aquarium", "playground"],
        "unique": ["tourist_attraction", "point_of_interest", "landmark"],
    }
    
    def __init__(self, api_key: Optional[str] = None):
        """Initialize Google Places provider.
        
        Args:
            api_key: Google Cloud API key with Places API enabled
        """
        self.api_key = api_key
    
    @property
    def name(self) -> str:
        return "google-places"
    
    def supports_category(self, category: str) -> bool:
        """Google Places supports most categories."""
        return category in self.CATEGORY_TYPES
    
    def search(self, lat: float, lon: float, category: str,
               radius_meters: int = 40000, limit: int = 20) -> List[Dict]:
        """Search for POIs using Google Places Nearby Search."""
        if not self.api_key:
            return []
        
        place_types = self.CATEGORY_TYPES.get(category, ["point_of_interest"])
        
        try:
            url = f"{self.BASE_URL}/places:searchNearby"
            
            headers = {
                "Content-Type": "application/json",
                "X-Goog-Api-Key": self.api_key,
                "X-Goog-FieldMask": (
                    "places.id,places.displayName,places.location,"
                    "places.rating,places.userRatingCount,places.priceLevel,"
                    "places.types,places.formattedAddress"
                )
            }
            
            body = {
                "locationRestriction": {
                    "circle": {
                        "center": {"latitude": lat, "longitude": lon},
                        "radius": min(radius_meters, 50000)  # Max 50km
                    }
                },
                "includedTypes": place_types,
                "maxResultCount": min(limit, 20),  # API limit
            }
            
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode(),
                headers=headers,
                method="POST"
            )
            
            with urllib.request.urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read().decode())
            
            pois = []
            for place in result.get("places", []):
                location = place.get("location", {})
                if not location.get("latitude") or not location.get("longitude"):
                    continue
                
                poi = self._make_poi(
                    name=place.get("displayName", {}).get("text", ""),
                    lat=location["latitude"],
                    lon=location["longitude"],
                    category=category,
                    center_lat=lat,
                    center_lon=lon,
                    stars=place.get("rating"),
                    review_count=place.get("userRatingCount", 0),
                    google_place_id=place.get("id"),
                    address=place.get("formattedAddress", ""),
                )
                
                # Convert price level
                price_level = place.get("priceLevel")
                if price_level:
                    price_map = {
                        "PRICE_LEVEL_FREE": 0,
                        "PRICE_LEVEL_INEXPENSIVE": 1,
                        "PRICE_LEVEL_MODERATE": 2,
                        "PRICE_LEVEL_EXPENSIVE": 3,
                        "PRICE_LEVEL_VERY_EXPENSIVE": 4,
                    }
                    poi["price_level"] = price_map.get(price_level, 2)
                
                pois.append(poi)
            
            return pois

        except Exception as e:
            print(f"[google-places-poi] search failed: "
                  f"{type(e).__name__}: {e}", flush=True)
            return []
    
    def enrich(self, poi: Dict, lat: Optional[float] = None,
               lon: Optional[float] = None) -> Dict:
        """Enrich a POI with Google Places data.
        
        Searches for the place by name and adds ratings, address, etc.
        """
        if not self.api_key:
            return poi
        
        name = poi.get("name", "")
        if not name:
            return poi
        
        # Use POI coordinates if available
        poi_lat = poi.get("lat") or lat
        poi_lon = poi.get("lon") or lon
        
        try:
            place_data = self._search_place(name, poi_lat, poi_lon)
            if not place_data:
                return poi
            
            # Add enrichment data
            if place_data.get("rating") and not poi.get("stars"):
                poi["stars"] = place_data["rating"]
            if place_data.get("userRatingCount") and not poi.get("review_count"):
                poi["review_count"] = place_data["userRatingCount"]
            if place_data.get("priceLevel") and not poi.get("price_level"):
                price_map = {
                    "PRICE_LEVEL_FREE": 0,
                    "PRICE_LEVEL_INEXPENSIVE": 1,
                    "PRICE_LEVEL_MODERATE": 2,
                    "PRICE_LEVEL_EXPENSIVE": 3,
                    "PRICE_LEVEL_VERY_EXPENSIVE": 4,
                }
                poi["price_level"] = price_map.get(place_data["priceLevel"], 2)
            
            if not poi.get("address"):
                poi["address"] = place_data.get("formattedAddress", "")
            if not poi.get("phone"):
                poi["phone"] = place_data.get("nationalPhoneNumber", "")
            if not poi.get("website"):
                poi["website"] = place_data.get("websiteUri", "")
            
            # Store Google Place ID for future lookups
            if place_data.get("id") and not poi.get("google_place_id"):
                poi["google_place_id"] = place_data["id"]
            
            # Update coordinates if not present
            location = place_data.get("location", {})
            if not poi.get("lat") and location.get("latitude"):
                poi["lat"] = location["latitude"]
            if not poi.get("lon") and location.get("longitude"):
                poi["lon"] = location["longitude"]
            
            return poi

        except Exception as e:
            print(f"[google-places-poi] enrich({poi.get('name','?')!r}) failed: "
                  f"{type(e).__name__}: {e}", flush=True)
            return poi
    
    def _search_place(self, name: str, lat: Optional[float],
                      lon: Optional[float]) -> Optional[Dict]:
        """Search for a place by name and location."""
        url = f"{self.BASE_URL}/places:searchText"
        
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": self.api_key,
            "X-Goog-FieldMask": (
                "places.id,places.displayName,places.formattedAddress,"
                "places.location,places.rating,places.userRatingCount,"
                "places.priceLevel,places.nationalPhoneNumber,places.websiteUri,"
                "places.photos,places.reviews,places.editorialSummary"
            )
        }
        
        body = {
            "textQuery": name,
            "maxResultCount": 1,
        }
        
        if lat and lon:
            body["locationBias"] = {
                "circle": {
                    "center": {"latitude": lat, "longitude": lon},
                    "radius": 5000.0
                }
            }
        
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode(),
                headers=headers,
                method="POST"
            )
            
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode())
            
            places = data.get("places", [])
            return places[0] if places else None

        except Exception as e:
            print(f"[google-places-poi] _search_place({name!r}) failed: "
                  f"{type(e).__name__}: {e}", flush=True)
            return None
    
    def get_reviews(self, place_id: str, limit: int = 5) -> Optional[List[str]]:
        """Get reviews for a place by Google Place ID."""
        if not self.api_key or not place_id:
            return None
        
        url = f"{self.BASE_URL}/places/{place_id}"
        
        headers = {
            "X-Goog-Api-Key": self.api_key,
            "X-Goog-FieldMask": "reviews,editorialSummary"
        }
        
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode())
            
            reviews = []
            
            # Include editorial summary if available
            editorial = data.get("editorialSummary", {}).get("text")
            if editorial:
                reviews.append(f"[Editorial] {editorial}")
            
            # Get user reviews
            for review in data.get("reviews", [])[:limit]:
                text = review.get("text", {}).get("text", "")
                if text and len(text) > 20:
                    reviews.append(text[:300])
            
            return reviews if reviews else None

        except Exception as e:
            print(f"[google-places-poi] get_reviews({place_id}) failed: "
                  f"{type(e).__name__}: {e}", flush=True)
            return None
