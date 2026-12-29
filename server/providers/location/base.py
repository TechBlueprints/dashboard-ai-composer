"""
Base classes and utilities for Location providers.
"""

from typing import Optional, Dict, List

from ..failures import say
from ..interfaces import LocationProvider


class BaseLocationProvider(LocationProvider):
    """Base class with common functionality for Location providers."""
    
    @property
    def priority(self) -> int:
        """Priority order (lower = tried first). Default 100."""
        return 100


class LocationProviderChain(LocationProvider):
    """Location provider chain that implements LocationProvider interface.
    
    Reads config to determine which providers to use and in what order.
    Tries each provider until one returns a valid location (fallback pattern).
    
    Config:
        [location]
        sources = peplink-gps, cell-tower, manual, ip-geolocation
    
    Usage:
        chain = LocationProviderChain(config, secrets)
        location = chain.get_location()
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "It asks its location sources in order and passes on the first answer."
        ),
    }
    
    def __init__(self, config, secrets):
        """Initialize the chain from config.
        
        Args:
            config: ConfigProvider for settings
            secrets: SecretsProvider for credentials
        """
        from ..registry import instantiate_provider, split_sources
        
        self._providers: List[LocationProvider] = []
        self._provider_names: List[str] = []
        
        # Read sources from config
        sources = config.get("location.sources", "ip-geolocation")
        self._config = config
        self._secrets = secrets
        
        for source in split_sources(sources):
            provider = instantiate_provider("location", source, secrets, config)
            if provider:
                self._providers.append(provider)
                self._provider_names.append(source)
    
    @property
    def name(self) -> str:
        return f"chain({','.join(self._provider_names)})"
    
    def get_location(self) -> Optional[Dict]:
        """Try each provider until one succeeds."""
        for i, provider in enumerate(self._providers):
            try:
                result = provider.get_location()
                if result and result.get("lat") and result.get("lon"):
                    result["source"] = self._provider_names[i]
                    return result
            except Exception as e:
                say(f"location-chain: {provider.name}", e)
                continue
        return None
