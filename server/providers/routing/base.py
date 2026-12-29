"""
Base classes and utilities for Routing providers.
"""

from typing import Optional, Dict, List

from ..failures import say
from ..interfaces import RoutingProvider


class BaseRoutingProvider(RoutingProvider):
    """Base class with common functionality for Routing providers."""
    
    def _meters_to_miles(self, meters: float) -> float:
        """Convert meters to miles."""
        return meters * 0.000621371
    
    def _seconds_to_minutes(self, seconds: float) -> float:
        """Convert seconds to minutes."""
        return seconds / 60


class RoutingProviderChain(RoutingProvider):
    """Routing provider chain that implements RoutingProvider interface.
    
    Reads config to determine which providers to use and in what order.
    Tries each provider until one succeeds (fallback pattern).
    
    Config:
        [providers]
        routing_providers = osrm
    
    Usage:
        chain = RoutingProviderChain(config, secrets)
        result = chain.get_drive_time(44.0, -72.9, 44.1, -72.8)
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "It asks its routing sources in order and passes on the first answer."
        ),
    }
    
    def __init__(self, config, secrets):
        """Initialize the chain from config.
        
        Args:
            config: ConfigProvider for settings
            secrets: SecretsProvider for credentials
        """
        from ..registry import instantiate_provider, split_sources
        
        self._providers: List[RoutingProvider] = []
        self._provider_names: List[str] = []
        
        # Read sources from config
        sources = config.get("routing.sources", "osrm")
        
        for source in split_sources(sources):
            provider = instantiate_provider("routing", source, secrets, config)
            if provider:
                self._providers.append(provider)
                self._provider_names.append(source)
    
    @property
    def name(self) -> str:
        return f"chain({','.join(self._provider_names)})"
    
    def get_drive_time(self, origin_lat: float, origin_lon: float,
                       dest_lat: float, dest_lon: float) -> Optional[Dict]:
        """Try each provider until one returns a valid route."""
        for provider in self._providers:
            try:
                result = provider.get_drive_time(origin_lat, origin_lon, 
                                                  dest_lat, dest_lon)
                if result:
                    result["source"] = provider.name
                    return result
            except Exception as e:
                say(f"routing-chain: {provider.name}", e)
                continue
        return None
    
    def get_drive_times_batch(self, origin_lat: float, origin_lon: float,
                              destinations: List[Dict]) -> List[Optional[Dict]]:
        """Try each provider until one returns valid batch results."""
        for provider in self._providers:
            try:
                results = provider.get_drive_times_batch(origin_lat, origin_lon, 
                                                         destinations)
                if results and any(r is not None for r in results):
                    for r in results:
                        if r:
                            r["source"] = provider.name
                    return results
            except Exception as e:
                say(f"routing-chain: {provider.name}", e)
                continue
        return [None] * len(destinations)

    def filter_by_drive_time(self, origin_lat, origin_lon, pois, max_minutes=30, **kwargs):
        """Delegate to underlying provider, passing kwargs (e.g. fallback_speed_mph)."""
        for provider in self._providers:
            try:
                result = provider.filter_by_drive_time(
                    origin_lat, origin_lon, pois, max_minutes, **kwargs)
                if result is not None:
                    return result
            except TypeError:
                try:
                    result = provider.filter_by_drive_time(
                        origin_lat, origin_lon, pois, max_minutes)
                    if result is not None:
                        return result
                except Exception as e:
                    say(f"routing-chain: {provider.name}", e)
                    continue
            except Exception as e:
                say(f"routing-chain: {provider.name}", e)
                continue
        return super().filter_by_drive_time(origin_lat, origin_lon, pois, max_minutes)
