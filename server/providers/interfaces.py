"""
Provider Interfaces

Abstract base classes defining the contract for all provider types.
Each provider category has a single interface that implementations must follow.

Usage:
    from providers.interfaces import LLMProvider, POIProvider, PhotoProvider
    
    class GeminiProvider(LLMProvider):
        def complete(self, prompt, model=None, timeout=60):
            ...
"""

from abc import ABC, abstractmethod
from typing import Optional, List, Dict, Any


# =============================================================================
# LLM Providers
# =============================================================================

class LLMProvider(ABC):
    """Interface for Large Language Model providers.
    
    LLM providers generate text completions from prompts. They support
    model selection and can return plain text or structured JSON.
    
    Implementations: OpenWebUI, Gemini, OpenAI
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Provider name for logging and config (e.g., 'gemini', 'openai')."""
        pass
    
    @property
    def default_model(self) -> Optional[str]:
        """Default model to use if none specified."""
        return None
    
    @abstractmethod
    def complete(self, prompt: str, model: Optional[str] = None, 
                 timeout: int = 60) -> Optional[str]:
        """Generate a text completion.
        
        Args:
            prompt: The prompt to complete
            model: Model to use (falls back to default_model)
            timeout: Request timeout in seconds
            
        Returns:
            Generated text, or None on failure
        """
        pass
    
    def complete_json(self, prompt: str, model: Optional[str] = None,
                      timeout: int = 60, **kwargs) -> Optional[Dict]:
        """Generate a JSON completion.

        Default implementation parses the text completion as JSON.
        Subclasses may override for native JSON mode support.

        Args:
            prompt: The prompt (should request JSON output)
            model: Model to use
            timeout: Request timeout in seconds
            **kwargs: Extra provider options (system, web_search, ...) —
                      accepted for signature compatibility with the chain;
                      ignored by this default implementation.

        Returns:
            Parsed JSON dict, or None on failure
        """
        import json
        text = self.complete(prompt, model, timeout)
        if not text:
            return None
        try:
            # Try to extract JSON from markdown code blocks
            if "```json" in text:
                text = text.split("```json")[1].split("```")[0]
            elif "```" in text:
                text = text.split("```")[1].split("```")[0]
            return json.loads(text.strip())
        except (json.JSONDecodeError, IndexError):
            return None


# =============================================================================
# Location Providers
# =============================================================================

class LocationProvider(ABC):
    """Interface for location/GPS providers.
    
    Location providers return the current geographic position.
    They may use hardware (GPS), network (cell towers, IP), or manual config.
    
    Implementations: PeplinkGPS, CellTower, IPGeolocation, Manual
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Provider name for logging and config."""
        pass
    
    @property
    def priority(self) -> int:
        """Priority order (lower = tried first). Default 100."""
        return 100
    
    @abstractmethod
    def get_location(self) -> Optional[Dict]:
        """Get current location.
        
        Returns:
            Dict with keys: lat, lon, accuracy (meters), source (provider name)
            Or None if location unavailable
        """
        pass


# =============================================================================
# POI Providers
# =============================================================================

class POIProvider(ABC):
    """Interface for Point of Interest providers.
    
    POI providers search for places near a location and can enrich
    existing POIs with additional data. They return structured data
    about venues, landmarks, and attractions.
    
    Implementations: OSM, Yelp, Foursquare, Wikipedia, GooglePlaces
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Provider name for logging and config."""
        pass
    
    @abstractmethod
    def search(self, lat: float, lon: float, category: str,
               radius_meters: int = 40000, limit: int = 20) -> List[Dict]:
        """Search for POIs near a location.
        
        Args:
            lat, lon: Center coordinates
            category: POI category (restaurant, outdoor, museum, kids, unique)
            radius_meters: Search radius
            limit: Maximum results to return
            
        Returns:
            List of POI dicts with keys:
                - name: str
                - lat, lon: float
                - category: str
                - source: str (provider name)
                - distance_miles: float (optional)
                - description: str (optional)
                - Additional provider-specific fields
        """
        pass
    
    def supports_category(self, category: str) -> bool:
        """Check if this provider supports a category.
        
        Default returns True. Override to limit categories.
        """
        return True
    
    def enrich(self, poi: Dict, lat: Optional[float] = None,
               lon: Optional[float] = None) -> Dict:
        """Enrich a POI with additional data from this provider.
        
        Looks up the POI by name and location, then adds ratings,
        reviews, photos, and other metadata.
        
        Args:
            poi: POI dict to enrich (modified in place)
            lat, lon: Reference coordinates for matching
            
        Returns:
            The enriched POI dict (same object, modified)
        """
        # Default implementation: no enrichment
        return poi
    
    def get_reviews(self, poi_id: str, limit: int = 3) -> Optional[List[str]]:
        """Get reviews for a POI by provider-specific ID.
        
        Args:
            poi_id: Provider-specific POI identifier (e.g., yelp_id)
            limit: Maximum number of reviews
            
        Returns:
            List of review text strings, or None if unavailable
        """
        # Default implementation: no reviews
        return None


# =============================================================================
# Photo Providers
# =============================================================================

class PhotoProvider(ABC):
    """Interface for photo/image providers.
    
    Photo providers search for images of places or topics.
    They return URLs to images that can be displayed.
    
    Implementations: Flickr, Wikimedia, Unsplash, Yelp, GooglePlaces
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Provider name for logging and config."""
        pass
    
    @abstractmethod
    def search(self, query: str, lat: Optional[float] = None,
               lon: Optional[float] = None, category: Optional[str] = None) -> Optional[str]:
        """Search for a photo.
        
        Args:
            query: Search term (place name, topic, etc.)
            lat, lon: Optional coordinates for geo-search
            category: Optional POI category for context
            
        Returns:
            URL to the image, or None if not found
        """
        pass
    
    def search_multiple(self, query: str, lat: Optional[float] = None,
                        lon: Optional[float] = None, limit: int = 10) -> List[str]:
        """Search for multiple photos.
        
        Default implementation returns single result as list.
        Override for providers that support batch results.
        """
        result = self.search(query, lat, lon)
        return [result] if result else []


# Note: Enrichment is now part of POIProvider interface (enrich() and get_reviews() methods)


# =============================================================================
# Hardware Providers
# =============================================================================

class HardwareProvider(ABC):
    """Interface for hardware/device status providers.
    
    Hardware providers read status from physical devices:
    routers, weather stations, power systems, etc.
    
    Implementations: Peplink, Tempest, Victron
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Provider name for logging and config."""
        pass
    
    @abstractmethod
    def get_status(self) -> Optional[Dict]:
        """Get current device status.
        
        Returns:
            Dict with device-specific status data, or None on failure
        """
        pass
    
    def is_available(self) -> bool:
        """Check if the device is reachable.
        
        Default implementation tries get_status().
        """
        return self.get_status() is not None


# =============================================================================
# Education Providers
# =============================================================================

class EducationProvider(ABC):
    """Interface for education/LMS providers.
    
    Education providers fetch assignments, grades, and calendar
    events from learning management systems.
    
    Implementations: Canvas
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Provider name for logging and config."""
        pass
    
    @abstractmethod
    def get_courses(self) -> List[Dict]:
        """Get list of courses.
        
        Returns:
            List of course dicts with: id, name, code
        """
        pass
    
    @abstractmethod
    def get_assignments(self, course_id: Optional[str] = None) -> List[Dict]:
        """Get assignments, optionally filtered by course.
        
        Returns:
            List of assignment dicts with: id, name, due_at, course_id, 
            points_possible, submission_status
        """
        pass
    
    def get_calendar(self, days_ahead: int = 14) -> List[Dict]:
        """Get upcoming calendar events.
        
        Default returns assignments as calendar events.
        """
        return self.get_assignments()


# =============================================================================
# Weather Providers
# =============================================================================

class WeatherProvider(ABC):
    """Interface for weather data providers.
    
    Weather providers fetch current conditions and forecasts.
    They may use local stations (Tempest) or location-based APIs (Open-Meteo).
    
    Implementations: Tempest, OpenMeteo
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Provider name for logging and config."""
        pass
    
    @abstractmethod
    def get_current(self, lat: Optional[float] = None, 
                    lon: Optional[float] = None) -> Optional[Dict]:
        """Get current weather conditions.
        
        Args:
            lat, lon: Coordinates (optional for station-based providers)
            
        Returns:
            Dict with: temperature, feels_like, humidity, wind_speed,
            conditions (text), icon, uv_index
        """
        pass
    
    @abstractmethod
    def get_forecast(self, lat: Optional[float] = None,
                     lon: Optional[float] = None, days: int = 3) -> Optional[Dict]:
        """Get weather forecast.
        
        Returns:
            Dict with:
                - daily: List of day forecasts (high, low, icon, conditions)
                - hourly: List of hourly forecasts (temp, icon)
        """
        pass
    
    def get_all(self, lat: Optional[float] = None, 
                lon: Optional[float] = None) -> Optional[Dict]:
        """Get combined current + forecast data.
        
        Default combines get_current() and get_forecast().
        """
        current = self.get_current(lat, lon)
        forecast = self.get_forecast(lat, lon)
        if not current and not forecast:
            return None
        return {
            "current_conditions": current,
            "forecast": forecast,
            "source": self.name
        }


# =============================================================================
# Routing Providers
# =============================================================================

class RoutingProvider(ABC):
    """Interface for driving directions and routing providers.
    
    Routing providers calculate drive times and distances between points.
    They support batch queries for efficiency.
    
    Implementations: OSRM, GoogleDirections, Mapbox
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Provider name for logging and config."""
        pass
    
    @abstractmethod
    def get_drive_time(self, origin_lat: float, origin_lon: float,
                       dest_lat: float, dest_lon: float) -> Optional[Dict]:
        """Get drive time between two points.
        
        Returns:
            Dict with: duration_seconds, distance_meters
        """
        pass
    
    @abstractmethod
    def get_drive_times_batch(self, origin_lat: float, origin_lon: float,
                              destinations: List[Dict]) -> List[Optional[Dict]]:
        """Get drive times from origin to multiple destinations.
        
        Args:
            origin_lat, origin_lon: Starting point
            destinations: List of dicts with 'lat' and 'lon' keys
            
        Returns:
            List of results (same order as destinations), each with:
            {duration_seconds, distance_meters} or None on failure
        """
        pass
    
    def filter_by_drive_time(self, origin_lat: float, origin_lon: float,
                             pois: List[Dict], max_minutes: int = 30) -> List[Dict]:
        """Filter POIs by maximum drive time.
        
        Default implementation uses get_drive_times_batch().
        """
        results = self.get_drive_times_batch(origin_lat, origin_lon, pois)
        filtered = []
        for poi, result in zip(pois, results):
            if result and result.get("duration_seconds", 0) <= max_minutes * 60:
                poi = poi.copy()
                poi["drive_time_minutes"] = result["duration_seconds"] / 60
                poi["drive_distance_meters"] = result.get("distance_meters")
                filtered.append(poi)
        return filtered


# =============================================================================
# Geocoding Providers
# =============================================================================

class GeocodingProvider(ABC):
    """Interface for geocoding and reverse geocoding providers.
    
    Geocoding providers convert between addresses and coordinates.
    
    Implementations: Nominatim, GooglePlaces
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Provider name for logging and config."""
        pass
    
    @abstractmethod
    def geocode(self, query: str, near_lat: Optional[float] = None,
                near_lon: Optional[float] = None) -> Optional[Dict]:
        """Convert address/place name to coordinates.
        
        Args:
            query: Address or place name to geocode
            near_lat, near_lon: Optional bias toward these coordinates
            
        Returns:
            Dict with: lat, lon, formatted_address, place_id (optional)
        """
        pass
    
    @abstractmethod
    def reverse_geocode(self, lat: float, lon: float) -> Optional[str]:
        """Convert coordinates to location name.
        
        Returns:
            Location string like "Quarry City, Vermont" or None
        """
        pass


# =============================================================================
# Smart Home Providers
# =============================================================================

class SmartHomeProvider(ABC):
    """Interface for smart home device providers.
    
    Smart home providers control and monitor home automation
    devices: lights, climate, sensors, etc.
    
    Implementations: Circle
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Provider name for logging and config."""
        pass
    
    @abstractmethod
    def get_devices(self) -> List[Dict]:
        """Get list of devices.
        
        Returns:
            List of device dicts with: id, name, type, status
        """
        pass
    
    @abstractmethod
    def get_device_status(self, device_id: str) -> Optional[Dict]:
        """Get status of a specific device."""
        pass
    
    def set_device_state(self, device_id: str, state: Dict) -> bool:
        """Set device state. Returns True on success."""
        return False
