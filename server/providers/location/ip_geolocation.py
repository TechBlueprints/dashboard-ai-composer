"""
IP Geolocation Provider.

Gets approximate location from IP address using ip-api.com.
"""

import json
import urllib.request
from typing import Optional, Dict

from ..failures import say
from .base import BaseLocationProvider


class IPGeolocationProvider(BaseLocationProvider):
    """IP-based geolocation provider.
    
    Uses ip-api.com for free IP geolocation.
    Accuracy is typically city-level (few km).
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "A rough position looked up from the internet address."
        ),
    }
    
    API_URL = "http://ip-api.com/json/?fields=status,lat,lon,city,regionName"
    
    def __init__(self):
        """Initialize IP geolocation provider."""
        pass
    
    @property
    def name(self) -> str:
        return "ip-geolocation"
    
    @property
    def priority(self) -> int:
        return 400  # Low priority - fallback only
    
    def get_location(self) -> Optional[Dict]:
        """Get location from IP address."""
        try:
            req = urllib.request.Request(self.API_URL)
            with urllib.request.urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read().decode())
            
            if result and result.get("status") == "success":
                return {
                    "lat": result.get("lat"),
                    "lon": result.get("lon"),
                    "accuracy": 5000,  # City-level accuracy (~5km)
                    "source": self.name,
                    "city": result.get("city"),
                    "region": result.get("regionName"),
                }
        except Exception as e:
            say("location: ip-geolocation", e, "no position from it")
        
        return None
