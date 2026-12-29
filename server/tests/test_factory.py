"""
Tests for Provider Factory and Registry.

Run with: pytest tests/test_factory.py -v
"""

import pytest
from unittest.mock import MagicMock

from providers.factory import ProviderFactory
from providers.registry import get_provider_class, instantiate_provider, list_providers


class TestProviderRegistry:
    """Test the provider registry functions."""
    
    def test_get_provider_class(self):
        """Should return registered provider class."""
        from providers.poi.osm import OSMProvider

        cls = get_provider_class("poi", "osm")

        assert cls == OSMProvider

    def test_unknown_provider_returns_none(self):
        """Unknown provider should return None."""
        cls = get_provider_class("poi", "nonexistent-provider")

        assert cls is None

    def test_unknown_type_returns_none(self):
        """Unknown provider type should return None."""
        cls = get_provider_class("nonexistent-type", "osm")

        assert cls is None
    
    def test_lists_available_providers(self):
        """Should list available providers for a type."""
        providers = list_providers("poi")
        
        assert isinstance(providers, list)
        # Should have at least some POI providers
        assert len(providers) >= 1
    
    def test_instantiate_provider(self):
        """Should instantiate provider with secrets."""
        secrets = MagicMock()
        secrets.get.return_value = "test-key"
        config = MagicMock()
        config.get.return_value = None

        provider = instantiate_provider("poi", "foursquare", secrets, config)

        assert provider.name == "foursquare"


class TestProviderFactory:
    """Test the provider factory."""
    
    def test_poi_returns_provider(self, mock_secrets, mock_config):
        """poi() should return a POI provider."""
        factory = ProviderFactory(config=mock_config, secrets=mock_secrets)
        
        provider = factory.poi()
        
        assert provider is not None
    
    def test_weather_returns_provider(self, mock_secrets, mock_config):
        """weather() should return a weather provider."""
        factory = ProviderFactory(config=mock_config, secrets=mock_secrets)
        
        provider = factory.weather()
        
        assert provider is not None
    
    def test_llm_returns_provider(self, mock_secrets, mock_config):
        """llm() should return an LLM provider."""
        factory = ProviderFactory(config=mock_config, secrets=mock_secrets)
        
        provider = factory.llm()
        
        assert provider is not None
    
    def test_photo_returns_provider(self, mock_secrets, mock_config):
        """photo() should return a photo provider."""
        factory = ProviderFactory(config=mock_config, secrets=mock_secrets)
        
        provider = factory.photo()
        
        assert provider is not None
    
    def test_routing_returns_provider(self, mock_secrets, mock_config):
        """routing() should return a routing provider."""
        factory = ProviderFactory(config=mock_config, secrets=mock_secrets)
        
        provider = factory.routing()
        
        assert provider is not None
    
    def test_geocoding_returns_provider(self, mock_secrets, mock_config):
        """geocoding() should return a geocoding provider."""
        factory = ProviderFactory(config=mock_config, secrets=mock_secrets)
        
        provider = factory.geocoding()
        
        assert provider is not None
    
    def test_hardware_returns_provider(self, mock_secrets, mock_config):
        """hardware() should return hardware provider by device."""
        factory = ProviderFactory(config=mock_config, secrets=mock_secrets)
        
        assert factory.hardware("peplink").name == "peplink"
    
    def test_education_returns_provider(self, mock_secrets, mock_config):
        """education() should return education provider."""
        factory = ProviderFactory(config=mock_config, secrets=mock_secrets)
        
        assert factory.education("canvas").name == "canvas"


class TestProviderFactoryCaching:
    """Test factory caching behavior."""
    
    def test_caches_provider_instances(self, mock_secrets, mock_config):
        """Factory should cache provider instances."""
        factory = ProviderFactory(config=mock_config, secrets=mock_secrets)
        
        provider1 = factory.weather()
        provider2 = factory.weather()
        
        # Should return same instance
        assert provider1 is provider2
    
    def test_set_location_callback(self, mock_secrets, mock_config):
        """Should allow setting location callback."""
        factory = ProviderFactory(config=mock_config, secrets=mock_secrets)
        
        callback = lambda: (44.20, -72.70)
        factory.set_location_callback(callback)
        
        # Should not raise
        assert factory._get_location is not None
    
    def test_set_log_func(self, mock_secrets, mock_config):
        """Should allow setting log function."""
        factory = ProviderFactory(config=mock_config, secrets=mock_secrets)
        
        logs = []
        factory.set_log_func(lambda msg: logs.append(msg))
        
        # Log something through factory
        factory._log("test message")
        assert "test message" in logs


class TestProviderFactoryWithCache:
    """Test factory with cache wrapping."""
    
    def test_creates_providers(self, mock_secrets, mock_config):
        """Should create providers from factory methods."""
        factory = ProviderFactory(config=mock_config, secrets=mock_secrets)
        
        # Test that various factory methods work
        assert factory.weather() is not None
        assert factory.routing() is not None
