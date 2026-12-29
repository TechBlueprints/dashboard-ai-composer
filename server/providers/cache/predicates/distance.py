"""
Distance-Based Cache Predicate

Expires cache entries when location changes beyond a threshold.
"""

import math
import re
from typing import Callable, Dict, Optional, Tuple

from .interface import CachePredicate


class DistancePredicate(CachePredicate):
    """Expire cache entries when location changes beyond threshold.
    
    Requires a location provider callback to get current position.
    
    Config syntax:
        distance=5mi      (5 miles)
        distance=10km     (10 kilometers)
        dist=5mi          (alias)
        move=5mi          (alias)
    
    Usage:
        predicate = DistancePredicate(
            miles=5.0,
            get_location=lambda: (lat, lon)
        )
        predicate = DistancePredicate.from_string(
            "5mi",
            get_location=motion_manager.get_anchor
        )
    """
    
    # Aliases for this predicate in config
    ALIASES = ("distance", "dist", "move", "location")
    
    def __init__(
        self,
        miles: float,
        get_location: Callable[[], Tuple[Optional[float], Optional[float]]]
    ):
        """Initialize distance predicate.
        
        Args:
            miles: Distance threshold in miles
            get_location: Callback returning (lat, lon) tuple
        """
        if miles <= 0:
            raise ValueError("Distance threshold must be positive")
        
        self._threshold_miles = miles
        self._get_location = get_location
    
    @property
    def name(self) -> str:
        return "distance"
    
    @property
    def threshold_miles(self) -> float:
        """Get the distance threshold in miles."""
        return self._threshold_miles
    
    @classmethod
    def from_string(
        cls,
        distance: str,
        get_location: Callable[[], Tuple[Optional[float], Optional[float]]]
    ) -> "DistancePredicate":
        """Parse distance string.
        
        Formats:
            - 5mi, 5 miles, 5mile
            - 10km, 10 kilometers, 10kilometer
            - 1000m, 1000 meters (converted to miles)
            
        Args:
            distance: Distance string
            get_location: Location callback
            
        Returns:
            Configured DistancePredicate
        """
        distance = distance.strip().lower()
        
        match = re.match(
            r'^(\d+(?:\.\d+)?)\s*'
            r'(mi|mile|miles|'
            r'km|kilometer|kilometers|'
            r'm|meter|meters)$',
            distance
        )
        
        if not match:
            raise ValueError(
                f"Invalid distance format: '{distance}'. "
                "Expected: 5mi, 10km, 1000m, etc."
            )
        
        value = float(match.group(1))
        unit = match.group(2)
        
        # Convert to miles
        if unit in ('km', 'kilometer', 'kilometers'):
            value = value * 0.621371
        elif unit in ('m', 'meter', 'meters'):
            value = value * 0.000621371
        # else already in miles
        
        return cls(miles=value, get_location=get_location)
    
    def on_store(self, entry: Dict) -> Dict:
        """Store current location with the cache entry."""
        try:
            lat, lon = self._get_location()
            if lat is not None and lon is not None:
                entry.setdefault("metadata", {})["location"] = {
                    "lat": lat,
                    "lon": lon
                }
        except Exception:
            pass  # Location unavailable
        return entry
    
    def is_expired(self, entry: Dict) -> bool:
        """Check if location has changed beyond threshold.
        
        Args:
            entry: Cache entry with location metadata
            
        Returns:
            True if current location is beyond threshold from cached location
        """
        # Get cached location
        metadata = entry.get("metadata", {})
        cached_loc = metadata.get("location")
        
        if not cached_loc:
            # No location stored - can't determine, don't expire
            return False
        
        cached_lat = cached_loc.get("lat")
        cached_lon = cached_loc.get("lon")
        
        if cached_lat is None or cached_lon is None:
            return False
        
        # Get current location
        try:
            current_lat, current_lon = self._get_location()
            if current_lat is None or current_lon is None:
                return False  # Can't determine current location
        except Exception:
            return False  # Location error - don't expire
        
        # Calculate distance
        distance = self._haversine_miles(
            cached_lat, cached_lon,
            current_lat, current_lon
        )
        
        return distance > self._threshold_miles
    
    def distance_from_cache(self, entry: Dict) -> Optional[float]:
        """Get distance from cached location in miles.
        
        Args:
            entry: Cache entry
            
        Returns:
            Distance in miles, or None if can't calculate
        """
        metadata = entry.get("metadata", {})
        cached_loc = metadata.get("location")
        
        if not cached_loc:
            return None
        
        try:
            current_lat, current_lon = self._get_location()
            if current_lat is None or current_lon is None:
                return None
            
            return self._haversine_miles(
                cached_loc["lat"], cached_loc["lon"],
                current_lat, current_lon
            )
        except Exception:
            return None
    
    @staticmethod
    def _haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        """Calculate great-circle distance between two points.
        
        Args:
            lat1, lon1: First point coordinates
            lat2, lon2: Second point coordinates
            
        Returns:
            Distance in miles
        """
        R = 3959  # Earth radius in miles
        
        lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        
        a = (math.sin(dlat / 2) ** 2 +
             math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2)
        
        return 2 * R * math.asin(math.sqrt(a))
    
    def __repr__(self) -> str:
        return f"DistancePredicate({self._threshold_miles:.1f}mi)"
