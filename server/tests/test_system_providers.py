"""
System Tests for All Providers.

These tests use REAL API credentials to verify provider functionality
and record responses for use as mocks in unit tests.

IMPORTANT: These tests make real API calls and may incur costs.
Only run when you need to verify real API integration or update fixtures.

Run with:
    # Run all system tests (requires credentials)
    DASHBOARD_SECRETS_FILE=/path/to/secrets.conf pytest tests/test_system_providers.py -v -k system
    
    # Record new fixtures
    RECORD_FIXTURES=1 pytest tests/test_system_providers.py -v -k system

Environment Variables:
    DASHBOARD_SECRETS_FILE: Path to secrets.conf with real API keys
    RECORD_FIXTURES: If set, save API responses as fixtures
"""

import os
import pytest
from datetime import datetime

from tests.fixtures.api_recorder import APIRecorder


# Determine if we should record fixtures
RECORD_FIXTURES = os.environ.get("RECORD_FIXTURES", "").lower() in ("1", "true", "yes")


@pytest.fixture
def recorder():
    """Fixture recorder for saving API responses."""
    return APIRecorder()


class TestSystemWeather:
    """System tests for weather providers."""
    
    @pytest.mark.system
    def test_openmeteo_current_weather(self, sample_location, recorder):
        """Fetch real weather from Open-Meteo."""
        from providers.weather import OpenMeteoProvider
        
        provider = OpenMeteoProvider()
        result = provider.get_current(
            lat=sample_location["lat"],
            lon=sample_location["lon"]
        )
        
        assert result is not None
        assert "temperature" in result
        
        if RECORD_FIXTURES:
            recorder.save("openmeteo_current", result, {
                "location": sample_location,
                "timestamp": datetime.now().isoformat()
            })
    
    @pytest.mark.system
    def test_openmeteo_forecast(self, sample_location, recorder):
        """Fetch real forecast from Open-Meteo."""
        from providers.weather import OpenMeteoProvider
        
        provider = OpenMeteoProvider()
        result = provider.get_forecast(
            lat=sample_location["lat"],
            lon=sample_location["lon"],
            days=3
        )
        
        assert result is not None
        
        if RECORD_FIXTURES:
            recorder.save("openmeteo_forecast", result)
    
    @pytest.mark.system
    def test_tempest_weather(self, real_secrets, recorder):
        """Fetch real weather from Tempest station."""
        from providers.weather import TempestProvider
        
        token = real_secrets.get("tempest.token")
        station_id = real_secrets.get("tempest.station_id")
        
        if not token or not station_id:
            pytest.skip("Tempest credentials not configured")
        
        provider = TempestProvider(token=token, station_id=station_id)
        result = provider.get_current()
        
        if result:
            if RECORD_FIXTURES:
                recorder.save("tempest_current", result)
        
        # May be None if station offline
        assert result is None or isinstance(result, dict)


class TestSystemPOI:
    """System tests for POI providers."""
    
    @pytest.mark.system
    def test_osm_search(self, sample_location, recorder):
        """Search real POIs from OpenStreetMap."""
        from providers.poi import OSMProvider
        
        provider = OSMProvider()
        result = provider.search(
            lat=sample_location["lat"],
            lon=sample_location["lon"],
            category="restaurant",
            limit=10
        )
        
        assert isinstance(result, list)
        
        if RECORD_FIXTURES and result:
            recorder.save("osm_restaurant_search", result)
    
    @pytest.mark.system
    def test_wikipedia_search(self, sample_location, recorder):
        """Search Wikipedia for nearby articles."""
        from providers.poi import WikipediaProvider
        
        provider = WikipediaProvider()
        result = provider.search(
            lat=sample_location["lat"],
            lon=sample_location["lon"],
            category="unique",
            limit=5
        )
        
        assert isinstance(result, list)
        
        if RECORD_FIXTURES and result:
            recorder.save("wikipedia_nearby", result)


class TestSystemGeocoding:
    """System tests for geocoding providers."""
    
    @pytest.mark.system
    def test_nominatim_reverse(self, sample_location, recorder):
        """Reverse geocode with Nominatim."""
        import time
        time.sleep(1)  # Respect rate limits
        
        from providers.geocoding import NominatimProvider
        
        provider = NominatimProvider()
        result = provider.reverse_geocode(
            lat=sample_location["lat"],
            lon=sample_location["lon"]
        )
        
        assert result is not None
        
        if RECORD_FIXTURES:
            recorder.save("nominatim_reverse", result)
    
    @pytest.mark.system
    def test_google_geocode(self, real_secrets, recorder):
        """Geocode an address with Google."""
        from providers.geocoding import GooglePlacesGeocodingProvider
        
        api_key = real_secrets.get("google.search_key")
        if not api_key:
            pytest.skip("Google API key not configured")
        
        provider = GooglePlacesGeocodingProvider(api_key=api_key)
        result = provider.geocode("Lincoln Memorial, Washington, DC")
        
        assert result is not None
        
        if RECORD_FIXTURES:
            recorder.save("google_geocode", result)


class TestSystemRouting:
    """System tests for routing providers."""
    
    @pytest.mark.system
    def test_osrm_drive_time(self, sample_location, recorder):
        """Calculate real drive time with OSRM."""
        from providers.routing import OSRMProvider
        
        provider = OSRMProvider()
        
        # Washington, DC, to Baltimore
        result = provider.get_drive_time(
            origin_lat=sample_location["lat"],
            origin_lon=sample_location["lon"],
            dest_lat=39.2904,
            dest_lon=-76.6122
        )
        
        assert result is not None
        assert result.get("duration_seconds") > 0
        
        if RECORD_FIXTURES:
            recorder.save("osrm_town_to_city", result)


class TestSystemPhoto:
    """System tests for photo providers."""
    
    @pytest.mark.system
    def test_flickr_search(self, real_secrets, sample_location, recorder):
        """Search photos from Flickr."""
        from providers.photo import FlickrProvider
        
        api_key = real_secrets.get("flickr.key")
        if not api_key:
            pytest.skip("Flickr API key not configured")
        
        provider = FlickrProvider(api_key=api_key)
        result = provider.search(
            "Lincoln Memorial",
            lat=sample_location["lat"],
            lon=sample_location["lon"]
        )
        
        if RECORD_FIXTURES and result:
            recorder.save("flickr_search", {"url": result})
        
        # May or may not find photos
        assert result is None or result.startswith("https://")
    
    @pytest.mark.system
    def test_wikimedia_geo_search(self, sample_location, recorder):
        """Search Wikimedia Commons by geo location."""
        from providers.photo import WikimediaProvider
        
        provider = WikimediaProvider()
        results = provider.search_multiple(
            "Lincoln Memorial",
            lat=sample_location["lat"],
            lon=sample_location["lon"],
            limit=5
        )
        
        assert isinstance(results, list)
        
        if RECORD_FIXTURES and results:
            recorder.save("wikimedia_geo", results)


class TestSystemLLM:
    """System tests for LLM providers."""
    
    @pytest.mark.system
    def test_gemini_complete(self, real_secrets, recorder):
        """Test Gemini text completion."""
        from providers.llm import GeminiProvider
        
        api_key = real_secrets.get("gemini.key")
        if not api_key:
            pytest.skip("Gemini API key not configured")
        
        provider = GeminiProvider(api_key=api_key)
        result = provider.complete(
            "List 3 restaurants in Washington, DC. Reply with just the names, one per line."
        )
        
        assert result is not None
        assert len(result) > 10
        
        if RECORD_FIXTURES:
            recorder.save("gemini_poi_prompt", {"prompt": "...", "response": result})
    
    @pytest.mark.system
    def test_gemini_json(self, real_secrets, recorder):
        """Test Gemini JSON completion."""
        from providers.llm import GeminiProvider
        
        api_key = real_secrets.get("gemini.key")
        if not api_key:
            pytest.skip("Gemini API key not configured")
        
        provider = GeminiProvider(api_key=api_key)
        result = provider.complete_json(
            'Return a JSON object with keys "city" and "state" for Springfield, Illinois.'
        )
        
        assert result is not None
        assert "city" in result or "state" in result
        
        if RECORD_FIXTURES:
            recorder.save("gemini_json_response", result)


class TestSystemHardware:
    """System tests for hardware providers."""
    
    @pytest.mark.system
    def test_victron_status(self, real_secrets, recorder):
        """Fetch real Victron VRM status."""
        from providers.hardware import VictronProvider
        
        token = real_secrets.get("victron.token")
        installation_id = real_secrets.get("victron.installation_id")
        
        if not token or not installation_id:
            pytest.skip("Victron credentials not configured")
        
        provider = VictronProvider(token=token, installation_id=installation_id)
        result = provider.get_status()
        
        if RECORD_FIXTURES and result:
            recorder.save("victron_status", result)
        
        # May be None if system offline
        assert result is None or isinstance(result, dict)
    
    @pytest.mark.system
    def test_peplink_status(self, real_secrets, recorder):
        """Fetch real Peplink router status."""
        from providers.hardware import PeplinkProvider
        
        host = real_secrets.get("peplink.host") or real_secrets.get("peplink.ip")
        username = real_secrets.get("peplink.username") or real_secrets.get("peplink.user")
        password = real_secrets.get("peplink.password")
        
        if not all([host, username, password]):
            pytest.skip("Peplink credentials not configured")
        
        provider = PeplinkProvider(host=host, username=username, password=password)
        result = provider.get_status()
        
        if RECORD_FIXTURES and result:
            recorder.save("peplink_status", result)
        
        # May be None if router offline
        assert result is None or isinstance(result, dict)


class TestSystemEducation:
    """System tests for education providers."""
    
    @pytest.mark.system
    def test_canvas_courses(self, real_secrets, recorder):
        """Fetch real Canvas courses."""
        from providers.education import CanvasProvider
        
        domain = real_secrets.get("canvas.domain") or real_secrets.get("canvas.url")
        token = real_secrets.get("canvas.token")
        
        if not domain or not token:
            pytest.skip("Canvas credentials not configured")
        
        # Extract domain from URL if needed
        if domain.startswith("https://"):
            domain = domain.replace("https://", "").split("/")[0]
        
        provider = CanvasProvider(domain=domain, token=token)
        result = provider.get_courses()
        
        assert isinstance(result, list)
        
        if RECORD_FIXTURES and result:
            # Anonymize course names for fixture
            anonymized = [{"id": c.get("id"), "name": f"Course {i}"} for i, c in enumerate(result)]
            recorder.save("canvas_courses", anonymized)
