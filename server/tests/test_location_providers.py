"""
Tests for Location Providers (PeplinkGPS, Manual, IPGeolocation).

Run with: pytest tests/test_location_providers.py -v
"""

import json
from datetime import date

import pytest
from unittest.mock import patch, MagicMock

from providers.location import (
    CellTowerProvider,
    PeplinkGPSProvider,
    ManualProvider,
    IPGeolocationProvider,
)
from providers.location.manual import manual_location_expired


class TestPeplinkGPSProvider:
    """Test Peplink GPS location provider."""
    
    def test_no_password_returns_none(self):
        """Provider without password should return None."""
        provider = PeplinkGPSProvider(host="192.0.2.1", username="admin", password="")
        
        result = provider.get_location()
        
        assert result is None
    
    @patch('urllib.request.urlopen')
    def test_get_location_success(self, mock_urlopen, mock_response):
        """get_location should return coordinates from Peplink GPS."""
        login_response = mock_response({"stat": "ok", "response": {}})
        login_response.headers = MagicMock(get_all=lambda name: ["bauth=1; Path=/"])
        gps_response = mock_response({
            "stat": "ok",
            "response": {
                "location": {
                    "latitude": 44.20,
                    "longitude": -72.70,
                    "altitude": 210,
                    "speed": 0,
                }
            }
        })
        mock_urlopen.side_effect = [login_response, gps_response]
        
        provider = PeplinkGPSProvider(host="192.0.2.1", username="admin", password="password")
        result = provider.get_location()
        
        assert result == {"lat": 44.20, "lon": -72.70, "accuracy": 10,
                          "source": "peplink-gps", "speed": 0}
    
    def test_name_property(self):
        """Provider name should be 'peplink-gps'."""
        provider = PeplinkGPSProvider(host="192.0.2.1", username="admin", password="password")
        assert provider.name == "peplink-gps"
    
    def test_priority(self):
        """GPS should have high priority (low number)."""
        provider = PeplinkGPSProvider(host="192.0.2.1", username="admin", password="password")
        assert provider.priority <= 150


class TestCellTowerProvider:
    """The place of the cell tower the router is on, asked for when it has no GPS fix."""

    @pytest.fixture
    def router(self, monkeypatch):
        """A router whose session ends, and Google's answer for its tower."""
        class Router:
            session, logins, wan = 0, 0, {"1": {"type": "ethernet"}, "2": {
                "type": "cellular", "cellular": {"mcc": "001", "mnc": "01", "cellTower": {
                    "cellId": 1234, "tac": 56}}}, "order": [1, 2]}

            def __call__(self, request, timeout=None, context=None):
                answer, headers = {"stat": "fail", "code": 401}, []
                if request.full_url.startswith("https://www.googleapis.com/"):
                    tower = json.loads(request.data)["cellTowers"][0]
                    assert (tower["cellId"], tower["mobileCountryCode"]) == (1234, 1)
                    answer = {"location": {"lat": 10.5, "lng": -20.5}, "accuracy": 900}
                elif request.full_url.endswith("/api/login"):
                    self.logins += 1
                    self.session = self.logins
                    answer, headers = {"stat": "ok"}, [f"bauth={self.session}; Path=/"]
                elif request.get_header("Cookie") == f"bauth={self.session}":
                    answer = {"stat": "ok", "response": self.wan}
                response = MagicMock()
                response.read.return_value = json.dumps(answer).encode()
                response.headers.get_all.return_value = headers
                response.__enter__.return_value = response
                return response
        router = Router()
        monkeypatch.setattr("urllib.request.urlopen", router)
        return router

    def test_it_signs_in_again_when_the_session_has_ended(self, router):
        """Asked once a trip or so: the second time the session was over, and it said
        nothing from then on, until the server was started again."""
        provider = CellTowerProvider("192.0.2.1", "viewer", "test-password", "test-key")
        assert provider.get_location() == {
            "lat": 10.5, "lon": -20.5, "accuracy": 900, "source": "cell-tower"}
        router.session = "another one"
        assert provider.get_location()["source"] == "cell-tower"
        assert router.logins == 2

    def test_google_is_asked_about_one_tower_once_in_a_while(self, router, monkeypatch):
        """Each question is paid, and the position is asked for every five seconds."""
        asked, now = [], [1000.0]
        provider = CellTowerProvider("192.0.2.1", "viewer", "test-password", "test-key")
        ask = provider._ask_google
        monkeypatch.setattr(provider, "_ask_google", lambda tower: asked.append(tower["cell_id"]) or ask(tower))
        monkeypatch.setattr("providers.location.cell_tower.time.monotonic", lambda: now[0])
        for _ in range(100):
            assert provider.get_location()["lat"] == 10.5
            now[0] += 5
        assert asked == [1234]
        now[0] += provider.ASK_AGAIN_SECONDS
        provider.get_location()
        assert asked == [1234, 1234]
        # Another tower: at once, and again in a minute, as the stand-in for Google knows only the first
        tower = router.wan["2"]["cellular"]["cellTower"]
        tower["cellId"] = 99
        for wait in (0, 30, 30, 5):
            now[0] += wait
            assert provider.get_location() is None
        assert asked == [1234, 1234, 99, 99]
        # Back and forth between the two costs nothing for the one that is known
        for _ in range(50):
            tower["cellId"] = 1234
            assert provider.get_location()["lat"] == 10.5
            tower["cellId"] = 99
            provider.get_location()
        assert asked == [1234, 1234, 99, 99]

    def test_a_known_tower_stays_known_while_google_is_silent(self, router, monkeypatch):
        """A tower does not move. Asked for again after a day, without an answer, its place was gone."""
        now = [1000.0]
        provider = CellTowerProvider("192.0.2.1", "viewer", "test-password", "test-key")
        monkeypatch.setattr("providers.location.cell_tower.time.monotonic", lambda: now[0])
        place = provider.get_location()
        monkeypatch.setattr(provider, "_ask_google", lambda tower: None)
        now[0] += provider.ASK_AGAIN_SECONDS
        assert provider.get_location() == place

    def test_no_cellular_connection_is_no_place(self, router):
        provider = CellTowerProvider("192.0.2.1", "viewer", "test-password", "test-key")
        for wan in ({}, {"1": {"type": "ethernet"}}, {"2": {"type": "cellular", "cellular": None}}):
            router.wan = wan
            assert provider.get_location() is None


class TestManualProvider:
    """Test manual (config-based) location provider."""
    
    def test_returns_configured_location(self):
        """Provider should return manually configured coordinates."""
        provider = ManualProvider(latitude=44.20, longitude=-72.70)
        
        result = provider.get_location()
        
        assert result is not None
        assert abs(result.get("lat", 0) - 44.20) < 0.01
        assert abs(result.get("lon", 0) - (-72.70)) < 0.01
        assert result.get("source") == "manual"
    
    def test_no_coordinates_returns_none(self):
        """Provider without coordinates should return None."""
        provider = ManualProvider(latitude=None, longitude=None)
        
        result = provider.get_location()
        
        assert result is None
    
    def test_name_property(self):
        """Provider name should be 'manual'."""
        provider = ManualProvider(latitude=43.3, longitude=-72.0)
        assert provider.name == "manual"
    
    def test_medium_low_priority(self):
        """Manual should have medium-low priority as fallback."""
        provider = ManualProvider(latitude=43.3, longitude=-72.0)
        assert provider.priority >= 200


class TestManualLocationUntil:
    """location.until ends a manual location after its last day."""

    @pytest.mark.parametrize("until,today,expired", [
        ("2031-03-14", date(2031, 3, 1), False),
        ("2031-03-14", date(2031, 3, 14), False),   # the last day still counts
        ("2031-03-14", date(2031, 3, 15), True),
        ("", date(2031, 3, 15), False),
        (None, date(2031, 3, 15), False),
        ("Mar 14", date(2031, 3, 15), False),        # unreadable = no end date
    ])
    def test_expired(self, until, today, expired):
        assert manual_location_expired(until, today) is expired

    def test_provider_stops_after_the_last_day(self):
        kwargs = {"latitude": 28.50, "longitude": -81.30}
        assert ManualProvider(**kwargs, until="2999-01-01").get_location()
        assert ManualProvider(**kwargs, until="2020-01-01").get_location() is None

    def test_registry_passes_until(self):
        from providers.registry import instantiate_provider
        secrets = {"location.latitude": "28.50", "location.longitude": "-81.30",
                   "location.until": "2020-01-01"}
        provider = instantiate_provider("location", "manual", secrets)
        assert provider.until == "2020-01-01"

    def test_server_drops_name_and_anchor(self, monkeypatch):
        import dashboard_server as ds
        ctx = MagicMock(manual_location_name="Example Resort")
        motion = MagicMock()
        for name, value in {
            "MANUAL_LATITUDE": 28.50, "MANUAL_LONGITUDE": -81.30,
            "MANUAL_LOCATION_NAME": "Example Resort",
            "MANUAL_LOCATION_SUB": "Example Lodge",
            "MANUAL_LOCATION_UNTIL": "2999-01-01",
            "feed_ctx": ctx, "motion_manager": motion,
        }.items():
            monkeypatch.setattr(ds, name, value)

        assert ds.expire_manual_location() is False
        assert ctx.manual_location_name == "Example Resort"
        motion.clear_anchor.assert_not_called()

        monkeypatch.setattr(ds, "MANUAL_LOCATION_UNTIL", "2020-01-01")
        assert ds.expire_manual_location() is True
        assert ds.MANUAL_LATITUDE is None and ds.MANUAL_LOCATION_NAME == ""
        assert ctx.manual_location_name == ""
        motion.clear_anchor.assert_called_once()
        assert ds.expire_manual_location() is False   # only once


class TestIPGeolocationProvider:
    """Test IP-based geolocation provider."""
    
    @patch('urllib.request.urlopen')
    def test_get_location_success(self, mock_urlopen, mock_response):
        """get_location should return coordinates from IP lookup."""
        response = {
            "status": "success",
            "lat": 44.20,
            "lon": -72.70,
            "city": "Quarry City",
            "country": "US",
        }
        mock_urlopen.return_value = mock_response(response)
        
        provider = IPGeolocationProvider()
        result = provider.get_location()
        
        assert (result["lat"], result["lon"], result["source"]) == (44.20, -72.70, "ip-geolocation")
    
    @patch('urllib.request.urlopen')
    def test_api_error_returns_none(self, mock_urlopen):
        """API errors should return None gracefully."""
        mock_urlopen.side_effect = Exception("API Error")
        
        provider = IPGeolocationProvider()
        result = provider.get_location()
        
        assert result is None
    
    def test_name_property(self):
        """Provider name should be 'ip-geolocation'."""
        provider = IPGeolocationProvider()
        assert provider.name == "ip-geolocation"


class TestLocationProviderIntegration:
    """Integration tests for location providers."""
    
    @pytest.mark.integration
    def test_ip_geolocation_real_api(self):
        """Test IP geolocation with real API."""
        provider = IPGeolocationProvider()
        result = provider.get_location()
        
        # Should get some location (may not be accurate)
        assert result and result["lat"] is not None and result["lon"] is not None
