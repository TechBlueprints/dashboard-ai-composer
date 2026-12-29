"""
Tempest Weather Station Provider

Fetches weather data from WeatherFlow Tempest personal weather stations
via the Better Forecast API.

Requires:
    - Station ID
    - API Token
"""

import json
import urllib.request
from typing import Optional, Dict
from ..failures import say
from ..interfaces import WeatherProvider


class TempestProvider(WeatherProvider):
    """WeatherFlow Tempest station-based weather provider."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "One weather station's readings and forecast, as the service gives them."
        ),
    }
    
    def __init__(self, station_id: str = None, token: str = None):
        self.station_id = station_id
        self.token = token
        self._base_url = "https://swd.weatherflow.com/swd/rest"
    
    @property
    def name(self) -> str:
        return "tempest"
    
    def _fetch(self, endpoint: str, timeout: int = 10) -> Optional[Dict]:
        """Fetch data from Tempest API."""
        if not self.station_id or not self.token:
            return None
        
        url = f"{self._base_url}/{endpoint}?station_id={self.station_id}&token={self.token}"
        try:
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except Exception as e:
            say("weather: tempest", e, "no weather from it")
            return None
    
    def get_current(self, lat: Optional[float] = None, 
                    lon: Optional[float] = None) -> Optional[Dict]:
        """Get current conditions from Tempest station.
        
        Note: lat/lon are ignored - uses configured station.
        """
        data = self._fetch("better_forecast")
        if not data or "current_conditions" not in data:
            return None
        
        cc = data["current_conditions"]
        return {
            "temperature": cc.get("air_temperature"),
            "feels_like": cc.get("feels_like"),
            "humidity": cc.get("relative_humidity"),
            "wind_speed": cc.get("wind_avg"),
            "wind_gust": cc.get("wind_gust"),
            "wind_direction": cc.get("wind_direction"),
            "uv_index": cc.get("uv"),
            "pressure": cc.get("sea_level_pressure"),
            "icon": cc.get("icon"),
            "conditions": cc.get("conditions"),
        }
    
    def get_forecast(self, lat: Optional[float] = None,
                     lon: Optional[float] = None, days: int = 3) -> Optional[Dict]:
        """Get forecast from Tempest station."""
        data = self._fetch("better_forecast")
        if not data or "forecast" not in data:
            return None
        
        forecast = data["forecast"]
        
        return {
            "daily": forecast.get("daily", [])[:days],
            "hourly": forecast.get("hourly", [])[:days * 24],
        }
    
    def get_all(self, lat: Optional[float] = None,
                lon: Optional[float] = None) -> Optional[Dict]:
        """Get complete Tempest response (current + forecast)."""
        data = self._fetch("better_forecast")
        if not data:
            return None
        
        data["source"] = "tempest-station"
        return data
