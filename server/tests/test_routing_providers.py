"""
Tests for Routing Providers (OSRM).

Run with: pytest tests/test_routing_providers.py -v
"""

import pytest
from unittest.mock import patch, MagicMock

from providers.routing import OSRMProvider


class TestOSRMProvider:
    """Test OSRM routing provider."""
    
    @patch('urllib.request.urlopen')
    def test_get_drive_time_success(self, mock_urlopen, mock_response):
        """get_drive_time should return duration and distance."""
        response = {
            "code": "Ok",
            "routes": [{
                "duration": 1200,  # 20 minutes
                "distance": 15000,  # 15 km
            }]
        }
        mock_urlopen.return_value = mock_response(response)
        
        provider = OSRMProvider()
        result = provider.get_drive_time(
            origin_lat=44.20, origin_lon=-72.70,
            dest_lat=44.50, dest_lon=-73.00
        )
        
        assert result is not None
        assert result.get("duration_seconds") == 1200
        assert result.get("distance_meters") == 15000
    
    @patch('urllib.request.urlopen')
    def test_get_drive_times_batch_success(self, mock_urlopen, mock_response, sample_osrm_table_response):
        """get_drive_times_batch should return times for multiple destinations."""
        mock_urlopen.return_value = mock_response(sample_osrm_table_response)
        
        provider = OSRMProvider()
        destinations = [
            {"lat": 44.22, "lon": -72.72},
            {"lat": 44.3, "lon": -72.8},
        ]
        
        results = provider.get_drive_times_batch(
            origin_lat=44.20, origin_lon=-72.70,
            destinations=destinations
        )
        
        assert len(results) == 2
        # First destination: 600 seconds
        assert results[0] is None or results[0].get("duration_seconds") == 600
    
    @patch('urllib.request.urlopen')
    def test_filter_by_drive_time(self, mock_urlopen, mock_response):
        """filter_by_drive_time should filter POIs by max drive time."""
        response = {
            "code": "Ok",
            "durations": [[0, 900, 2400]],  # 0, 15min, 40min
            "distances": [[0, 10000, 30000]],
        }
        mock_urlopen.return_value = mock_response(response)
        
        provider = OSRMProvider()
        pois = [
            {"name": "Close Place", "lat": 44.22, "lon": -72.72},
            {"name": "Far Place", "lat": 44.6, "lon": -73.1},
        ]
        
        result = provider.filter_by_drive_time(
            origin_lat=44.20, origin_lon=-72.70,
            pois=pois,
            max_minutes=30
        )
        
        # Only the close place should be included (15 min < 30 min)
        assert len(result) == 1
        assert result[0]["name"] == "Close Place"
    
    @patch('urllib.request.urlopen')
    def test_api_error_returns_none(self, mock_urlopen):
        """API errors should return None gracefully."""
        mock_urlopen.side_effect = Exception("API Error")
        
        provider = OSRMProvider()
        result = provider.get_drive_time(
            origin_lat=44.20, origin_lon=-72.70,
            dest_lat=44.50, dest_lon=-73.00
        )
        
        assert result is None
    
    @pytest.mark.parametrize("up", [True, False])
    def test_one_place_with_no_position_does_not_lose_the_others(self, monkeypatch, up):
        """It ended the whole filter, and nothing was left of the list."""
        provider = OSRMProvider()
        monkeypatch.setattr(provider, "get_drive_times_batch", lambda lat, lon, places: [
            {"duration_seconds": 600, "distance_meters": 9000} if up and p["name"] == "Mill" else None for p in places])
        places = [{"name": "Nowhere", "lat": None, "lon": None}, {"name": "Mill", "lat": 44.22, "lon": -72.72},
                  {"name": "Barn", "lat": 44.21, "lon": -72.71}, {"name": "Coast", "lat": 40.0, "lon": -70.0}]
        kept = provider.filter_by_drive_time(44.20, -72.70, places, max_minutes=30)
        assert [p["name"] for p in kept] == ["Mill", "Barn"]
        assert kept[1]["drive_time_estimated"] is True

    def test_the_public_server_is_asked_over_https(self):
        """The address of every place on the list goes there, and one's own."""
        assert OSRMProvider()._base_url.startswith("https://")

    def test_name_property(self):
        """Provider name should be 'osrm'."""
        provider = OSRMProvider()
        assert provider.name == "osrm"
    
    @patch('urllib.request.urlopen')
    def test_batch_empty_destinations(self, mock_urlopen):
        """Empty destinations should return empty list."""
        provider = OSRMProvider()
        
        result = provider.get_drive_times_batch(
            origin_lat=44.20, origin_lon=-72.70,
            destinations=[]
        )
        
        assert result == []
        mock_urlopen.assert_not_called()


class TestOSRMIntegration:
    """Integration tests for OSRM (uses public demo server)."""
    
    @pytest.mark.integration
    def test_real_drive_time(self, sample_location):
        """Test OSRM with real API (public demo server)."""
        provider = OSRMProvider()
        
        # Washington, DC, to Baltimore
        result = provider.get_drive_time(
            origin_lat=sample_location["lat"],
            origin_lon=sample_location["lon"],
            dest_lat=39.2904,
            dest_lon=-76.6122
        )
        
        assert result is not None
        # Should be roughly an hour
        assert 1000 < result.get("duration_seconds", 0) < 5000
