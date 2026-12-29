"""
Tests for Smart Home Providers (Circle).

Run with: pytest tests/test_smarthome_providers.py -v
"""

import os

import pytest
from unittest.mock import patch, MagicMock

from providers.smarthome import CircleProvider


class TestCircleProvider:
    """Test Circle parental control provider."""
    
    def test_no_credentials_not_configured(self):
        """Provider without credentials should not be configured."""
        provider = CircleProvider(username="", password="")
        
        assert provider.is_configured is False
    
    def test_with_admin_token_is_configured(self):
        """Provider with admin_token should be configured."""
        provider = CircleProvider(admin_token="pre-authenticated-token")
        
        assert provider.is_configured is True
    
    def test_with_username_password_is_configured(self):
        """Provider with username/password should be configured."""
        provider = CircleProvider(username="parent@example.com", password="password")
        
        assert provider.is_configured is True
    
    @patch('urllib.request.urlopen')
    def test_network_error_returns_empty(self, mock_urlopen):
        """Network errors should return empty/None gracefully."""
        mock_urlopen.side_effect = Exception("Connection refused")
        
        provider = CircleProvider(username="parent@example.com", password="password")
        result = provider.list_profiles()
        
        assert result == []
    
    def test_name_property(self):
        """Provider name should be 'circle'."""
        provider = CircleProvider(username="parent@example.com", password="password")
        assert provider.name == "circle"
    
    def test_default_device_id(self):
        """Provider should have default device_id."""
        provider = CircleProvider(username="parent@example.com", password="password")
        
        assert provider._device_id is not None
        assert len(provider._device_id) > 0


class TestSmartHomeIntegration:
    """Integration tests for smart home providers."""
    
    @pytest.mark.integration
    def test_circle_real_api(self, real_secrets):
        """Test Circle with real API credentials.

        Signs in to the family's own account, and repeated bad sign-ins could
        lock it, so an ordinary run of the suite must not reach this.
        """
        if os.environ.get("CIRCLE_LIVE_TEST") != "1":
            pytest.skip("Set CIRCLE_LIVE_TEST=1 to sign in to the real Circle account")

        username = real_secrets.get("circle.username") or real_secrets.get("circle.email")
        password = real_secrets.get("circle.password")
        admin_token = real_secrets.get("circle.admin_token")
        
        if not (admin_token or (username and password)):
            pytest.skip("Circle credentials not configured")
        
        provider = CircleProvider(
            username=username or "",
            password=password or "",
            admin_token=admin_token or ""
        )
        result = provider.list_profiles()
        
        # Should get some profiles (or None if no Circle device)
        assert result is None or isinstance(result, list)
