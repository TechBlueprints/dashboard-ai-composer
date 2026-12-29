"""
Manual Location Provider.

Returns a fixed location from configuration.
Useful for stationary dashboards or testing, and for a trip with a router that
has no GPS: give it an end date (location.until) and it stops by itself.
"""

from datetime import date
from typing import Optional, Dict

from .base import BaseLocationProvider


def parse_until(until: Optional[str]) -> Optional[date]:
    """The end date, or None when it is missing or not a YYYY-MM-DD date."""
    try:
        return date.fromisoformat((until or "").strip())
    except ValueError:
        return None


def manual_location_expired(until: Optional[str], today: Optional[date] = None) -> bool:
    """True once ``until`` (YYYY-MM-DD, the last day the location holds) is past.

    No date means the location never expires; so does one that cannot be read
    (the server warns about that at startup).
    """
    last_day = parse_until(until)
    return last_day is not None and (today or date.today()) > last_day


class ManualProvider(BaseLocationProvider):
    """Manual/configured location provider.
    
    Returns a fixed location from configuration.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "The position written in the configuration."
        ),
    }
    
    def __init__(self, latitude: Optional[float] = None, longitude: Optional[float] = None,
                 name: str = "", until: Optional[str] = None):
        """Initialize manual location provider.
        
        Args:
            latitude: Fixed latitude
            longitude: Fixed longitude
            name: Optional location name for display
            until: Optional last day (YYYY-MM-DD) the location holds
        """
        self.latitude = latitude
        self.longitude = longitude
        self.location_name = name
        self.until = until
    
    @property
    def name(self) -> str:
        return "manual"
    
    @property
    def priority(self) -> int:
        return 300  # Medium-low priority
    
    def get_location(self) -> Optional[Dict]:
        """Get configured manual location, until its end date passes."""
        if manual_location_expired(self.until):
            return None
        if self.latitude and self.longitude:
            return {
                "lat": self.latitude,
                "lon": self.longitude,
                "accuracy": 0,  # Exact location
                "source": self.name,
                "name": self.location_name,
            }
        return None
