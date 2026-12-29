"""
Yelp Photo Provider.

Uses cached Yelp image URLs from POI data.
"""

from typing import Optional, Dict

from .base import BasePhotoProvider


class YelpPhotoProvider(BasePhotoProvider):
    """Yelp photo provider.
    
    This provider doesn't make API calls - it extracts photos from
    Yelp POI data that was already fetched during POI discovery.
    
    Yelp business search returns image_url directly, making this very efficient.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "The photos a listing service holds for a place."
        ),
    }
    
    def __init__(self):
        """Initialize Yelp photo provider."""
        pass
    
    @property
    def name(self) -> str:
        return "yelp"
    
    def search(self, query: str, lat: Optional[float] = None,
               lon: Optional[float] = None, category: Optional[str] = None) -> Optional[str]:
        """Yelp doesn't support standalone photo search.
        
        Use get_photo_from_poi() with POI data instead.
        """
        return None
    
    def get_photo_from_poi(self, poi: Dict) -> Optional[str]:
        """Extract photo URL from Yelp POI data.
        
        Args:
            poi: POI dict that may contain yelp_image_url
            
        Returns:
            Photo URL if available
        """
        return poi.get("yelp_image_url")
