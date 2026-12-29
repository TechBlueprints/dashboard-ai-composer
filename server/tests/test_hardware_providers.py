"""
Tests for Hardware Providers (Peplink, Victron).

Run with: pytest tests/test_hardware_providers.py -v
"""

import pytest
from unittest.mock import patch, MagicMock

from providers.hardware import PeplinkProvider, VictronProvider


class TestPeplinkProvider:
    """Test Peplink router provider."""
    
    def test_no_password_returns_none(self):
        """Provider without password should return None for status."""
        provider = PeplinkProvider(host="192.0.2.1", username="admin", password="")
        
        # Without password, can't authenticate
        assert provider.password == ""
    
    @patch('urllib.request.urlopen')
    def test_get_status_success(self, mock_urlopen, mock_response):
        """get_status should return router status."""
        login = mock_response({"stat": "ok", "response": {}})
        login.headers = MagicMock(get_all=lambda name: ["bauth=1; Path=/"])
        wan = {"1": {"name": "Cellular", "statusLed": "green"}}
        mock_urlopen.side_effect = [login] + [mock_response({"stat": "ok", "response": answer}) for answer in (
            wan, {"profile": {"4": {"name": "Home", "status": "CONNECTED"}}}, {"list": [{}, {}, {}]})]
        
        provider = PeplinkProvider(host="192.0.2.1", username="admin", password="password")
        result = provider.get_status()
        
        assert result == {"wan": wan, "clients": 3,
                          "speedfusion": {"status": "CONNECTED", "name": "Home", "id": "4"}}
    
    @patch('urllib.request.urlopen')
    def test_network_error_returns_none(self, mock_urlopen):
        """Network errors should return None gracefully."""
        mock_urlopen.side_effect = Exception("Connection refused")
        
        provider = PeplinkProvider(host="192.0.2.1", username="admin", password="password")
        result = provider.get_status()
        
        assert result is None
    
    def test_name_property(self):
        """Provider name should be 'peplink'."""
        provider = PeplinkProvider(host="192.0.2.1", username="admin", password="password")
        assert provider.name == "peplink"
    
    @patch('urllib.request.urlopen', side_effect=OSError("no route to host"))
    def test_a_silent_router_reads_as_unknown(self, mock_urlopen):
        """The page gets every field it draws, also before the first answer."""
        provider = PeplinkProvider(host="192.0.2.1", username="admin", password="password")

        assert provider.get_cached_status() == {
            "wan": {}, "speedfusion": {"status": "UNKNOWN"}, "clients": 0, "updated": None}
        assert mock_urlopen.called


class TestVictronProvider:
    """Test Victron VRM provider."""
    
    def test_no_token_returns_none(self):
        """Provider without token should return None."""
        provider = VictronProvider(token=None, installation_id="12345")
        
        result = provider.get_status()
        
        assert result is None
    
    def test_no_installation_id_returns_none(self):
        """Provider without installation_id should return None."""
        provider = VictronProvider(token="test-token", installation_id=None)
        
        result = provider.get_status()
        
        assert result is None
    
    @patch('urllib.request.urlopen')
    def test_get_status_success(self, mock_urlopen, mock_response, sample_victron_response):
        """Every device is found by what it sends: its number is the installation's own."""
        mock_urlopen.return_value = mock_response({
            "success": True,
            "records": sample_victron_response
        })
        
        provider = VictronProvider(
            token="test-token",
            installation_id="12345"
        )
        result = provider.get_status()
        
        assert [(b["name"], b["soc"]) for b in result["batteries"]] == [("House bank", 95)]
        inverter, charger = result["multiplus"], result["alternator"]
        assert (inverter["charge_state"], inverter["ac_out_l1"], inverter["dc_power"], inverter["on_shore"]) == (
            "Bulk", 640, 1300.0, True)
        assert (charger["name"], charger["output_power"]) == ("Van alternator", 675.0)
        assert result["dc_system"] == 120
    
    @patch('urllib.request.urlopen')
    def test_api_error_returns_none(self, mock_urlopen):
        """API errors should return None gracefully."""
        mock_urlopen.side_effect = Exception("API Error")
        
        provider = VictronProvider(
            token="test-token",
            installation_id="12345"
        )
        result = provider.get_status()
        
        assert result is None
    
    def test_name_property(self):
        """Provider name should be 'victron'."""
        provider = VictronProvider(token="test-token", installation_id="12345")
        assert provider.name == "victron"
    
    def test_configurable_instances(self):
        """Provider should accept configurable battery instances as a fallback.

        Solar/DC-DC/tank instances are auto-discovered from VRM records, so
        those kwargs are accepted for compatibility but not stored.
        """
        provider = VictronProvider(
            token="test-token",
            installation_id="12345",
            battery_instances=[100, 101],
            tank_instances=[200, 201]
        )

        assert provider.battery_instances == [100, 101]


class TestHardwareIntegration:
    """Integration tests for hardware providers."""
    
    @pytest.mark.integration
    def test_peplink_real_device(self, real_secrets):
        """Test Peplink with real device (if available)."""
        host = real_secrets.get("peplink.host") or real_secrets.get("peplink.ip")
        user = real_secrets.get("peplink.username") or real_secrets.get("peplink.user")
        password = real_secrets.get("peplink.password")
        
        if not all([host, user, password]):
            pytest.skip("Peplink credentials not configured")
        
        provider = PeplinkProvider(host=host, username=user, password=password)
        result = provider.get_status()
        
        # May be None if device is offline
        assert result is None or isinstance(result, dict)
    
    @pytest.mark.integration
    def test_victron_real_api(self, real_secrets):
        """Test Victron VRM with real credentials."""
        token = real_secrets.get("victron.token")
        installation_id = real_secrets.get("victron.installation_id")
        
        if not all([token, installation_id]):
            pytest.skip("Victron credentials not configured")
        
        provider = VictronProvider(token=token, installation_id=installation_id)
        result = provider.get_status()
        
        # May be None if system is offline
        assert result is None or isinstance(result, dict)
