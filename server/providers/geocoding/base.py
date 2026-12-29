"""
Base classes and utilities for Geocoding providers.
"""

from typing import Optional, Dict, List

from ..interfaces import GeocodingProvider


class BaseGeocodingProvider(GeocodingProvider):
    """Base class with common functionality for Geocoding providers."""
    pass


class GeocodingProviderChain(GeocodingProvider):
    """Geocoding provider chain that implements GeocodingProvider interface.
    
    Reads config to determine which providers to use and in what order.
    Tries each provider until one succeeds (fallback pattern).
    
    Config:
        [providers]
        geocoding_providers = nominatim, google-places
    
    Usage:
        chain = GeocodingProviderChain(config, secrets)
        result = chain.geocode("Starbucks Quarry City")
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "It asks its geocoding sources in order and passes on the first answer."
        ),
    }
    
    def __init__(self, config, secrets):
        """Initialize the chain from config.
        
        Args:
            config: ConfigProvider for settings
            secrets: SecretsProvider for credentials
        """
        from ..registry import instantiate_provider, split_sources
        
        self._providers: List[GeocodingProvider] = []
        self._provider_names: List[str] = []
        
        # Read sources from config
        sources = config.get("geocoding.sources", "nominatim")
        
        for source in split_sources(sources):
            provider = instantiate_provider("geocoding", source, secrets, config)
            if provider:
                self._providers.append(provider)
                self._provider_names.append(source)
    
    @property
    def name(self) -> str:
        return f"chain({','.join(self._provider_names)})"
    
    def geocode(self, query: str, near_lat: Optional[float] = None,
                near_lon: Optional[float] = None) -> Optional[Dict]:
        """Try each provider until one succeeds."""
        for provider in self._providers:
            try:
                result = provider.geocode(query, near_lat, near_lon)
                if result and result.get("lat") and result.get("lon"):
                    result["source"] = provider.name
                    return result
            except Exception as e:
                print(f"[geocode-chain] {provider.name}.geocode({query!r}) raised "
                      f"{type(e).__name__}: {e}; trying next", flush=True)
                continue
        return None

    def reverse_geocode(self, lat: float, lon: float) -> Optional[str]:
        """Try each provider until one succeeds."""
        for provider in self._providers:
            try:
                result = provider.reverse_geocode(lat, lon)
                if result:
                    return result
            except Exception as e:
                print(f"[geocode-chain] {provider.name}.reverse_geocode({lat},{lon}) "
                      f"raised {type(e).__name__}: {e}; trying next", flush=True)
                continue
        return None

    def reverse_geocode_neighbourhood(self, lat: float, lon: float) -> Optional[str]:
        """Try each provider's neighbourhood lookup; fall back to reverse_geocode."""
        for provider in self._providers:
            try:
                fn = getattr(provider, "reverse_geocode_neighbourhood", None)
                if fn is None:
                    continue
                result = fn(lat, lon)
                if result:
                    return result
            except Exception as e:
                print(f"[geocode-chain] {provider.name}.reverse_geocode_neighbourhood"
                      f"({lat},{lon}) raised {type(e).__name__}: {e}; trying next",
                      flush=True)
                continue
        return self.reverse_geocode(lat, lon)
