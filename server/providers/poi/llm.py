"""
LLM-based POI Provider.

Uses a language model to suggest points of interest for a location.
The LLM generates suggestions which are then geocoded to get real coordinates.
"""

import json
from typing import Optional, List, Dict

from .base import BasePOIProvider


class LLMPOIProvider(BasePOIProvider):
    """POI provider that uses an LLM to suggest places.
    
    Generates POI suggestions using AI, then geocodes them
    to verify they exist and get accurate coordinates.
    
    Args:
        llm_provider: An LLMProvider instance to use for generation
        geocoding_provider: Optional GeocodingProvider for coordinate lookup
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": (
            "It asks a model to suggest places, and does nothing else."
        ),
    }
    
    def __init__(self, llm_provider=None, geocoding_provider=None):
        """Initialize LLM POI provider.
        
        Args:
            llm_provider: LLMProvider to use for generation
            geocoding_provider: GeocodingProvider for coordinate verification
        """
        self._llm = llm_provider
        self._geocoding = geocoding_provider
    
    @property
    def name(self) -> str:
        return "llm"
    
    def search(self, lat: float, lon: float, category: str,
               radius_meters: int = 40000, limit: int = 10) -> List[Dict]:
        """Search for POIs by asking the LLM for suggestions.
        
        The LLM generates place names, which are then geocoded
        to get real coordinates and verify they exist.
        """
        if not self._llm:
            return []
        
        category_config = self.get_category_config(category)
        radius_miles = radius_meters / 1609.34
        
        # Build prompt for the LLM
        prompt = self._build_prompt(lat, lon, category, category_config, radius_miles, limit)
        
        try:
            # Get suggestions from LLM
            result = self._llm.complete_json(prompt, timeout=600)
            
            if not result:
                return []
            
            # Handle both list format and {"activities": [...]} format
            suggestions = result
            if isinstance(result, dict):
                suggestions = result.get("activities") or result.get("places") or result.get("results") or []
            
            if not isinstance(suggestions, list):
                return []
            
            # Process and geocode suggestions
            pois = []
            for item in suggestions[:limit * 2]:  # Get extra in case some fail geocoding
                poi = self._process_suggestion(item, lat, lon, category, radius_miles)
                if poi:
                    pois.append(poi)
                    if len(pois) >= limit:
                        break
            
            return pois

        except Exception as e:
            print(f"[poi-llm] suggestions failed: {type(e).__name__}: {e}", flush=True)
            return []
    
    def _build_prompt(self, lat: float, lon: float, category: str,
                      category_config: dict, radius_miles: float, limit: int) -> str:
        """Build the LLM prompt for POI suggestions."""
        
        category_descriptions = {
            "restaurant": "family-friendly restaurants, cafes, and local eateries",
            "outdoor": "parks, trails, nature areas, and outdoor recreation spots",
            "kids": "kid-friendly attractions like zoos, aquariums, playgrounds, and amusement parks",
            "museum": "museums, galleries, science centers, and educational attractions",
            "unique": "unique local attractions, landmarks, and must-see spots"
        }
        
        desc = category_descriptions.get(category, f"{category} places")
        
        return f"""Suggest {limit} {desc} near GPS coordinates {lat}, {lon}.

Requirements:
- Real places that actually exist (no made-up names)
- Within {int(radius_miles)} miles of the coordinates
- Family-friendly (suitable for children)
- Local favorites preferred over national chains
- NO cemeteries, churches, or houses of worship

Return ONLY a valid JSON array with this format:
[
  {{"name": "Actual Place Name", "description": "Brief reason to visit (1 sentence)", "type": "{category}"}},
  ...
]

Return exactly {limit} items. No markdown, no explanation, just the JSON array."""
    
    def _process_suggestion(self, item: dict, center_lat: float, center_lon: float,
                           category: str, max_radius_miles: float) -> Optional[Dict]:
        """Process a single LLM suggestion into a POI dict.
        
        Geocodes the suggestion to verify it exists and get coordinates.
        """
        name = item.get("name", "")
        if not name or len(name) < 3:
            return None
        
        description = item.get("description") or item.get("why") or ""
        
        # Check if LLM provided coordinates
        poi_lat = item.get("lat")
        poi_lon = item.get("lon")
        coords_from_llm = bool(poi_lat and poi_lon)
        
        # If no coordinates or we have a geocoding provider, try to verify/get coords
        if self._geocoding and (not coords_from_llm or True):  # Always try geocoding for accuracy
            try:
                result = self._geocoding.geocode(name, near_lat=center_lat, near_lon=center_lon)
                if result and result.get("lat") and result.get("lon"):
                    poi_lat = result["lat"]
                    poi_lon = result["lon"]
                    coords_from_llm = False

                    # Use geocoded address if available
                    if result.get("formatted_address"):
                        # Could add address to POI
                        pass
            except Exception as e:
                print(f"[poi-llm] geocode({name!r}) raised "
                      f"{type(e).__name__}: {e}; using LLM coords if any", flush=True)
        
        # If we still don't have coordinates, skip this suggestion
        if not poi_lat or not poi_lon:
            return None
        
        # Calculate distance and check if within radius
        from math import radians, sin, cos, sqrt, atan2
        R = 3959  # Earth radius in miles
        
        lat1, lon1 = radians(center_lat), radians(center_lon)
        lat2, lon2 = radians(poi_lat), radians(poi_lon)
        
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        
        a = sin(dlat/2)**2 + cos(lat1) * cos(lat2) * sin(dlon/2)**2
        c = 2 * atan2(sqrt(a), sqrt(1-a))
        distance_miles = R * c
        
        if distance_miles > max_radius_miles:
            return None
        
        return self._make_poi(
            name=name,
            lat=poi_lat,
            lon=poi_lon,
            category=category,
            center_lat=center_lat,
            center_lon=center_lon,
            description=description,
            description_ai_generated=True,
            coords_ai_generated=coords_from_llm,
        )
