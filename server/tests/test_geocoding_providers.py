"""
Tests for Geocoding Providers (Nominatim, Google Places).

Run with: pytest tests/test_geocoding_providers.py -v
"""

import pytest
from unittest.mock import patch, MagicMock

from providers.geocoding import NominatimProvider, GooglePlacesGeocodingProvider
from providers.geocoding import nominatim as nominatim_module


class TestNominatimProvider:
    """Test Nominatim (OpenStreetMap) geocoding provider."""

    @pytest.fixture(autouse=True)
    def clear_nominatim_caches(self):
        """The provider caches results at module level; clear between tests
        so a cached success from one test doesn't mask a mocked error in another."""
        with nominatim_module._cache_lock:
            nominatim_module._geocode_cache.clear()
            nominatim_module._reverse_cache.clear()
        yield


    @patch('urllib.request.urlopen')
    def test_reverse_geocode_success(self, mock_urlopen, mock_response, sample_nominatim_response):
        """reverse_geocode should return location name."""
        mock_urlopen.return_value = mock_response(sample_nominatim_response)
        
        provider = NominatimProvider()
        result = provider.reverse_geocode(lat=44.20, lon=-72.70)
        
        assert result is not None
        assert isinstance(result, str)
    
    @patch('urllib.request.urlopen')
    def test_geocode_success(self, mock_urlopen, mock_response):
        """geocode should return coordinates for an address."""
        # Nominatim returns a list from the search endpoint
        response = [{
            "place_id": 12345,
            "lat": "44.20",
            "lon": "-72.70",
            "display_name": "Quarry City, Vermont, USA",
            "osm_id": 67890,
            "type": "city",
            "class": "place",
        }]
        mock_urlopen.return_value = mock_response(response)
        
        provider = NominatimProvider()
        result = provider.geocode("Quarry City, Vermont")
        
        assert (result["lat"], result["lon"]) == pytest.approx((44.20, -72.70))
    
    @patch('urllib.request.urlopen')
    def test_api_error_returns_none(self, mock_urlopen):
        """API errors should return None gracefully."""
        mock_urlopen.side_effect = Exception("API Error")
        
        provider = NominatimProvider()
        result = provider.reverse_geocode(lat=44.20, lon=-72.70)
        
        assert result is None
    
    def test_name_property(self):
        """Provider name should be 'nominatim'."""
        provider = NominatimProvider()
        assert provider.name == "nominatim"
    
    def test_custom_user_agent(self):
        """Should accept custom user agent."""
        provider = NominatimProvider(user_agent="test-app/1.0")
        
        assert "test-app" in provider._user_agent


class TestGooglePlacesGeocodingProvider:
    """Test Google Places geocoding provider."""
    
    def test_no_api_key_returns_none(self):
        """Provider without API key should return None."""
        provider = GooglePlacesGeocodingProvider(api_key=None)
        
        result = provider.geocode("Quarry City, Vermont")
        
        assert result is None
    
    @patch('urllib.request.urlopen')
    def test_geocode_success(self, mock_urlopen, mock_response):
        """geocode should return coordinates."""
        response = {
            "places": [{
                "location": {"latitude": 44.20, "longitude": -72.70},
                "displayName": {"text": "Quarry City, VT, USA"},
                "id": "ChIJ12345",
            }]
        }
        mock_urlopen.return_value = mock_response(response)
        
        provider = GooglePlacesGeocodingProvider(api_key="test-key")
        result = provider.geocode("Quarry City, Vermont")
        
        assert (result["lat"], result["lon"]) == (44.20, -72.70)
    
    @patch('urllib.request.urlopen')
    def test_reverse_geocode_success(self, mock_urlopen, mock_response):
        """reverse_geocode should return location name."""
        response = {
            "results": [{
                "formatted_address": "Quarry City, VT 05060, USA",
            }],
            "status": "OK"
        }
        mock_urlopen.return_value = mock_response(response)
        
        provider = GooglePlacesGeocodingProvider(api_key="test-key")
        result = provider.reverse_geocode(lat=44.20, lon=-72.70)
        
        assert result == "Quarry City"
    
    def test_name_property(self):
        """Provider name should be 'google-places'."""
        provider = GooglePlacesGeocodingProvider(api_key="test-key")
        assert provider.name == "google-places"


class TestGeocodingIntegration:
    """Integration tests for geocoding providers."""
    
    @pytest.mark.integration
    def test_nominatim_real_api(self, sample_location):
        """Test Nominatim with real API (no key needed, but rate limited)."""
        import time
        time.sleep(1)  # Respect rate limits
        
        provider = NominatimProvider()
        result = provider.reverse_geocode(
            lat=sample_location["lat"],
            lon=sample_location["lon"]
        )
        
        assert result is not None
        assert isinstance(result, str)
    
    @pytest.mark.integration
    def test_google_geocoding_real_api(self, google_api_key, sample_location):
        """Test Google Places with real API key."""
        provider = GooglePlacesGeocodingProvider(api_key=google_api_key)
        
        result = provider.reverse_geocode(
            lat=sample_location["lat"],
            lon=sample_location["lon"]
        )
        
        # May return None or string
        assert result is None or isinstance(result, str)
