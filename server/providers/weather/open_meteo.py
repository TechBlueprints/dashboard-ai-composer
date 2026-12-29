"""
Open-Meteo Weather Provider

Fetches weather data from Open-Meteo free API.
No API key required, uses location coordinates.

API Docs: https://open-meteo.com/en/docs
"""

import json
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, List
from ..failures import say
from ..interfaces import WeatherProvider


# WMO Weather Code to icon/condition mapping
WMO_CODES = {
    0: ("clear-day", "Clear"),
    1: ("partly-cloudy-day", "Mostly Clear"),
    2: ("partly-cloudy-day", "Partly Cloudy"),
    3: ("cloudy", "Overcast"),
    45: ("foggy", "Foggy"),
    48: ("foggy", "Rime Fog"),
    51: ("rainy", "Light Drizzle"),
    53: ("rainy", "Drizzle"),
    55: ("rainy", "Heavy Drizzle"),
    56: ("rainy", "Freezing Drizzle"),
    57: ("rainy", "Heavy Freezing Drizzle"),
    61: ("rainy", "Light Rain"),
    63: ("rainy", "Rain"),
    65: ("rainy", "Heavy Rain"),
    66: ("rainy", "Freezing Rain"),
    67: ("rainy", "Heavy Freezing Rain"),
    71: ("snow", "Light Snow"),
    73: ("snow", "Snow"),
    75: ("snow", "Heavy Snow"),
    77: ("snow", "Snow Grains"),
    80: ("rainy", "Rain Showers"),
    81: ("rainy", "Moderate Showers"),
    82: ("rainy", "Heavy Showers"),
    85: ("snow", "Snow Showers"),
    86: ("snow", "Heavy Snow Showers"),
    95: ("thunderstorm", "Thunderstorm"),
    96: ("thunderstorm", "Thunderstorm w/ Hail"),
    99: ("thunderstorm", "Heavy Thunderstorm"),
}


class OpenMeteoProvider(WeatherProvider):
    """Open-Meteo location-based weather provider (free, no API key)."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "The forecast for a position, as the service gives it."
        ),
    }
    
    def __init__(self):
        self._base_url = "https://api.open-meteo.com/v1/forecast"
    
    @property
    def name(self) -> str:
        return "open-meteo"
    
    def _fetch(self, lat: float, lon: float, params: str, 
               timeout: int = 10) -> Optional[Dict]:
        """Fetch data from Open-Meteo API."""
        url = f"{self._base_url}?latitude={lat}&longitude={lon}&{params}&timezone=auto"
        try:
            req = urllib.request.Request(url)
            req.add_header("User-Agent", "AirstreamDashboard/1.0")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except Exception as e:
            say("weather: open-meteo", e, "no weather from it")
            return None
    
    def _get_icon(self, code: int, is_day: Optional[int] = None) -> tuple:
        """Icon and condition text for a WMO code. Where the answer says it is
        night there (is_day 0), the night's icon: a sun stood over midnight."""
        icon, conditions = WMO_CODES.get(code, ("partly-cloudy-day", "Unknown"))
        if is_day == 0:
            icon = icon.replace("-day", "-night")
        return icon, conditions
    
    def get_current(self, lat: Optional[float] = None,
                    lon: Optional[float] = None) -> Optional[Dict]:
        """Get current conditions from Open-Meteo."""
        if lat is None or lon is None:
            return None
        
        params = "current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,is_day,wind_speed_10m,wind_gusts_10m,uv_index,surface_pressure"
        data = self._fetch(lat, lon, params)
        
        if not data or "current" not in data:
            return None
        
        current = data["current"]
        code = current.get("weather_code", 0)
        icon, conditions = self._get_icon(code, current.get("is_day"))

        return {
            "temperature": current.get("temperature_2m"),
            "feels_like": current.get("apparent_temperature"),
            "humidity": current.get("relative_humidity_2m"),
            "wind_speed": current.get("wind_speed_10m"),
            "wind_gust": current.get("wind_gusts_10m"),
            "uv_index": current.get("uv_index"),
            "pressure": current.get("surface_pressure"),
            "icon": icon,
            "conditions": conditions,
            "weather_code": code,
            # The Tempest names the React panes read (WeatherCurrentPane:
            # air_temperature, relative_humidity, uv). Without them a
            # dashboard on Open-Meteo alone showed "--°".
            "air_temperature": current.get("temperature_2m"),
            "relative_humidity": current.get("relative_humidity_2m"),
            # Whole numbers, as the UV index is given everywhere
            "uv": round(current.get("uv_index") or 0),
        }
    
    def get_forecast(self, lat: Optional[float] = None,
                     lon: Optional[float] = None, days: int = 3) -> Optional[Dict]:
        """Get forecast from Open-Meteo."""
        if lat is None or lon is None:
            return None
        
        params = (
            f"hourly=temperature_2m,weather_code,is_day,uv_index"
            f"&daily=weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset,uv_index_max"
            f"&forecast_days={days}"
        )
        data = self._fetch(lat, lon, params)
        
        if not data:
            return None
        
        # Get timezone offset
        utc_offset = data.get("utc_offset_seconds", 0)
        location_tz = timezone(timedelta(seconds=utc_offset))
        
        daily_data = data.get("daily", {})
        hourly_data = data.get("hourly", {})
        
        # Build daily forecast
        daily = []
        times = daily_data.get("time", [])
        for i, day in enumerate(times[:days]):
            code = daily_data.get("weather_code", [0])[i] if i < len(daily_data.get("weather_code", [])) else 0
            icon, _ = self._get_icon(code)
            
            # Parse sunrise/sunset
            sunrise_ts = 0
            sunset_ts = 0
            if daily_data.get("sunrise") and i < len(daily_data["sunrise"]):
                try:
                    sunrise_dt = datetime.fromisoformat(daily_data["sunrise"][i]).replace(tzinfo=location_tz)
                    sunrise_ts = int(sunrise_dt.timestamp())
                except Exception:
                    pass
            if daily_data.get("sunset") and i < len(daily_data["sunset"]):
                try:
                    sunset_dt = datetime.fromisoformat(daily_data["sunset"][i]).replace(tzinfo=location_tz)
                    sunset_ts = int(sunset_dt.timestamp())
                except Exception:
                    pass
            
            day_dt = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=location_tz)
            
            daily.append({
                "day_start_local": int(day_dt.timestamp()),
                "day_num": day_dt.day,
                "air_temp_high": daily_data.get("temperature_2m_max", [0])[i] if i < len(daily_data.get("temperature_2m_max", [])) else 0,
                "air_temp_low": daily_data.get("temperature_2m_min", [0])[i] if i < len(daily_data.get("temperature_2m_min", [])) else 0,
                "sunrise": sunrise_ts,
                "sunset": sunset_ts,
                "icon": icon,
                "uv_index_max": daily_data.get("uv_index_max", [0])[i] if i < len(daily_data.get("uv_index_max", [])) else 0,
            })
        
        # Build hourly forecast. Open-Meteo answers from local midnight, the
        # Tempest from the current hour: drop the hours that are over, so that
        # the first entry is now with either.
        this_hour = datetime.now(location_tz).replace(minute=0, second=0, microsecond=0)
        uv = hourly_data.get("uv_index") or []
        is_day = hourly_data.get("is_day") or []
        hourly = []
        h_times = hourly_data.get("time", [])
        for i, h_time in enumerate(h_times[:days * 24]):
            code = hourly_data.get("weather_code", [0])[i] if i < len(hourly_data.get("weather_code", [])) else 0
            icon, _ = self._get_icon(code, is_day[i] if i < len(is_day) else None)
            
            try:
                h_dt = datetime.fromisoformat(h_time).replace(tzinfo=location_tz)
            except Exception:
                continue
            if h_dt < this_hour:
                continue
            
            hourly.append({
                "time": int(h_dt.timestamp()),
                "local_hour": h_dt.hour,
                "local_day": h_dt.day,
                "uv": round((uv[i] if i < len(uv) else None) or 0),
                "air_temperature": hourly_data.get("temperature_2m", [0])[i] if i < len(hourly_data.get("temperature_2m", [])) else 0,
                "icon": icon,
            })
        
        return {
            "daily": daily,
            "hourly": hourly,
        }
    
    def get_all(self, lat: Optional[float] = None,
                lon: Optional[float] = None) -> Optional[Dict]:
        """Get combined current + forecast in Tempest-compatible format."""
        if lat is None or lon is None:
            return None
        
        current = self.get_current(lat, lon)
        # The panes show three days, and after midnight the first is over until the next reading
        forecast = self.get_forecast(lat, lon, days=4)
        
        if not current and not forecast:
            return None
        
        return {
            "current_conditions": current or {},
            "forecast": forecast or {"daily": [], "hourly": []},
            "source": "open-meteo",
            "location": {"lat": lat, "lon": lon},
        }
