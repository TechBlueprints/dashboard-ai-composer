"""
Unsplash Photo Provider.

Uses the Unsplash API for high-quality stock photos.
"""

import urllib.parse
from typing import Optional, List

from ..failures import say
from .base import BasePhotoProvider


class UnsplashProvider(BasePhotoProvider):
    """Unsplash photo provider.
    
    High-quality, professionally shot photos.
    Good for generic topics, less useful for specific locations.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Photos searched for by words."
        ),
    }
    
    API_URL = "https://api.unsplash.com"
    
    def __init__(self, access_key: Optional[str] = None):
        """Initialize Unsplash provider.
        
        Args:
            access_key: Unsplash API access key
        """
        self.access_key = access_key
    
    @property
    def name(self) -> str:
        return "unsplash"
    
    def search(self, query: str, lat: Optional[float] = None,
               lon: Optional[float] = None, category: Optional[str] = None) -> Optional[str]:
        """Search Unsplash for a photo."""
        if not self.access_key:
            return None
        
        try:
            url = (
                f"{self.API_URL}/search/photos"
                f"?query={urllib.parse.quote(query)}"
                f"&per_page=1"
                f"&client_id={self.access_key}"
            )
            
            result = self._fetch_json(url, timeout=5)
            
            if result and "results" in result and result["results"]:
                return result["results"][0]["urls"]["small"]
                
        except Exception as e:
            say("photo: unsplash", e, "no picture from it")
        
        return None
    
    def search_multiple(self, query: str, lat: Optional[float] = None,
                        lon: Optional[float] = None, limit: int = 10) -> List[str]:
        """Search for multiple photos."""
        if not self.access_key:
            return []
        
        try:
            url = (
                f"{self.API_URL}/search/photos"
                f"?query={urllib.parse.quote(query)}"
                f"&per_page={limit}"
                f"&client_id={self.access_key}"
            )
            
            result = self._fetch_json(url, timeout=10)
            
            if result and "results" in result:
                return [r["urls"]["regular"] for r in result["results"]]
                
        except Exception as e:
            say("photo: unsplash", e, "no picture from it")
        
        return []
