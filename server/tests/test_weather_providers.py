"""
Tests for Weather Providers (Open-Meteo, Tempest).

Run with: pytest tests/test_weather_providers.py -v
"""

from datetime import datetime, time, timedelta, timezone

import pytest
from unittest.mock import patch, MagicMock

from providers.weather import OpenMeteoProvider, TempestProvider


class TestOpenMeteoProvider:
    """Test Open-Meteo weather provider (no API key needed)."""
    
    @patch('urllib.request.urlopen')
    def test_get_current_success(self, mock_urlopen, mock_response, sample_openmeteo_response):
        """get_current should return current conditions."""
        mock_urlopen.return_value = mock_response(sample_openmeteo_response)
        
        provider = OpenMeteoProvider()
        result = provider.get_current(lat=44.20, lon=-72.70)
        
        assert result is not None
        assert result.get("temperature") == 22.5
        assert result.get("feels_like") == 21.0
        assert result.get("humidity") == 45
    
    @patch('urllib.request.urlopen')
    def test_get_forecast_success(self, mock_urlopen, mock_response, sample_openmeteo_response):
        """get_forecast should return daily and hourly forecasts."""
        mock_urlopen.return_value = mock_response(sample_openmeteo_response)
        
        provider = OpenMeteoProvider()
        result = provider.get_forecast(lat=44.20, lon=-72.70, days=3)
        
        assert result is not None
        assert "daily" in result or "hourly" in result
    
    @staticmethod
    def _three_days(first_day):
        """An Open-Meteo answer: hours from local midnight, UV peaking at noon."""
        days = [first_day + timedelta(days=d) for d in range(3)]
        hours = [datetime.combine(d, time(h)) for d in days for h in range(24)]
        return {
            "utc_offset_seconds": -18000,
            "daily": {
                "time": [d.isoformat() for d in days],
                "temperature_2m_max": [25.0] * 3, "temperature_2m_min": [10.0] * 3,
                "weather_code": [0] * 3, "uv_index_max": [6.0] * 3,
            },
            "hourly": {
                "time": [h.strftime("%Y-%m-%dT%H:%M") for h in hours],
                "temperature_2m": [float(h.hour) for h in hours],
                "weather_code": [0] * 72,
                "uv_index": [6.0 if h.hour == 12 else 0.0 for h in hours],
            },
        }

    @patch('urllib.request.urlopen')
    def test_hourly_starts_at_the_current_local_hour(self, mock_urlopen, mock_response):
        """The first entry is now, as the Tempest sends it. Open-Meteo answers
        from midnight."""
        now = datetime.now(timezone(timedelta(hours=-5)))
        mock_urlopen.return_value = mock_response(self._three_days(now.date()))

        hourly = OpenMeteoProvider().get_forecast(lat=28.5, lon=-81.3, days=3)["hourly"]

        assert hourly[0]["local_hour"] == now.hour
        assert hourly[0]["local_day"] == now.day
        assert len(hourly) == 72 - now.hour
        assert [h["time"] - hourly[0]["time"] for h in hourly[:3]] == [0, 3600, 7200]

    @patch('urllib.request.urlopen')
    def test_hours_carry_uv_and_the_day_they_belong_to(self, mock_urlopen, mock_response):
        """Without `uv` the badges said UV 0 on every day."""
        today = datetime.now(timezone(timedelta(hours=-5))).date()
        mock_urlopen.return_value = mock_response(self._three_days(today))

        forecast = OpenMeteoProvider().get_forecast(lat=28.5, lon=-81.3, days=3)

        tomorrow = forecast["daily"][1]["day_num"]
        assert tomorrow == (today + timedelta(days=1)).day
        noon = [h for h in forecast["hourly"]
                if h["local_day"] == tomorrow and h["local_hour"] == 12]
        assert [h["uv"] for h in noon] == [6.0]

    @patch('urllib.request.urlopen')
    def test_no_sun_at_night(self, mock_urlopen, mock_response):
        """A display showed a sun beside "Clear" at midnight. The service says
        for each hour whether it is day; a day of the forecast is always one."""
        today = datetime.now(timezone(timedelta(hours=-5))).date()
        answer = self._three_days(today)
        answer["hourly"]["is_day"] = [int(7 <= h % 24 < 18) for h in range(72)]
        answer["current"] = {"temperature_2m": 7.0, "weather_code": 2, "is_day": 0}
        mock_urlopen.side_effect = lambda *args, **kwargs: mock_response(answer)

        weather = OpenMeteoProvider().get_all(lat=28.5, lon=-81.3)

        now = weather["current_conditions"]
        assert (now["icon"], now["conditions"]) == ("partly-cloudy-night", "Partly Cloudy")
        tomorrow = weather["forecast"]["daily"][1]
        assert tomorrow["icon"] == "clear-day"
        icons = {h["local_hour"]: h["icon"] for h in weather["forecast"]["hourly"]
                 if h["local_day"] == tomorrow["day_num"]}
        assert [icons[hour] for hour in (6, 7, 17, 18)] == [
            "clear-night", "clear-day", "clear-day", "clear-night"]
        assert all("is_day" in call.args[0].full_url for call in mock_urlopen.call_args_list)

    @patch('urllib.request.urlopen')
    def test_get_all_combines_current_and_forecast(self, mock_urlopen, mock_response, sample_openmeteo_response):
        """get_all should return combined data."""
        mock_urlopen.return_value = mock_response(sample_openmeteo_response)
        
        provider = OpenMeteoProvider()
        result = provider.get_all(lat=44.20, lon=-72.70)
        
        assert result is not None
        assert "source" in result
        assert result["source"] == "open-meteo"

    @patch('urllib.request.urlopen')
    def test_one_day_more_is_asked_for_than_the_panes_show(self, mock_urlopen, mock_response):
        """After midnight the first is over, and until the next reading there would be two."""
        mock_urlopen.return_value = mock_response(self._three_days(datetime.now().date()))
        OpenMeteoProvider().get_all(lat=44.20, lon=-72.70)
        asked = [getattr(call.args[0], "full_url", call.args[0]) for call in mock_urlopen.call_args_list]
        assert [url.count("forecast_days=4") for url in asked if "daily=" in url] == [1]
    
    @patch('urllib.request.urlopen')
    def test_api_error_returns_none(self, mock_urlopen):
        """API errors should return None gracefully."""
        mock_urlopen.side_effect = Exception("API Error")
        
        provider = OpenMeteoProvider()
        result = provider.get_current(lat=44.20, lon=-72.70)
        
        assert result is None
    
    def test_name_property(self):
        """Provider name should be 'open-meteo'."""
        provider = OpenMeteoProvider()
        assert provider.name == "open-meteo"
    
    def test_no_coordinates_returns_none(self):
        """Provider needs coordinates to work."""
        provider = OpenMeteoProvider()
        result = provider.get_current(lat=None, lon=None)
        
        assert result is None


class TestTempestProvider:
    """Test WeatherFlow Tempest weather station provider."""
    
    def test_no_credentials_returns_none(self):
        """Provider without credentials should return None."""
        provider = TempestProvider(token=None, station_id=None)
        
        result = provider.get_current()
        
        assert result is None
    
    @patch('urllib.request.urlopen')
    def test_get_current_success(self, mock_urlopen, mock_response):
        """get_current should return station data."""
        # Tempest better_forecast response format
        response = {
            "current_conditions": {
                "air_temperature": 22.5,
                "feels_like": 21.0,
                "relative_humidity": 45,
                "wind_avg": 3.5,
                "uv": 5,
                "conditions": "Clear",
                "icon": "clear-day",
            }
        }
        mock_urlopen.return_value = mock_response(response)
        
        provider = TempestProvider(token="test-token", station_id="12345")
        result = provider.get_current()
        
        assert (result["temperature"], result["humidity"], result["uv_index"], result["icon"]) == (
            22.5, 45, 5, "clear-day")
    
    @patch('urllib.request.urlopen')
    def test_api_error_returns_none(self, mock_urlopen):
        """API errors should return None gracefully."""
        mock_urlopen.side_effect = Exception("Station offline")
        
        provider = TempestProvider(token="test-token", station_id="12345")
        result = provider.get_current()
        
        assert result is None
    
    def test_name_property(self):
        """Provider name should be 'tempest'."""
        provider = TempestProvider(token="test-token", station_id="12345")
        assert provider.name == "tempest"


class TestWeatherProviderIntegration:
    """Integration tests for weather providers."""
    
    @pytest.mark.integration
    def test_openmeteo_real_api(self, sample_location):
        """Test Open-Meteo with real API (no key needed)."""
        provider = OpenMeteoProvider()
        
        result = provider.get_current(
            lat=sample_location["lat"],
            lon=sample_location["lon"]
        )
        
        assert result is not None
        assert "temperature" in result
    
    @pytest.mark.integration
    def test_tempest_real_api(self, real_secrets):
        """Test Tempest with real API key."""
        token = real_secrets.get("tempest.token")
        station_id = real_secrets.get("tempest.station_id")
        
        if not token or not station_id:
            pytest.skip("Tempest credentials not configured")
        
        provider = TempestProvider(token=token, station_id=station_id)
        result = provider.get_current()
        
        # May be None if station is offline
        assert result is None or "temperature" in result or "air_temperature" in result
