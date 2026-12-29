"""
Google Places Photo Provider.

Uses the Google Places API (New) for venue photos.
"""

import json
import urllib.request
from typing import Optional

from ..failures import say
from .base import BasePhotoProvider


class GooglePlacesProvider(BasePhotoProvider):
    """Google Places API photo provider.
    
    Uses the Places API (New) for high-quality venue photos.
    Best for restaurants, businesses, and well-known landmarks.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "The photos a listing service holds for a place."
        ),
    }
    
    API_URL = "https://places.googleapis.com/v1/places:searchText"
    
    def __init__(self, api_key: Optional[str] = None):
        """Initialize Google Places provider.
        
        Args:
            api_key: Google API key with Places API enabled
        """
        self.api_key = api_key
    
    @property
    def name(self) -> str:
        return "google-places"
    
    def search(self, query: str, lat: Optional[float] = None,
               lon: Optional[float] = None, category: Optional[str] = None) -> Optional[str]:
        """Search Google Places for a venue photo."""
        if not self.api_key:
            return None
        
        try:
            headers = {
                "Content-Type": "application/json",
                "X-Goog-Api-Key": self.api_key,
                "X-Goog-FieldMask": "places.id,places.displayName,places.photos"
            }
            
            body = {
                "textQuery": query,
                "maxResultCount": 1
            }
            
            # Add location bias if we have coordinates
            if lat and lon:
                body["locationBias"] = {
                    "circle": {
                        "center": {"latitude": lat, "longitude": lon},
                        "radius": 5000.0
                    }
                }
            
            req = urllib.request.Request(
                self.API_URL,
                data=json.dumps(body).encode(),
                headers=headers,
                method="POST"
            )
            
            with urllib.request.urlopen(req, timeout=5) as response:
                result = json.loads(response.read().decode())
            
            places = result.get("places", [])
            if not places:
                return None
            
            photos = places[0].get("photos", [])
            if not photos:
                return None
            
            # Get the photo resource name
            photo_name = photos[0].get("name")
            if not photo_name:
                return None
            
            # Fetch the photo URI
            media_url = (
                f"https://places.googleapis.com/v1/{photo_name}/media"
                f"?maxWidthPx=800&skipHttpRedirect=true&key={self.api_key}"
            )
            
            media_req = urllib.request.Request(media_url)
            with urllib.request.urlopen(media_req, timeout=5) as media_response:
                media_result = json.loads(media_response.read().decode())
                return media_result.get("photoUri")
                
        except Exception as e:
            say("photo: google-places", e, "no picture from it")
        
        return None
