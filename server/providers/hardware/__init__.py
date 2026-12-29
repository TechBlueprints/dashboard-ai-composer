"""
Hardware Provider implementations.

Provides status from physical devices.
All providers implement the HardwareProvider interface.

The factory builds them from [hardware] in dashboard.conf. The chain passes on
the first answer, so that a fixed copy can stand in for a system that is off:

    [hardware]
    victron_provider = victron-chain
    victron_sources = victron, static(victron.fallback)
"""

from typing import List, Optional, Dict, Any
from .peplink import PeplinkProvider
from .victron import VictronProvider
from ..cache.static import StaticProxy
from ..failures import say
from ..interfaces import HardwareProvider


class HardwareProviderChain(HardwareProvider):
    """Chain of hardware providers with fallback support.
    
    Tries each provider in order until one returns data.
    Useful for providing static fallback when hardware is offline.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "It asks its hardware sources in order and passes on the first answer."
        ),
    }
    
    def __init__(self, providers: List[Any] = None, config=None, secrets=None):
        """Initialize the chain.
        
        Args:
            providers: List of provider instances
            config: ConfigProvider for reading chain sources
            secrets: SecretsProvider for credentials
        """
        self._providers = providers or []
        self._config = config
        self._secrets = secrets
        
        # If config provided, build chain from sources
        if config and not providers:
            self._build_from_config()
    
    def _build_from_config(self):
        """Build provider chain from config."""
        from ..registry import instantiate_provider, split_sources
        
        sources = self._config.get("hardware.victron_sources", "victron")
        for source in split_sources(sources):
            provider = instantiate_provider("hardware", source, self._secrets, self._config)
            if provider:
                self._providers.append(provider)
    
    @property
    def name(self) -> str:
        names = [p.name if hasattr(p, 'name') else 'unknown' for p in self._providers]
        return f"chain({','.join(names)})"
    
    def get_status(self) -> Optional[Dict[str, Any]]:
        """Get status from first available provider."""
        for provider in self._providers:
            try:
                if hasattr(provider, 'get_status'):
                    result = provider.get_status()
                elif hasattr(provider, 'payload'):
                    # Static proxy - return payload directly
                    result = provider.payload
                else:
                    continue
                
                if result and isinstance(provider, StaticProxy):
                    # The fallback from the configuration: whoever shows it
                    # has to know that nothing was read, and its date
                    return {**result, "_meta": {
                        "stand_in": True, "read": result.get("updated")}}
                if result:
                    return result
            except Exception as e:
                say(f"hardware-chain: {getattr(provider, 'name', type(provider).__name__)}", e)
                continue
        return None
    
    def get_power_summary(self) -> Optional[Dict]:
        """Get power summary from first available provider."""
        for provider in self._providers:
            try:
                if hasattr(provider, 'get_power_summary'):
                    result = provider.get_power_summary()
                    if result:
                        return result
            except Exception as e:
                say(f"hardware-chain: {getattr(provider, 'name', type(provider).__name__)}", e)
                continue
        return None
    
    def is_configured(self) -> bool:
        """Check if any provider is configured."""
        return len(self._providers) > 0


__all__ = [
    "PeplinkProvider",
    "VictronProvider",
    "HardwareProviderChain",
]
