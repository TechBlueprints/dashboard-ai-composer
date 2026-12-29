"""
Flickr Photo Provider.

Uses the Flickr API for geo-tagged photo search.
"""

import urllib.parse
from typing import Optional, List

from ..failures import say
from .base import BasePhotoProvider


class FlickrProvider(BasePhotoProvider):
    """Flickr photo provider.
    
    Excellent for geo-tagged photos of outdoor locations,
    landmarks, and travel destinations.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Photos searched for by words and position."
        ),
    }
    
    API_URL = "https://api.flickr.com/services/rest/"
    
    def __init__(self, api_key: Optional[str] = None, radius_tight: float = 0.15,
                 radius_wide: float = 1.0):
        """Initialize Flickr provider.
        
        Args:
            api_key: Flickr API key
            radius_tight: Search radius in km for specific places (default 0.15)
            radius_wide: Search radius in km for outdoor/nature (default 1.0)
        """
        self.api_key = api_key
        self.radius_tight = radius_tight
        self.radius_wide = radius_wide
    
    @property
    def name(self) -> str:
        return "flickr"
    
    def search(self, query: str, lat: Optional[float] = None,
               lon: Optional[float] = None, category: Optional[str] = None) -> Optional[str]:
        """Search Flickr for a geo-tagged photo."""
        if not self.api_key or not lat or not lon:
            return None
        
        # Choose radius based on category
        wide_categories = ["outdoor", "parks", "unique"]
        if category and category.lower() in wide_categories:
            radius = self.radius_wide
        else:
            radius = self.radius_tight
        
        try:
            url = (
                f"{self.API_URL}?method=flickr.photos.search"
                f"&api_key={self.api_key}"
                f"&lat={lat}&lon={lon}"
                f"&radius={radius}"
                f"&text={urllib.parse.quote(query)}"
                f"&sort=interestingness-desc"
                f"&content_type=1&media=photos"
                f"&per_page=5"
                f"&format=json&nojsoncallback=1"
            )
            
            result = self._fetch_json(url, timeout=5)
            
            if result and result.get("stat") == "ok":
                photos = result.get("photos", {}).get("photo", [])
                if photos:
                    p = photos[0]
                    # Size b = large (1024px)
                    return f"https://live.staticflickr.com/{p['server']}/{p['id']}_{p['secret']}_b.jpg"
                    
        except Exception as e:
            say("photo: flickr", e, "no picture from it")
        
        return None
    
    def search_multiple(self, query: str, lat: Optional[float] = None,
                        lon: Optional[float] = None, limit: int = 10) -> List[str]:
        """Search Flickr for multiple photos (for banner/slideshow use)."""
        if not self.api_key:
            return []
        
        try:
            url = (
                f"{self.API_URL}?method=flickr.photos.search"
                f"&api_key={self.api_key}"
                f"&text={urllib.parse.quote(query)}"
                f"&tags={urllib.parse.quote(query)}"
                f"&sort=interestingness-desc"
                f"&content_type=1&media=photos"
                f"&per_page={limit}"
                f"&format=json&nojsoncallback=1"
            )
            
            result = self._fetch_json(url, timeout=10)
            
            if result and result.get("stat") == "ok":
                photos = result.get("photos", {}).get("photo", [])
                return [
                    f"https://live.staticflickr.com/{p['server']}/{p['id']}_{p['secret']}_b.jpg"
                    for p in photos
                ]
                    
        except Exception as e:
            say("photo: flickr", e, "no picture from it")
        
        return []
